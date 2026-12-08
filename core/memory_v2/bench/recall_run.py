"""Run the Stage 5 recall evaluation end to end.

    python -m core.memory_v2.bench.recall_run --preset local-qwen3-0.6b
    python -m core.memory_v2.bench.recall_run --fake           (no model: plumbing only)
    options: --router rules|llm|none   --keep DIR   --json OUT   --verbose

Builds the synthetic world (recall_world.py) in a temporary database (never
shared_state/), embeds it through the real store, then asks every query of
recall_queries.py through ``memory_system.retrieval.recall`` as the agent "ivy", the
path a chat turn will use. ``--keep DIR`` keeps that synthetic database so a
later run skips the slow embedding. Text is sent to the chosen embedder
only (and the messages to DeepSeek with ``--router llm``).

For comparison the same queries also run as plain meaning search (top 5,
same min_score, no Router): the Stage 4 baseline.

Measures, per category:
- recall: share of the needed memories that were returned;
- first: the first returned memory is a needed (or acceptable) one;
- extra: returned memories that are neither needed nor acceptable;
- silent: "abstain" and "chitchat" queries that correctly returned nothing;
and overall: memories and tokens per answered query, time per query, and
the two hard gates, which must be 0: another agent's private memory shown,
and a replaced fact shown as current.
"""

import argparse
import json
import os
import statistics
import sys
import tempfile
import time

from memory_system import ActorContext, MemoryStore, initialize_database, recall
from memory_system.retrieval.router import Route, route as rule_route

from .recall_queries import CATEGORIES, QUERIES
from .recall_world import NOW, OTHER_AGENTS_PRIVATE, READER, WORLD, WorldClock, populate

SILENT = ("abstain", "chitchat")
DATABASE = "recall_bench.sqlite3"


def open_world(embedder, folder):
    """(store, {memory id: label}) for the synthetic world in ``folder``."""
    path = os.path.join(folder, DATABASE)
    clock = WorldClock()
    if os.path.exists(path):
        store = MemoryStore(path, embedder=embedder, clock=clock).open()
        by_text = {entry["text"]: entry["label"] for entry in WORLD}
        # Memories another runner added to a kept database have no label.
        labels = {m.id: by_text[m.text] for m in store.list_memories(
            include_superseded=True, limit=10_000) if m.text in by_text}
    else:
        initialize_database(path, clock=clock)
        store = MemoryStore(path, embedder=embedder, clock=clock).open()
        labels = populate(store, clock)
    return store, labels


def _score(rows):
    answered = [r for r in rows if r["category"] not in SILENT]
    report = {"categories": {}}
    for category in CATEGORIES:
        group = [r for r in rows if r["category"] == category]
        if not group:
            continue
        if category in SILENT:
            report["categories"][category] = {
                "queries": len(group),
                "silent": sum(1 for r in group if not r["returned"]) / len(group)}
        else:
            report["categories"][category] = {
                "queries": len(group),
                "recall": statistics.mean(r["recall"] for r in group),
                "first": statistics.mean(r["first"] for r in group),
                "extra": statistics.mean(r["extra"] for r in group)}
    report["overall"] = {
        "queries": len(answered),
        "recall": statistics.mean(r["recall"] for r in answered),
        "first": statistics.mean(r["first"] for r in answered),
        "extra": statistics.mean(r["extra"] for r in answered),
        "memories": statistics.mean(len(r["returned"]) for r in answered),
        "tokens": statistics.mean(r["tokens"] for r in answered),
        "silent": statistics.mean(0 if r["returned"] else 1
                                  for r in rows if r["category"] in SILENT),
    }
    report["private_leaks"] = sum(r["private_leak"] for r in rows)
    report["stale_as_current"] = sum(r["stale"] for r in rows)
    return report


def _row(category, text, relevant, acceptable, returned, tokens, seconds, history):
    """``returned``: [(label, is_current)] in prompt order."""
    labels = [label for label, _ in returned]
    fine = relevant | acceptable
    return {
        "category": category, "query": text, "returned": labels, "tokens": tokens,
        "seconds": seconds,
        "recall": len(relevant & set(labels)) / len(relevant) if relevant else 0.0,
        "first": 1.0 if labels and labels[0] in fine else 0.0,
        "extra": sum(1 for label in labels if label not in fine),
        "private_leak": sum(1 for label in labels if label in OTHER_AGENTS_PRIVATE),
        # A replaced fact must never look current, and must not appear at all
        # unless the question asked about the past.
        "stale": sum(1 for label, current in returned
                     if not current and not history) + sum(
            1 for label, current in returned
            if current and _replaced.get(label, False)),
    }


_replaced = {entry["replaces"]: True for entry in WORLD if entry.get("replaces")}


def evaluate(embedder, *, router=rule_route, min_score=None, folder=None, **options):
    """The full report: recall through the Router, and the plain-search baseline."""
    with tempfile.TemporaryDirectory(prefix="memory_v2_bench_") as temporary:
        store, labels = open_world(embedder, folder or temporary)
        try:
            started = time.perf_counter()
            if embedder is not None:
                store.sync_embeddings(batch_size=16)
            embed_seconds = time.perf_counter() - started
            view = store.agent_view(ActorContext("agent", READER))
            rows, baseline = [], []
            for category, text, relevant, acceptable, expected in QUERIES:
                started = time.perf_counter()
                result = recall(view, text, now=NOW, router=router, min_score=min_score,
                                **options)
                seconds = time.perf_counter() - started
                rows.append(_row(
                    category, text, relevant, acceptable,
                    [(labels[m.memory.record.id], m.memory.is_current)
                     for m in result.memories],
                    result.tokens, seconds, result.route.history))
                rows[-1]["route"] = result.route.reason
                rows[-1]["degraded"] = result.degraded
                try:
                    hits = view.vector_search(text, limit=5, min_score=min_score)
                except Exception:      # no embedder: the baseline has nothing
                    hits = ()
                baseline.append(_row(
                    category, text, relevant, acceptable,
                    [(labels[h.memory.record.id], h.memory.is_current) for h in hits],
                    0, 0.0, False))
        finally:
            store.close()
    report = _score(rows)
    report.update(
        embedder=getattr(embedder, "key", None), min_score=min_score,
        memories_in_world=len(WORLD), embed_seconds=round(embed_seconds, 1),
        query_ms_median=round(statistics.median(r["seconds"] for r in rows) * 1000, 1),
        baseline=_score(baseline), rows=rows)
    return report


def _print(report, out, verbose=False):
    def line(name, s):
        if "silent" in s and "recall" not in s:
            return f"  {name:<9} {s['queries']:>3} queries  silent {s['silent']:.2f}"
        return (f"  {name:<9} {s['queries']:>3} queries  recall {s['recall']:.2f}  "
                f"first {s['first']:.2f}  extra {s['extra']:.1f}")

    print(f"Embedder: {report['embedder']}  min_score {report['min_score']}  "
          f"({report['memories_in_world']} memories)", file=out)
    for title, part in (("recall (Router + merged search + budget)", report),
                        ("baseline: plain meaning search, top 5", report["baseline"])):
        overall = part["overall"]
        print(f"{title}", file=out)
        print(line("overall", overall) + f"  silent {overall['silent']:.2f}  "
              f"{overall['memories']:.1f} memories / {overall['tokens']:.0f} tokens "
              "per answered query", file=out)
        for name, s in part["categories"].items():
            print(line(name, s), file=out)
        print(f"  hard gates: other agents' private shown {part['private_leaks']}, "
              f"replaced fact shown as current {part['stale_as_current']}", file=out)
    print(f"embedding the world {report['embed_seconds']} s; "
          f"recall median {report['query_ms_median']} ms per query", file=out)
    if verbose:
        for r in report["rows"]:
            wrong = (r["returned"] if r["category"] in SILENT
                     else r["recall"] < 1 or not r["first"])
            if wrong:
                print(f"  [{r['category']}] {r['query']} -> {r['returned']} "
                      f"(recall {r['recall']:.2f}; {r['route']})", file=out)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m core.memory_v2.bench.recall_run")
    parser.add_argument("--preset", help="an embedder preset name")
    parser.add_argument("--fake", action="store_true",
                        help="no embedder model: full-text only (plumbing check)")
    parser.add_argument("--router", choices=("rules", "llm", "none"), default="rules")
    parser.add_argument("--min-score", type=float, help="override the preset's value")
    parser.add_argument("--keep", help="folder that keeps the synthetic database")
    parser.add_argument("--json", help="also write the full report here")
    parser.add_argument("--verbose", action="store_true", help="list imperfect queries")
    args = parser.parse_args(argv)
    embedder, min_score = None, args.min_score
    if args.preset:
        from ..embedders import EmbedderChoice, build_embedder, get_preset
        preset = get_preset(args.preset)
        embedder = build_embedder(EmbedderChoice(preset))
        min_score = preset.min_score if min_score is None else min_score
    elif not args.fake:
        parser.error("give --preset NAME or --fake")
    if args.router == "llm":
        from ..llm_router import LlmRouter
        router = LlmRouter()
    elif args.router == "none":
        router = lambda message, now: Route(search=True, reason="no router")  # noqa: E731
    else:
        router = rule_route
    if args.keep:
        os.makedirs(args.keep, exist_ok=True)
    report = evaluate(embedder, router=router, min_score=min_score, folder=args.keep)
    _print(report, sys.stdout, args.verbose)
    if args.json:
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump(report, fh, ensure_ascii=False, indent=2)
    return 0


if __name__ == "__main__":
    sys.exit(main())
