import json
import os
import shutil
import time
from pathlib import Path

# DPI 感知必须在任何窗口创建之前设置，否则 tkinter 用逻辑像素而 mss 用物理像素，
# 导致红框位置与实际截图区域不一致（高分屏 150% 缩放下偏移约 1.5 倍）。
import ctypes
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)  # Per-Monitor DPI Aware
except Exception:
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass

import tkinter as tk
import mss
import cv2
import numpy as np
from PIL import Image
import easyocr

# ── WeChat sent-bubble green — OpenCV HSV (H:0-180, S:0-255, V:0-255) ─────────
# WeChat green #95EC69 → H≈50, S≈141, V≈236 in OpenCV scale
_GREEN_LO = np.array([38,  70, 140], dtype=np.uint8)
_GREEN_HI = np.array([68, 255, 255], dtype=np.uint8)


def _is_green_bubble(bbox, rgb_img: np.ndarray, min_ratio: float = 0.20) -> bool:
    """
    Sample the pixels behind a text block.
    Returns True if ≥ min_ratio of the padded patch is WeChat-green (sent bubble).
    rgb_img must be an RGB numpy array (output of _preprocess_for_ocr).
    """
    try:
        xs = [int(pt[0]) for pt in bbox]
        ys = [int(pt[1]) for pt in bbox]
        h, w = rgb_img.shape[:2]
        pad = 6
        x1 = max(0, min(xs) - pad);  x2 = min(w - 1, max(xs) + pad)
        y1 = max(0, min(ys) - pad);  y2 = min(h - 1, max(ys) + pad)
        if x2 <= x1 or y2 <= y1:
            return False
        patch_bgr = rgb_img[y1:y2, x1:x2][..., ::-1].copy()   # RGB → BGR
        hsv   = cv2.cvtColor(patch_bgr, cv2.COLOR_BGR2HSV)
        ratio = np.count_nonzero(cv2.inRange(hsv, _GREEN_LO, _GREEN_HI)) / hsv[..., 0].size
        return ratio >= min_ratio
    except Exception:
        return False

# 1. 核心配置：从 config.json 统一读取
CONFIG_PATH = Path(__file__).resolve().parents[3] / "config.json"


def _load_chat_watcher_config():
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        config = json.load(f)
    sec = config.get("vision_skills", {}).get("chat_watcher", {})
    reg = sec.get("monitor_region", {})
    region = {
        "top": int(reg["top"]),
        "left": int(reg["left"]),
        "width": int(reg["width"]),
        "height": int(reg["height"]),
    }
    hreg = sec.get("chat_header_region", {})
    header_region = {
        "top":    int(hreg.get("top",    55)),
        "left":   int(hreg.get("left",   396)),
        "width":  int(hreg.get("width",  600)),
        "height": int(hreg.get("height", 45)),
    }
    scan_interval = float(sec.get("scan_interval", 2.0))
    ocfg = sec.get("ocr_config", {})
    frame_diff_threshold = float(sec.get("frame_diff_threshold", 1.0))
    return region, header_region, scan_interval, ocfg, frame_diff_threshold


CHAT_REGION, HEADER_REGION, SCAN_INTERVAL, OCR_CFG, FRAME_DIFF_THRESHOLD = _load_chat_watcher_config()

# 双帧对比落盘（与 watcher 同目录）
_SNAP_DIR        = Path(__file__).resolve().parent
JPN1_PATH        = _SNAP_DIR / "jpn1.png"
JPN2_PATH        = _SNAP_DIR / "jpn2.png"
WATCHER_READY    = _SNAP_DIR / "watcher_ready.json"   # written after overlay dismissed


def _build_ocr(ocfg: dict) -> easyocr.Reader:
    lang = str(ocfg.get("lang", "ch"))
    langs = ["ch_sim", "en"] if "ch" in lang else ["en"]
    gpu = bool(ocfg.get("use_gpu", False))
    print(f"[OCR] 初始化 EasyOCR (langs={langs}, gpu={gpu})...")
    return easyocr.Reader(langs, gpu=gpu)


ocr = _build_ocr(OCR_CFG)


def _read_contact_name(sct) -> str:
    """
    截取标题栏区域，OCR 识别当前联系人名称。
    取面积最大的文字块（最显著 = 联系人名称）。
    """
    try:
        shot = sct.grab(HEADER_REGION)
        bgr = _mss_bgra_to_bgr(np.array(shot))
        scaled = _preprocess_for_ocr(bgr, scale=2)
        result = ocr.readtext(scaled)
        if not result:
            return ""
        def _area(item):
            pts = item[0]
            w = max(pt[0] for pt in pts) - min(pt[0] for pt in pts)
            h = max(pt[1] for pt in pts) - min(pt[1] for pt in pts)
            return w * h
        best = max(result, key=_area)
        return str(best[1]).strip()
    except Exception as e:
        print(f"[警告] 标题栏OCR失败: {e}")
        return ""


def _mss_bgra_to_bgr(img: np.ndarray) -> np.ndarray:
    """mss 截图为 BGRA，转 BGR 供 EasyOCR 使用。"""
    if img.ndim == 3 and img.shape[2] == 4:
        return img[:, :, :3]
    return img


def _preprocess_for_ocr(bgr: np.ndarray, scale: int = 2) -> np.ndarray:
    """2x 放大 + BGR→RGB。小字体在微信里约 14px，放大后 OCR 精度显著提升。"""
    rgb = bgr[..., ::-1]
    pil = Image.fromarray(rgb)
    w, h = pil.size
    pil = pil.resize((w * scale, h * scale), Image.LANCZOS)
    return np.array(pil)


def _bottom_text_from_result(result, img_width: int = 0, rgb_img=None) -> str:
    """
    EasyOCR 结果解析：从底部向上收集所有「对方发送」的气泡，直到遇到自己发出的消息为止。
    这样可捕获用户连续发送的多条气泡，而不只是最后一条。

    发送方判定：纯色觉——绿色气泡背景 = 自己发的，其余全部 = 对方发的。
    x 坐标过滤已移除（会误杀长消息末尾的碎片）。

    阅读顺序重建：先按 y 分行（LINE_SNAP 量化消除同行碎片的 y 偏差），
    再在同行内按 x_min 从左到右排列，最终拼成正确的阅读顺序。

    result: list of (bbox, text, confidence)
    bbox: [[x1,y1],[x2,y2],[x3,y3],[x4,y4]]
    """
    if not result:
        return ""

    # At 2x scale, WeChat lines are ~50-80px apart; same-line fragments stay within ~20px.
    # Snapping to nearest 50px bucket groups same-line fragments together.
    LINE_SNAP = 50

    def _xmin(item):
        try:
            return min(float(pt[0]) for pt in item[0])
        except Exception:
            return 0.0

    def _ymid(item):
        try:
            ys = [float(pt[1]) for pt in item[0]]
            return (min(ys) + max(ys)) / 2
        except Exception:
            return 0.0

    def _ysnap(item):
        """Quantise y to the nearest LINE_SNAP bucket so same-row fragments sort together."""
        y = _ymid(item)
        return round(y / LINE_SNAP) * LINE_SNAP

    def _is_sent(item):
        # Color-only detection: green bubble = sent by us, everything else = received.
        # x-position heuristic removed — it was dropping rightmost fragments of long received messages.
        return rgb_img is not None and _is_green_bubble(item[0], rgb_img)

    # 从底部往上排序（用精确 y 值找底部边界）
    sorted_items = sorted(result, key=_ymid, reverse=True)

    # 如果最底部那条就是自己发的，说明 Ivy 刚刚回复，对方还没有新消息
    if _is_sent(sorted_items[0]):
        return ""

    # 向上收集所有「对方发的」气泡，遇到自己发的就停止
    received = []
    for item in sorted_items:
        if _is_sent(item):
            break
        received.append(item)

    if not received:
        return ""

    # 恢复自然阅读顺序：先按行（y 量化），同行内按 x 从左到右
    received.sort(key=lambda item: (_ysnap(item), _xmin(item)))
    return "\n".join(str(item[1]) for item in received)


class OverlayGuide:
    """在监控区域弹出一个半透明红框，便于对准微信聊天区域。"""

    def __init__(self, region: dict) -> None:
        self.root = tk.Tk()
        self.root.title("小叶瞄准镜")
        self.root.attributes("-topmost", True)
        try:
            self.root.attributes("-alpha", 0.4)
        except tk.TclError:
            pass
        self.root.overrideredirect(True)

        geom = f"{region['width']}x{region['height']}+{region['left']}+{region['top']}"
        self.root.geometry(geom)

        outer = tk.Frame(self.root, bg="#cc0000")
        outer.pack(fill=tk.BOTH, expand=True)

        label = tk.Label(
            outer,
            text="【小叶监控区】\n请把微信聊天区盖在此框上\n点击任意处或按 ESC 关闭并开始监控",
            fg="white",
            bg="#cc0000",
            font=("Microsoft YaHei UI", 10, "bold"),
            justify=tk.CENTER,
        )
        label.pack(expand=True)

        def _close(_event=None) -> None:
            self.root.destroy()

        for w in (self.root, outer, label):
            w.bind("<Button-1>", _close)
        self.root.bind("<Escape>", _close)

    def show(self) -> None:
        print("[视觉] 瞄准镜已开启，对齐监控区域后点击红框或按 ESC…")
        self.root.mainloop()


def _save_bgr_png(path: Path, bgr: np.ndarray) -> None:
    rgb = np.ascontiguousarray(bgr[..., ::-1])
    Image.fromarray(rgb).save(path, format="PNG")


def _load_bgr_png(path: Path) -> np.ndarray | None:
    if not path.is_file():
        return None
    rgb = np.array(Image.open(path).convert("RGB"))
    return rgb[..., ::-1]


def _mean_abs_diff_bgr(a: np.ndarray, b: np.ndarray) -> float:
    if a.shape != b.shape:
        return float("inf")
    return float(np.mean(np.abs(a.astype(np.float32) - b.astype(np.float32))))


def start_watching():
    # Delete any stale ready flag from a previous run
    try:
        WATCHER_READY.unlink(missing_ok=True)
    except Exception:
        pass

    guide = OverlayGuide(CHAT_REGION)
    guide.show()   # blocks here until user clicks overlay or presses ESC

    # Overlay dismissed — WeChat is aimed, monitoring can begin
    import json as _json
    WATCHER_READY.write_text(
        _json.dumps({"ready": True, "ts": __import__("time").strftime("%Y-%m-%d %H:%M:%S")}),
        encoding="utf-8"
    )
    print("[视觉] 瞄准确认，开始监控")
    print("[视觉] 小叶差分监控（jpn1 / jpn2）已启动")
    print(f"[视觉] 截图目录: {_SNAP_DIR}")
    print(f"[视觉] 监控区域: {CHAT_REGION} | 间隔 {SCAN_INTERVAL} 秒")
    print(
        f"[视觉] 帧差阈值: {FRAME_DIFF_THRESHOLD}（均差大于此值视为画面变化并触发 OCR，可在 config frame_diff_threshold 调整）"
    )

    last_msg = ""

    with mss.mss() as sct:
        while True:
            try:
                screenshot = sct.grab(CHAT_REGION)
                img = _mss_bgra_to_bgr(np.array(screenshot))
                _save_bgr_png(JPN2_PATH, img)

                prev = _load_bgr_png(JPN1_PATH)
                if prev is None:
                    shutil.copyfile(JPN2_PATH, JPN1_PATH)
                    time.sleep(SCAN_INTERVAL)
                    continue

                diff_score = _mean_abs_diff_bgr(prev, img)
                if diff_score <= FRAME_DIFF_THRESHOLD:
                    time.sleep(SCAN_INTERVAL)
                    continue

                # 画面相对 jpn1 基线有变化：放大后 OCR 取最底一行
                scaled = _preprocess_for_ocr(img)
                result = ocr.readtext(scaled)
                # scaled 是 2x 放大后的图，宽度也翻倍
                current_text = _bottom_text_from_result(result, img_width=scaled.shape[1], rgb_img=scaled).strip()

                if current_text and current_text != last_msg:
                    # 冷却检测：若 RPA 刚刚发送过消息（6 秒内），跳过本次（防长消息回声）
                    _rpa_cooldown = False
                    try:
                        _stamp_path = Path(__file__).resolve().parent / "last_rpa_sent.json"
                        if _stamp_path.is_file():
                            with open(_stamp_path, "r", encoding="utf-8") as _f:
                                _sent_at = json.load(_f).get("sent_at", 0)
                            if time.time() - _sent_at < 6:
                                _rpa_cooldown = True
                                print(f"[{time.strftime('%H:%M:%S')}] RPA冷却中，忽略: {current_text[:30]}")
                    except Exception:
                        pass

                    if _rpa_cooldown:
                        shutil.copyfile(JPN2_PATH, JPN1_PATH)
                        time.sleep(SCAN_INTERVAL)
                        continue

                    contact_name = _read_contact_name(sct)
                    print(
                        f"[{time.strftime('%H:%M:%S')}] 画面变化 (Δ≈{diff_score:.2f}) "
                        f"联系人: {contact_name or '未识别'} | 最新消息: {current_text}"
                    )
                    last_msg = current_text
                    # 写入共享文件，通知 main.py 有新消息
                    try:
                        msg_path = Path(__file__).resolve().parent / "latest_message.json"
                        with open(msg_path, "w", encoding="utf-8") as f:
                            json.dump({
                                "text": current_text,
                                "contact_name": contact_name,
                                "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
                                "consumed": False
                            }, f, ensure_ascii=False, indent=2)
                    except Exception as e:
                        print(f"[警告] 写入共享消息文件失败: {e}")

                shutil.copyfile(JPN2_PATH, JPN1_PATH)

            except Exception as e:
                import traceback
                print(f"\n[错误] 差分监控异常: {e}")
                traceback.print_exc()

            time.sleep(SCAN_INTERVAL)


if __name__ == "__main__":
    try:
        start_watching()
    except KeyboardInterrupt:
        print("\n小叶收工，闭眼睡觉了。")
