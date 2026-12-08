"""agent_eval/harness.py — headless, scored, repeatable eval for the agent loop.

THE DASHBOARD. Runs every task in agent_eval/tasks.py through the real agent
loop, scores each with a deterministic checker, and reports a pass-RATE. Writes a
timestamped JSON to agent_eval/results/ so you can watch the number move as you
harden the system (especially with weaker tools, where a feedback loop is the
difference between progress and thrashing).

Run (from the project root):
    python -m agent_eval.harness                       # Ivy, all tasks, 1 attempt
    python -m agent_eval.harness --repeat 3            # 3 attempts each → real rate
    python -m agent_eval.harness --shard Nomi
    python -m agent_eval.harness --tasks classify,numbers
    python -m agent_eval.harness --verbose             # show every tool call

Safety / honesty (all enforced, none optional):
  • Tasks use ONLY the safe jailed file tools. confirm=None → the gate auto-DENIES
    run_command, so the harness never runs unattended PowerShell. The gate is not
    bypassed; tasks are simply designed not to need it.
  • run_task uses prepare_turn only (side-effect-free) → NO shard memory is written.
  • Each task is scoped to agent_workspace/<id>/ and cleaned before each attempt;
    your other workspace files are never touched.
"""

import argparse
import json
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path

# Allow both `python -m agent_eval.harness` and `python agent_eval/harness.py`.
_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

try:
    sys.stdout.reconfigure(encoding="utf-8")  # Windows console emits gibberish otherwise
except Exception:
    pass

from core import agent_tools
from core.agent_loop import run_task
from core.registry import get_session
from agent_eval.safe_commands import allowlist_confirm
from agent_eval.tasks import TASKS

RESULTS_DIR = Path(__file__).resolve().parent / "results"


def _clean_task_folder(task_id: str) -> None:
    """Remove agent_workspace/<task_id>/ so each attempt starts from a clean seed."""
    folder = agent_tools.WORKSPACE / task_id
    if folder.exists():
        shutil.rmtree(folder, ignore_errors=True)


def _make_event_printer(verbose: bool):
    def on_event(ev):
        if not verbose:
            return
        kind = ev.get("type")
        if kind == "tool_call":
            print(f"      🔧 {ev['tool']} {ev.get('args')}")
        elif kind == "tool_result":
            preview = str(ev.get("preview", "")).replace("\n", " ⏎ ")
            print(f"      📄 {preview}")
        elif kind == "stall_nudge":
            print(f"      ⚠️ 叙述停滞，第 {ev.get('attempt')} 次提醒")
        elif kind == "cap_reached":
            print(f"      ⛔ 触顶（{ev.get('iterations')} 步）")
        elif kind == "confirm_result":
            print(f"      {'🔓 允许命令' if ev.get('approved') else '🔒 拒绝命令'} {ev.get('tool')}")
    return on_event


def run_one(session, task: dict, verbose: bool) -> dict:
    """Run a single task once and score it. Returns one attempt record."""
    _clean_task_folder(task["id"])
    task["setup"](agent_tools.WORKSPACE)

    # Command tasks get the eval-only safe-list confirm; everything else denies
    # all non-safe tools (confirm=None). The live app gate is untouched either way.
    confirm = allowlist_confirm if task.get("allow_commands") else None

    t0 = time.time()
    try:
        result = run_task(
            session, task["prompt"],
            on_event=_make_event_printer(verbose),
            confirm=confirm,
        )
        error = None
    except Exception as e:  # a crashed run is a failed attempt, never a crashed harness
        result = {"report": f"(run_task 抛出异常：{e})", "emotion": "worried",
                  "iterations": 0, "hit_cap": False, "tool_calls": 0}
        error = f"{type(e).__name__}: {e}"
    seconds = round(time.time() - t0, 1)

    if error is None:
        try:
            passed, reason = task["check"](agent_tools.WORKSPACE, result)
        except Exception as e:
            passed, reason = False, f"checker 出错：{e}"
    else:
        passed, reason = False, error

    return {
        "passed": passed,
        "reason": reason,
        "iterations": result.get("iterations"),
        "tool_calls": result.get("tool_calls"),
        "hit_cap": result.get("hit_cap"),
        "emotion": result.get("emotion"),
        "report": result.get("report"),
        "seconds": seconds,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="amber3000 agent-loop eval harness")
    ap.add_argument("--shard", default="Ivy", help="which shard to evaluate (default: Ivy)")
    ap.add_argument("--repeat", type=int, default=1, help="attempts per task (default: 1)")
    ap.add_argument("--tasks", default="", help="comma-separated task ids (default: all)")
    ap.add_argument("--verbose", action="store_true", help="print every tool call")
    args = ap.parse_args()

    wanted = {t.strip() for t in args.tasks.split(",") if t.strip()}
    tasks = [t for t in TASKS if not wanted or t["id"] in wanted]
    if not tasks:
        print(f"没有匹配的任务。可用：{[t['id'] for t in TASKS]}")
        return

    session = get_session(args.shard)
    model = session.prepare_turn("ping").get("model", "?")  # cheap: no API call

    print("=" * 64)
    print(f"  agent eval — shard: {args.shard}   model: {model}   repeat: {args.repeat}")
    print(f"  tasks: {[t['id'] for t in tasks]}")
    print("=" * 64)

    records = []
    for task in tasks:
        attempts = []
        for i in range(args.repeat):
            print(f"\n▶ {task['id']}  ({task['title']})  —  第 {i + 1}/{args.repeat} 次")
            rec = run_one(session, task, args.verbose)
            mark = "✅ PASS" if rec["passed"] else "❌ FAIL"
            print(f"   {mark}  ({rec['reason']})  "
                  f"[{rec['iterations']} 步 / {rec['tool_calls']} 工具 / {rec['seconds']}s"
                  f"{' / 触顶' if rec['hit_cap'] else ''}]")
            attempts.append(rec)
        passes = sum(1 for a in attempts if a["passed"])
        records.append({
            "id": task["id"], "title": task["title"], "note": task["note"],
            "passes": passes, "attempts_n": len(attempts),
            "pass_rate": round(passes / len(attempts), 3),
            "attempts": attempts,
        })

    total_attempts = sum(r["attempts_n"] for r in records)
    total_passes = sum(r["passes"] for r in records)
    overall = round(total_passes / total_attempts, 3) if total_attempts else 0.0

    print("\n" + "=" * 64)
    print("  结果汇总")
    print("-" * 64)
    for r in records:
        bar = "█" * int(r["pass_rate"] * 10) + "·" * (10 - int(r["pass_rate"] * 10))
        print(f"  {r['id']:<10} {bar} {r['passes']}/{r['attempts_n']}   ({r['note']})")
    print("-" * 64)
    print(f"  总分: {total_passes}/{total_attempts} = {overall:.0%}")
    print("=" * 64)

    RESULTS_DIR.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out = RESULTS_DIR / f"eval_{args.shard}_{stamp}.json"
    out.write_text(json.dumps({
        "timestamp": datetime.now().isoformat(timespec="seconds"),
        "shard": args.shard, "model": model, "repeat": args.repeat,
        "overall_pass_rate": overall,
        "total_passes": total_passes, "total_attempts": total_attempts,
        "results": records,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n📊 结果已存档：{out.relative_to(_ROOT)}")


if __name__ == "__main__":
    main()
