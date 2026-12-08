"""
Ivy_nav / nav_controller.py
Step 3: 读取 nav_signal.json，跳转到最顶端红点联系人。

jump_to_contact(dot_x, dot_y):
  1. 把微信拉到前台
  2. 点击联系人行（红点同行、面板中央 x）
  3. Ctrl+End 滚到底部
  4. 等待聊天加载

run_once_from_signal() 在执行跳转前会做一次实时扫描（fresh scan），
使用当前屏幕的红点位置而非信号文件里的旧坐标，避免列表重排导致点错联系人。
"""
import json
import time
import ctypes
from pathlib import Path
# pyautogui / mss / cv2 / numpy are imported lazily inside the functions that
# need them. nav_controller is imported into the Flask process which may run
# in a different env from the ivy_3 subprocess env where these packages live.
# Lazy imports mean the module loads cleanly regardless; they only fail at the
# moment of an actual navigation attempt (which prints a clear error).

try:
    import win32gui, win32con, win32api
    _WIN32 = True
except ImportError:
    _WIN32 = False

CONFIG_PATH = Path(__file__).resolve().parents[3] / "config.json"
NAV_SIGNAL  = Path(__file__).resolve().parent / "nav_signal.json"


def _load_panel_region():
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        cfg = json.load(f)
    reg = cfg["nav_skills"]["dot_watcher"]["contact_panel_region"]
    return reg


def _load_chat_region():
    """Load the chat monitor_region so we know where to click for keyboard focus."""
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        cfg = json.load(f)
    return cfg["vision_skills"]["chat_watcher"]["monitor_region"]


def _bring_wechat_to_front():
    """把微信主窗口拉到前台（同 rpa_sender 的方法）。"""
    if not _WIN32:
        return

    try:
        import psutil
        wechat_pids = set()
        for proc in psutil.process_iter(["pid", "name"]):
            if proc.info["name"] and proc.info["name"].lower() in ("wechat.exe", "wechatapp.exe"):
                wechat_pids.add(proc.info["pid"])

        best_hwnd, best_area = None, 0

        def _cb(hwnd, _):
            nonlocal best_hwnd, best_area
            if not win32gui.IsWindowVisible(hwnd):
                return
            try:
                _, pid = __import__("win32process").GetWindowThreadProcessId(hwnd)
            except Exception:
                return
            if pid not in wechat_pids:
                return
            rect = win32gui.GetWindowRect(hwnd)
            area = (rect[2]-rect[0]) * (rect[3]-rect[1])
            if area > best_area:
                best_area, best_hwnd = area, hwnd

        win32gui.EnumWindows(_cb, None)

        if best_hwnd:
            win32gui.ShowWindow(best_hwnd, win32con.SW_RESTORE)
            ctypes.windll.user32.AllowSetForegroundWindow(-1)
            win32api.keybd_event(win32con.VK_MENU, 0, 0, 0)
            win32api.keybd_event(win32con.VK_MENU, 0, win32con.KEYEVENTF_KEYUP, 0)
            win32gui.SetForegroundWindow(best_hwnd)
            time.sleep(0.4)
            return True
    except Exception as e:
        print(f"[Nav] 激活微信失败: {e}")
    return False


def _fresh_top_dot():
    """
    实时扫描联系人面板，返回当前最顶端红点的绝对屏幕坐标 (x, y)。
    若没有检测到红点则返回 None。
    用于在真正点击前验证坐标，避免列表重排导致点错联系人。
    """
    try:
        import sys as _sys
        import traceback as _tb
        import mss as _mss
        import numpy as _np
        _nav_dir = str(Path(__file__).resolve().parent)
        if _nav_dir not in _sys.path:
            _sys.path.insert(0, _nav_dir)
        from dot_watcher import _find_red_dots, _load_config as _load_dot_cfg
        cfg    = _load_dot_cfg()
        region = cfg["region"]
        with _mss.mss() as sct:
            shot = sct.grab(region)
            bgr  = _np.array(shot)[:, :, :3]
        dots = _find_red_dots(bgr, cfg)
        if not dots:
            print("[Nav] 实时扫描：面板内无红点")
            return None
        cx, cy, _ = dots[0]   # topmost dot, panel-relative
        return region["left"] + cx, region["top"] + cy
    except Exception as e:
        import traceback as _tb
        print(f"[Nav] 实时红点扫描失败: {e}")
        _tb.print_exc()
        return None


def jump_to_contact(dot_x: int, dot_y: int) -> bool:
    """
    点击联系人行并滚到底部。
    dot_x, dot_y: 红点在屏幕上的绝对坐标（nav_signal.json 里的 top_dot）。
    """
    reg = _load_panel_region()

    # 点击目标：面板水平中央，红点同行 y
    click_x = reg["left"] + reg["width"] // 2
    click_y = dot_y

    print(f"[Nav] 跳转联系人 → 点击 ({click_x}, {click_y})")

    # 1. 把微信拉到前台
    _bring_wechat_to_front()

    import pyautogui as _pyautogui
    _pyautogui.PAUSE = 0.05

    # 2. 点击联系人行
    _pyautogui.click(click_x, click_y)
    time.sleep(0.6)   # 等待聊天区切换

    # 3. 点击聊天消息区中央，把键盘焦点从联系人列表转移到聊天窗口
    #    （不做这一步，下面的 Ctrl+End 会把联系人列表滚到底而不是聊天内容）
    chat_reg     = _load_chat_region()
    chat_focus_x = chat_reg["left"]  + chat_reg["width"]  // 2
    chat_focus_y = chat_reg["top"]   + chat_reg["height"] // 2
    _pyautogui.click(chat_focus_x, chat_focus_y)
    time.sleep(0.3)

    # 4. 滚到底部，确保最新消息可见
    _pyautogui.hotkey("ctrl", "End")
    time.sleep(0.3)

    print(f"[Nav] 已跳转并滚到底部")
    return True


def run_once_from_signal() -> bool:
    """
    读取 nav_signal.json，若有未消费的红点则跳转。
    跳转前执行实时扫描（fresh scan），使用当前屏幕坐标而非信号文件中的旧坐标，
    避免联系人列表在检测到写入信号之间发生重排导致点错联系人。
    返回 True 表示执行了跳转。
    """
    if not NAV_SIGNAL.is_file():
        return False

    with open(NAV_SIGNAL, "r", encoding="utf-8") as f:
        sig = json.load(f)

    if not sig.get("detected") or sig.get("consumed"):
        return False

    # ── Fresh scan: prefer live coordinates; fall back to stored if scan fails ─
    live = _fresh_top_dot()
    if live is not None:
        x, y = live
        print(f"[Nav] 实时红点坐标 → ({x}, {y})")
    else:
        # Fresh scan found nothing — either dot disappeared or scan failed.
        # Fall back to stored coordinates so navigation is never silently blocked.
        top = sig.get("top_dot", {})
        x, y = int(top.get("x", 0)), int(top.get("y", 0))
        if x == 0 and y == 0:
            print("[Nav] 实时扫描无结果且信号坐标无效，跳过")
            sig["consumed"] = True
            with open(NAV_SIGNAL, "w", encoding="utf-8") as f:
                json.dump(sig, f, ensure_ascii=False, indent=2)
            return False
        print(f"[Nav] 实时扫描无结果，使用信号坐标 → ({x}, {y})")
    # ─────────────────────────────────────────────────────────────────────────

    ok = jump_to_contact(x, y)

    # 标记已消费
    sig["consumed"] = True
    with open(NAV_SIGNAL, "w", encoding="utf-8") as f:
        json.dump(sig, f, ensure_ascii=False, indent=2)

    return ok


# ── 独立测试入口 ──────────────────────────────────────────
if __name__ == "__main__":
    print("[Nav] 3 秒后执行跳转（请确保微信已打开）...")
    time.sleep(3)
    result = run_once_from_signal()
    print(f"[Nav] 跳转结果: {'成功' if result else '未执行'}")
