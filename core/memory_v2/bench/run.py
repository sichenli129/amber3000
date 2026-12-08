"""Run the meaning-search evaluation for one embedder, end to end.

    python -m core.memory_v2.bench --preset local-qwen3-0.6b [--json OUT]
    python -m core.memory_v2.bench --fake          (stdlib baseline, no model)

Builds a temporary database (never shared_state/), stores the synthetic
memories from cases.py, embeds them through MemoryStore.sync_embeddings, and
asks every query through vector_search_memories, exactly the path the owner
and agents use. Also runs Stage 3 full-text search (mode "any") on the same
set, for comparison. Sends the synthetic text to the chosen embedder only.

Metrics, per group and overall:
- hit@1 / hit@5: a relevant memory is first / in the top 5;
- MRR: mean of 1 / rank of the first relevant memory;
- threshold: the min_score that best separates answerable queries (top hit
  relevant and above it) from "none" queries (top score below it), with
  the accuracy it reaches; the scores it is based on are reported too.
"""

import argparse
import json
import os
import statistics
import sys
import tempfile
import time
import uuid

from memory_system import ActorContext, MemoryStore, initialize_database

from .cases import MEMORIES, QUERIES

OWNER = ActorContext("owner", "owner")
GROUPS = ("en", "zh", "cross", "mixed")


def _populate(store):
    src = store.create_source(OWNER, str(uuid.uuid4()), source_type="manual_import",
                              speaker_role="user", content="synthetic benchmark",
                              channel="bench").outcome_ids("source")[0]
    ids = {}
    for label, text in MEMORIES.items():
        ids[store.create_memory(
            OWNER, str(uuid.uuid4()), text=text, memory_type="semantic",
            subject_type="user", subject_id="owner", attributed_to="user",
            scope_type="shared", content_mode="factual", epistemic_status="asserted",
            event_status="not_applicable", evidence=[(src, "primary")],
        ).outcome_ids("memory")[0]] = label
    return ids


def _rank(labels, relevant):
    for position, label in enumerate(labels, 1):
        if label in relevant:
            return position
    return None


def _summary(rows):
    ranks = [r["rank"] for r in rows]
    return {"queries": len(rows),
            "hit@1": sum(1 for k in ranks if k == 1) / len(rows),
            "hit@5": sum(1 for k in ranks if k and k <= 5) / len(rows),
            "mrr": sum(1 / k for k in ranks if k) / len(rows)}


def _best_threshold(answerable, negatives):
    """(threshold, accuracy) maximizing correct decisions over all queries."""
    candidates = sorted({round(r["top_score"], 3) for r in answerable + negatives})
    best = (None, -1.0)
    for t in candidates + [1.01]:
        correct = sum(1 for r in answerable if r["rank"] == 1 and r["top_score"] >= t)
        correct += sum(1 for r in negatives if r["top_score"] < t)
        accuracy = correct / (len(answerable) + len(negatives))
        if accuracy > best[1]:
            best = (t, accuracy)
    return best


def evaluate(embedder, *, fulltext=True):
    with tempfile.TemporaryDirectory(prefix="memory_v2_bench_") as tmp:
        db = os.path.join(tmp, "bench.sqlite3")
        initialize_database(db)
        with MemoryStore(db, embedder=embedder) as store:
            ids = _populate(store)
            started = time.perf_counter()
            store.sync_embeddings(batch_size=16)
            embed_seconds = time.perf_counter() - started
            rows, latencies = [], []
            for group, query, relevant in QUERIES:
                started = time.perf_counter()
                hits = store.vector_search_memories(query, limit=5)
                latencies.append(time.perf_counter() - started)
                labels = [ids[h.memory.record.id] for h in hits]
                row = {"group": group, "query": query, "top": labels[:3],
                       "rank": _rank(labels, relevant),
                       "top_score": hits[0].score if hits else -1.0,
                       "relevant_score": next((h.score for h in hits
                                               if ids[h.memory.record.id] in relevant),
                                              None)}
                if fulltext:
                    try:
                        ft = store.search_memories(query, mode="any", limit=5)
                        row["fulltext_rank"] = _rank(
                            [ids[h.memory.record.id] for h in ft], relevant)
                    except Exception:  # a query with nothing searchable
                        row["fulltext_rank"] = None
                rows.append(row)
    answerable = [r for r in rows if r["group"] != "none"]
    negatives = [r for r in rows if r["group"] == "none"]
    threshold, accuracy = _best_threshold(answerable, negatives)
    report = {
        "embedder": embedder.key,
        "overall": _summary(answerable),
        "groups": {g: _summary([r for r in answerable if r["group"] == g]) for g in GROUPS},
        "threshold": threshold, "threshold_accuracy": accuracy,
        "relevant_scores_median": statistics.median(
            [r["relevant_score"] for r in answerable if r["relevant_score"] is not None]
            or [0.0]),
        "none_top_scores": sorted(round(r["top_score"], 3) for r in negatives),
        "embed_seconds_40_memories": round(embed_seconds, 2),
        "query_ms_median": round(statistics.median(latencies) * 1000, 1),
        "misses": [(r["group"], r["query"], r["top"]) for r in answerable if r["rank"] != 1],
        "rows": rows,
    }
    if fulltext:
        report["fulltext_overall"] = _summary(
            [dict(r, rank=r["fulltext_rank"]) for r in answerable])
    return report


def _print(report, out):
    o = report["overall"]
    print(f"Embedder: {report['embedder']}", file=out)
    print(f"  overall  hit@1 {o['hit@1']:.2f}  hit@5 {o['hit@5']:.2f}  MRR {o['mrr']:.2f}",
          file=out)
    for group, s in report["groups"].items():
        print(f"  {group:<7}  hit@1 {s['hit@1']:.2f}  hit@5 {s['hit@5']:.2f}  "
              f"MRR {s['mrr']:.2f}  ({s['queries']} queries)", file=out)
    if "fulltext_overall" in report:
        f = report["fulltext_overall"]
        print(f"  full-text (Stage 3, mode any) hit@1 {f['hit@1']:.2f}  hit@5 "
              f"{f['hit@5']:.2f}", file=out)
    print(f"  threshold {report['threshold']} -> accuracy "
          f"{report['threshold_accuracy']:.2f}; relevant median "
          f"{report['relevant_scores_median']:.3f}; 'none' top scores "
          f"{report['none_top_scores']}", file=out)
    print(f"  embed 40 memories {report['embed_seconds_40_memories']} s; "
          f"query median {report['query_ms_median']} ms", file=out)
    for group, query, top in report["misses"]:
        print(f"  miss [{group}] {query} -> {top}", file=out)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m core.memory_v2.bench")
    parser.add_argument("--preset", help="an embedder preset name")
    parser.add_argument("--fake", action="store_true",
                        help="the stdlib hashing embedder (sanity baseline)")
    parser.add_argument("--json", help="also write the full report here")
    args = parser.parse_args(argv)
    if args.fake:
        from memory_system.tests.fake_embedder import HashingEmbedder
        embedder = HashingEmbedder(key="hashing-baseline:256", dimensions=256)
    elif args.preset:
        from ..embedders import EmbedderChoice, build_embedder, get_preset
        embedder = build_embedder(EmbedderChoice(get_preset(args.preset)))
    else:
        parser.error("give --preset NAME or --fake")
    report = evaluate(embedder)
    _print(report, sys.stdout)
    if args.json:
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump(report, fh, ensure_ascii=False, indent=2)
    return 0
