"""
Ivy_nav / dot_watcher.py
监控微信联系人面板，检测红点通知气泡。
发现红点时打印位置信息，并写入 nav_signal.json 供后续跳转使用。
"""
import json
import time
import numpy as np
import mss
import cv2
from pathlib import Path

CONFIG_PATH = Path(__file__).resolve().parents[3] / "config.json"
NAV_SIGNAL_PATH = Path(__file__).resolve().parent / "nav_signal.json"


def _load_config():
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        cfg = json.load(f)
    sec = cfg.get("nav_skills", {}).get("dot_watcher", {})
    reg = sec.get("contact_panel_region", {})
    region = {
        "top":    int(reg.get("top",    100)),
        "left":   int(reg.get("left",    45)),
        "width":  int(reg.get("width",  160)),
        "height": int(reg.get("height", 530)),
    }
    return {
        "region":        region,
        "scan_interval": float(sec.get("scan_interval", 2.0)),
        "hsv_lower":     np.array(sec.get("red_hsv_lower",  [0,   150, 150]), dtype=np.uint8),
        "hsv_upper":     np.array(sec.get("red_hsv_upper",  [10,  255, 255]), dtype=np.uint8),
        "hsv_lower2":    np.array(sec.get("red_hsv_lower2", [170, 150, 150]), dtype=np.uint8),
        "hsv_upper2":    np.array(sec.get("red_hsv_upper2", [180, 255, 255]), dtype=np.uint8),
        "min_pixels":    int(sec.get("min_dot_pixels", 20)),
    }



def _find_red_dots(bgr: np.ndarray, cfg: dict):
    """
    在 BGR 图像中找带数字的红色通知徽章（排除纯色静音小红点）。
    返回检测到的圆心列表 [(cx, cy, area), ...]，按 y 从小到大排序（最顶端优先）。
    """
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)

    # 红色在 HSV 色轮上跨 0°，需两段掩码
    mask1 = cv2.inRange(hsv, cfg["hsv_lower"],  cfg["hsv_upper"])
    mask2 = cv2.inRange(hsv, cfg["hsv_lower2"], cfg["hsv_upper2"])
    mask  = cv2.bitwise_or(mask1, mask2)

    # 轻微膨胀连通像素（不过度膨胀，保留尺寸差异）
    kernel = np.ones((3, 3), np.uint8)
    mask   = cv2.dilate(mask, kernel, iterations=1)

    # 找连通域（用未膨胀前的原图检测白色内容）
    n_labels, labels, stats, centroids = cv2.connectedComponentsWithStats(mask, connectivity=8)

    dots = []
    for i in range(1, n_labels):  # 0 是背景
        area = int(stats[i, cv2.CC_STAT_AREA])
        # 静音小红点约 150-200px，带数字徽章约 400px+，阈值 300 正好分开
        if area < cfg["min_pixels"]:
            continue
        cx, cy = int(centroids[i][0]), int(centroids[i][1])
        dots.append((cx, cy, area))

    # 按 y 从小到大（最顶端红点优先）
    dots.sort(key=lambda d: d[1])
    return dots


def start_watching():
    cfg = _load_config()
    region = cfg["region"]

    print(f"[红点监控] 已启动")
    print(f"[红点监控] 联系人面板区域: {region}")
    print(f"[红点监控] 扫描间隔: {cfg['scan_interval']}s | 最小像素: {cfg['min_pixels']}")

    prev_top_dot = None   # 上一帧的 top_dot (x, y)，用于稳定性校验

    with mss.mss() as sct:
        while True:
            try:
                shot  = sct.grab(region)
                bgr   = np.array(shot)[:, :, :3]          # BGRA → BGR
                dots  = _find_red_dots(bgr, cfg)

                if dots:
                    # 转换为屏幕绝对坐标
                    screen_dots = [
                        (region["left"] + cx, region["top"] + cy, area)
                        for cx, cy, area in dots
                    ]
                    top_dot = screen_dots[0]
                    cur_pos = (top_dot[0], top_dot[1])

                    # 稳定性校验：只有连续两帧都检测到同一位置的红点，才写入信号
                    # 这样可以过滤掉发送消息时的瞬间红点（只出现一帧）
                    if cur_pos == prev_top_dot:
                        print(f"[{time.strftime('%H:%M:%S')}] 检测到 {len(dots)} 个红点 "
                              f"| 最顶端: x={top_dot[0]}, y={top_dot[1]}, 面积={top_dot[2]}px")

                        signal = {
                            "detected":  True,
                            "count":     len(dots),
                            "top_dot":   {"x": top_dot[0], "y": top_dot[1]},
                            "all_dots":  [{"x": x, "y": y, "area": a} for x, y, a in screen_dots],
                            "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
                            "consumed":  False,
                        }
                        with open(NAV_SIGNAL_PATH, "w", encoding="utf-8") as f:
                            json.dump(signal, f, ensure_ascii=False, indent=2)
                    else:
                        print(f"[{time.strftime('%H:%M:%S')}] 候选红点（等待稳定）: "
                              f"x={top_dot[0]}, y={top_dot[1]}, 面积={top_dot[2]}px")

                    prev_top_dot = cur_pos
                else:
                    prev_top_dot = None
                    # 无红点时重置信号
                    with open(NAV_SIGNAL_PATH, "w", encoding="utf-8") as f:
                        json.dump({"detected": False, "consumed": True}, f)

            except Exception as e:
                import traceback
                print(f"[红点监控] 异常: {e}")
                traceback.print_exc()

            time.sleep(cfg["scan_interval"])


if __name__ == "__main__":
    try:
        start_watching()
    except KeyboardInterrupt:
        print("\n[红点监控] 已停止。")
