import time
from pathlib import Path
import pyperclip
import pyautogui
import pygetwindow as gw

pyautogui.PAUSE = 0.1

import json as _json

try:
    import psutil
    import win32gui
    import win32process
    _WIN32_AVAILABLE = True
except ImportError:
    _WIN32_AVAILABLE = False


_CONFIG_PATH = Path(__file__).resolve().parents[3] / "config.json"


def _load_wechat_titles():
    try:
        with open(_CONFIG_PATH, "r", encoding="utf-8") as f:
            cfg = _json.load(f)
        extra = cfg.get("vision_skills", {}).get("chat_watcher", {}).get("wechat_window_titles", [])
        return ["微信", "WeChat"] + [t for t in extra if t not in ("微信", "WeChat")]
    except Exception:
        return ["微信", "WeChat"]


def _find_wechat_pids():
    """找所有微信相关进程的 PID（兼容国际版 WeChat.exe 和国内版 Weixin.exe）。"""
    if not _WIN32_AVAILABLE:
        return set()
    _WECHAT_PROC_NAMES = {"wechat.exe", "wechatapp.exe", "wechatappex.exe", "weixin.exe"}
    pids = set()
    for proc in psutil.process_iter(["pid", "name"]):
        try:
            if proc.info["name"] and proc.info["name"].lower() in _WECHAT_PROC_NAMES:
                pids.add(proc.info["pid"])
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    return pids


def _find_wechat_window_by_process():
    """
    通过 WeChat.exe 进程枚举所有顶层窗口，返回面积最大的可见窗口。
    这样无论窗口标题是「微信」还是联系人名，都能找到。
    """
    if not _WIN32_AVAILABLE:
        return None

    pids = _find_wechat_pids()
    if not pids:
        return None

    best_hwnd = None
    best_area = 0

    def _enum_cb(hwnd, _):
        nonlocal best_hwnd, best_area
        if not win32gui.IsWindowVisible(hwnd):
            return
        try:
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
        except Exception:
            return
        if pid not in pids:
            return
        try:
            rect = win32gui.GetWindowRect(hwnd)
            w = rect[2] - rect[0]
            h = rect[3] - rect[1]
            area = w * h
            if area > best_area and w > 100 and h > 100:
                best_area = area
                best_hwnd = hwnd
        except Exception:
            pass

    win32gui.EnumWindows(_enum_cb, None)

    if best_hwnd is None:
        return None

    # 把 hwnd 包装成 pygetwindow 对象
    wins = [w for w in gw.getAllWindows() if w._hWnd == best_hwnd]
    if wins:
        return wins[0]

    # 兜底：用标题再找一次
    title = win32gui.GetWindowText(best_hwnd)
    if title:
        ws = gw.getWindowsWithTitle(title)
        if ws:
            return ws[0]
    return None


def _find_wechat_window():
    # 优先用进程名定位（不受窗口标题影响）
    win = _find_wechat_window_by_process()
    if win:
        return win

    # 降级：标题列表精确匹配
    titles = _load_wechat_titles()
    for title in titles:
        wins = gw.getWindowsWithTitle(title)
        if wins:
            return wins[0]

    # 兜底：所有窗口中标题含任一关键词的
    for w in gw.getAllWindows():
        if w.title and w.visible and any(t in w.title for t in titles):
            return w
    return None


def send_to_wechat(text: str) -> bool:
    """
    将文本通过 RPA 发送到微信输入框。
    策略：找到微信窗口 → 激活 → 点击输入框（底部 88% 处）→ 粘贴 → 回车。
    返回 True 表示成功。
    """
    if not text or not text.strip():
        return False

    win = _find_wechat_window()
    if win is None:
        print("[RPA] 未找到微信窗口，发送失败。", flush=True)
        return False

    try:
        # 强制拉到前台：Windows 会阻止非前台进程 SetForegroundWindow，
        # 用模拟按键（Alt）"借"一下前台权限再切换。
        try:
            import win32gui, win32con, win32api
            import ctypes
            hwnd = win._hWnd
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
            # 允许任意进程设置前台窗口
            ctypes.windll.user32.AllowSetForegroundWindow(-1)
            # 模拟 Alt 键按下再抬起，让 Windows 认为我们"主动"切换
            win32api.keybd_event(win32con.VK_MENU, 0, 0, 0)
            win32api.keybd_event(win32con.VK_MENU, 0, win32con.KEYEVENTF_KEYUP, 0)
            win32gui.SetForegroundWindow(hwnd)
        except Exception as _e:
            print(f"[RPA] win32 激活警告（回退到 activate）: {_e}")
            win.activate()
        time.sleep(0.5)

        # 输入框位置：水平居中，垂直约 90% 处（输入框锚定在窗口底部，90% 更稳定）
        click_x = win.left + win.width // 2
        click_y = win.top + int(win.height * 0.90)
        pyautogui.click(click_x, click_y)
        time.sleep(0.2)

        # 粘贴（剪贴板方式，中文支持更稳定）
        pyperclip.copy(text.strip())
        pyautogui.hotkey("ctrl", "v")
        time.sleep(0.15)

        pyautogui.press("enter")
        preview = text[:40] + ("..." if len(text) > 40 else "")
        print(f"[RPA] 已发送至微信：{preview}", flush=True)

        # 写冷却时间戳，供 watcher.py 忽略紧随其后的自身回声
        try:
            import json as _json
            _stamp_path = Path(__file__).resolve().parent / "last_rpa_sent.json"
            with open(_stamp_path, "w", encoding="utf-8") as _f:
                _json.dump({"sent_at": time.time()}, _f)
        except Exception:
            pass

        return True

    except Exception as e:
        print(f"[RPA] 发送失败: {e}", flush=True)
        return False
