"""Measure a Router on the routing cases: how often it decides right, and how fast.

    python -m core.memory_v2.bench.route_run            (the rule Router)
    python -m core.memory_v2.bench.route_run --llm      (also the LLM Router)

Two sets: "dev" (the recall evaluation queries, which the rules were
developed against) and "holdout" (route_holdout.py, never used for tuning).
A case counts as right when all three decisions are right: search or not,
older versions or not, and the time window (exact days). ``--llm`` sends the
synthetic messages to the DeepSeek API.
"""

import argparse
import statistics
import sys
import time

from memory_system.retrieval.router import route as rule_route

from .recall_queries import QUERIES
from .recall_world import NOW
from .route_holdout import ANY, HOLDOUT


def cases():
    """(set name, message, search, history or None, window or None or ANY)."""
    for category, text, _, _, expected in QUERIES:
        search = expected.get("search", True)
        history = None if category == "event" or not search else expected.get("history", False)
        yield "dev", text, search, history, expected.get("window") if search else ANY
    for text, search, history, window in HOLDOUT:
        yield "holdout", text, search, history, window


def judge(decided, search, history, window):
    """The names of the decisions ``decided`` got wrong (empty: all right)."""
    if decided.search != search:
        return ["search"]
    wrong = []
    if search:
        if history is not None and decided.history != history:
            wrong.append("history")
        got = (tuple(day.date().isoformat() for day in decided.window)
               if decided.window else None)
        if window != ANY and got != window:
            wrong.append("window")
    return wrong


def evaluate(router):
    report = {}
    for name in ("dev", "holdout"):
        rows = [c for c in cases() if c[0] == name]
        mistakes, latencies = [], []
        counts = {"search": 0, "history": 0, "window": 0}
        for _, text, search, history, window in rows:
            started = time.perf_counter()
            decided = router(text, NOW)
            latencies.append(time.perf_counter() - started)
            wrong = judge(decided, search, history, window)
            for part in wrong:
                counts[part] += 1
            if wrong:
                mistakes.append((text, wrong))
        report[name] = {
            "cases": len(rows), "right": len(rows) - len(mistakes),
            "accuracy": (len(rows) - len(mistakes)) / len(rows),
            "wrong_by_decision": counts, "mistakes": mistakes,
            "median_ms": statistics.median(latencies) * 1000,
            "worst_ms": max(latencies) * 1000,
        }
    return report


def show(label, report, out):
    for name, r in report.items():
        print(f"{label:<6} {name:<8} {r['right']}/{r['cases']} right "
              f"({r['accuracy']:.0%}); wrong: {r['wrong_by_decision']}; "
              f"median {r['median_ms']:.2f} ms, worst {r['worst_ms']:.0f} ms", file=out)
        for text, wrong in r["mistakes"]:
            print(f"         miss {wrong}: {text}", file=out)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m core.memory_v2.bench.route_run")
    parser.add_argument("--llm", action="store_true",
                        help="also measure the LLM Router (calls the DeepSeek API)")
    args = parser.parse_args(argv)
    show("rules", evaluate(rule_route), sys.stdout)
    if args.llm:
        from ..llm_router import LlmRouter
        router = LlmRouter()
        show("llm", evaluate(router), sys.stdout)
        print(f"llm replies that could not be used: {router.fallbacks}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
