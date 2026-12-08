"""
agent_test.py — Terminal harness for the Phase 1 agent loop.

Usage:
    python agent_test.py                       # Ivy, default demo task
    python agent_test.py Nomi                  # another shard, default task
    python agent_test.py Ivy "整理一下工作区"   # custom task

Watch-only harness: it does NOT call finish_turn, so nothing is written to
shard memory. Web UI memory integration is Chunk B.
"""

import sys

sys.stdout.reconfigure(encoding="utf-8")

from core.registry import get_session
from core.agent_loop import run_task

DEFAULT_TASK = (
    "看看你的工作区里有哪些文件，把它们都读一遍，"
    "然后写一个 README.txt：按内容给这些文件分类，每个文件配一句简短摘要。"
    "写完后向我汇报。"
)


def print_event(ev):
    kind = ev.get("type")
    if kind == "llm_call":
        print(f"\n  🧠 思考中…（第 {ev['iteration']}/{ev['max']} 步）")
    elif kind == "tool_call":
        print(f"  🔧 调用工具 {ev['tool']}  参数: {ev['args']}")
    elif kind == "tool_result":
        preview = str(ev["preview"]).replace("\n", " ⏎ ")
        print(f"  📄 结果: {preview}")
    elif kind == "cap_reached":
        print(f"\n  ⛔ 达到最大步数（{ev['iterations']}），收回工具，要求汇报。")


def main():
    shard = sys.argv[1] if len(sys.argv) > 1 else "Ivy"
    task  = sys.argv[2] if len(sys.argv) > 2 else DEFAULT_TASK

    print("=" * 60)
    print(f"  amber3000 agent loop — shard: {shard}")
    print(f"  任务: {task}")
    print("=" * 60)

    def console_confirm(tool, args):
        print(f"\n  ⚠️  {shard} 请求执行受限工具：{tool}")
        print(f"      参数: {args}")
        answer = input("      允许吗？[y/N] ").strip().lower()
        return answer in ("y", "yes")

    session = get_session(shard)
    result  = run_task(session, task, on_event=print_event, confirm=console_confirm)

    print("\n" + "=" * 60)
    print(f"  ✅ 任务结束 — {result['iterations']} 步 LLM 调用，"
          f"{result['tool_calls']} 次工具调用，"
          f"触顶: {result['hit_cap']}，情绪: {result['emotion']}")
    print("=" * 60)
    print(f"\n{shard} 的汇报：\n")
    print(result["report"])


if __name__ == "__main__":
    main()
