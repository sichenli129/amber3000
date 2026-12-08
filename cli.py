"""
cli.py — amber3000 terminal REPL.

Usage:
    python cli.py              # defaults to Ivy (back-compat with old behavior)
    python cli.py Ivy          # explicit Ivy
    python cli.py Nomi         # chat with Nomi
    python cli.py <shard>      # chat with any shard whose folder exists under shards/

All routing goes through core.registry — this script does NOT know or care
whether the shard is Ivy's custom stack or a GenericShardSession. The contract
(`session.get_reply(user_input) -> (text, emotion, diary_triggered)`) is the
same for both.
"""

import sys
import os

# Make `core` package importable regardless of where the user runs us from.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core.registry import get_session, list_shards


# ── Per-shard display strings (purely cosmetic — engine doesn't read these) ───
# Falls back to the shard name itself if not listed here.
_DISPLAY_NAMES = {
    "Ivy":  "茶晓茵",
    "Nomi": "浮元子",
}

_FAREWELLS = {
    "Ivy":  "切，自己跑了。再见，笨蛋。",
    "Nomi": "诶？要走了吗~ 那糯米先去待机啦，下次再来玩呀！",
}

_DEFAULT_FAREWELL = "再见。"


def _display_name(shard: str) -> str:
    return _DISPLAY_NAMES.get(shard, shard)


def _farewell(shard: str) -> str:
    return _FAREWELLS.get(shard, _DEFAULT_FAREWELL)


# ── Arg parsing ───────────────────────────────────────────────────────────────
def _pick_shard_from_args() -> str:
    if len(sys.argv) >= 2:
        return sys.argv[1].strip()
    return "Ivy"  # default for back-compat


# ── Main ──────────────────────────────────────────────────────────────────────
def main() -> None:
    shard = _pick_shard_from_args()

    # Validate before any heavy work — fail fast with a helpful message.
    available = list_shards()
    if shard not in available:
        print(f"[error] 未找到分身 '{shard}'。")
        print(f"        可用分身: {', '.join(available) if available else '(无)'}")
        print(f"        用法: python cli.py <shard_name>")
        sys.exit(1)

    print("━" * 50)
    print(f"  amber3000 — {shard} CLI")
    print("━" * 50)

    session = get_session(shard)
    display = _display_name(shard)

    print(f"\n{display}已上线。输入 /quit 退出。\n")
    print("─" * 50)

    while True:
        try:
            user_input = input("我：").strip()
        except (EOFError, KeyboardInterrupt):
            print(f"\n{display}：{_farewell(shard)}")
            break

        if not user_input:
            continue
        if user_input.lower() in ("/quit", "退出", "exit", "quit"):
            print(f"{display}：{_farewell(shard)}")
            break

        try:
            clean, emotion, _ = session.get_reply(user_input)
        except Exception as e:
            print(f"\n[error] 调用 {shard} 时出错: {e}")
            print("─" * 50)
            continue

        print(f"\n{display}：{clean}")
        print(f"({emotion})")
        print("─" * 50)


if __name__ == "__main__":
    main()
