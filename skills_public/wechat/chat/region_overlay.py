"""
与 chat_watcher 使用同一份 config.json 中的 monitor_region，
弹出一扇与监控区域等大、同位置的参考窗（半透明），便于把微信聊天区对齐到该区域。

用法（在项目根或任意目录）:
  python skills/Ivy_chat/region_overlay.py

操作:
  T     切换「始终置顶」，关掉置顶后可以把微信窗口盖在参考窗上面微调
  ESC   关闭参考窗
"""

from __future__ import annotations

import json
import sys
import tkinter as tk
from pathlib import Path

# 与 watcher 使用同一配置；优先相对本仓库根目录
_REPO = Path(__file__).resolve().parents[3]
CONFIG_PATH = _REPO / "config.json"


def _load_monitor_region() -> dict[str, int]:
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        cfg = json.load(f)
    reg = cfg.get("vision_skills", {}).get("chat_watcher", {}).get("monitor_region", {})
    if not reg:
        raise ValueError("config 中缺少 vision_skills.chat_watcher.monitor_region")
    return {
        "top": int(reg["top"]),
        "left": int(reg["left"]),
        "width": int(reg["width"]),
        "height": int(reg["height"]),
    }


def main() -> int:
    try:
        r = _load_monitor_region()
    except FileNotFoundError:
        print(f"找不到配置文件: {CONFIG_PATH}", file=sys.stderr)
        return 1
    except (KeyError, TypeError, ValueError) as e:
        print(f"读取监控区域失败: {e}", file=sys.stderr)
        return 1

    left, top, w, h = r["left"], r["top"], r["width"], r["height"]

    root = tk.Tk()
    root.title("小叶·监控区域参考")
    root.overrideredirect(True)
    root.geometry(f"{w}x{h}+{left}+{top}")

    topmost = {"on": True}

    def apply_topmost():
        root.attributes("-topmost", topmost["on"])

    try:
        root.attributes("-alpha", 0.28)
    except tk.TclError:
        pass
    apply_topmost()

    frame = tk.Frame(root, bg="#1a4d1a", highlightbackground="#39ff14", highlightthickness=3)
    frame.pack(fill=tk.BOTH, expand=True)

    hint = tk.Label(
        frame,
        text="对齐微信聊天区到此绿框\nT 切换置顶  ·  ESC 退出",
        fg="#e8ffe8",
        bg="#0d260d",
        font=("Segoe UI", 11),
        justify=tk.CENTER,
        pady=12,
    )
    hint.pack(side=tk.TOP, fill=tk.X)

    def toggle_topmost(_evt=None):
        topmost["on"] = not topmost["on"]
        apply_topmost()
        hint.configure(
            text=(
                "对齐微信聊天区到此绿框\nT 切换置顶（当前："
                + ("置顶" if topmost["on"] else "非置顶，可把微信盖上来")
                + "）\nESC 退出"
            )
        )

    root.bind("<Escape>", lambda e: root.destroy())
    root.bind("t", toggle_topmost)
    root.bind("T", toggle_topmost)

    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
