"""The Stage 5 recall evaluation runs end to end and its data is consistent
(no model, no network, temporary database)."""

import unittest
from datetime import datetime

from core.memory_v2.bench import route_run
from core.memory_v2.bench.recall_queries import CATEGORIES, QUERIES
from core.memory_v2.bench.recall_run import evaluate
from core.memory_v2.bench.recall_world import (NOW, OTHER_AGENTS_PRIVATE, READER, SUPERSEDED,
                                               WORLD)
from core.memory_v2.bench.route_holdout import ANY, HOLDOUT
from memory_system.retrieval.router import route
from memory_system.tests.fake_embedder import HashingEmbedder


class WorldTests(unittest.TestCase):
    def test_labels_are_unique_and_versions_point_backwards(self):
        labels = [entry["label"] for entry in WORLD]
        self.assertEqual(len(labels), len(set(labels)))
        when = {entry["label"]: entry["at"] for entry in WORLD}
        for entry in WORLD:
            datetime.fromisoformat(entry["at"])
            if entry.get("replaces"):
                self.assertLess(when[entry["replaces"]], entry["at"], entry["label"])
            if entry.get("event"):
                self.assertLessEqual(entry["event"], entry["at"], entry["label"])
        self.assertGreaterEqual(len(WORLD), 100)
        self.assertTrue(OTHER_AGENTS_PRIVATE and SUPERSEDED)

    def test_queries_refer_to_existing_memories(self):
        labels = {entry["label"] for entry in WORLD}
        seen = set()
        for category, text, relevant, acceptable, expected in QUERIES:
            self.assertIn(category, CATEGORIES)
            self.assertNotIn(text, seen, "duplicate query")
            seen.add(text)
            self.assertTrue(relevant <= labels and acceptable <= labels, text)
            self.assertFalse(relevant & acceptable, text)
            self.assertEqual(category in ("abstain", "chitchat"), not relevant, text)
            # The reader is never expected to get another agent's private memory.
            self.assertFalse((relevant | acceptable) & OTHER_AGENTS_PRIVATE, text)
            if category == "update":
                self.assertFalse((relevant | acceptable) & SUPERSEDED, text)
            self.assertLessEqual(set(expected), {"search", "history", "window", "at"})
        self.assertEqual({q[0] for q in QUERIES}, set(CATEGORIES))
        self.assertGreaterEqual(len(QUERIES), 130)

    def test_holdout_cases_are_well_formed(self):
        for text, search, history, window in HOLDOUT:
            self.assertIsInstance(search, bool)
            self.assertIn(history, (True, False, None))
            if window not in (None, ANY):
                start, end = window
                self.assertLess(datetime.fromisoformat(start), datetime.fromisoformat(end))
        self.assertFalse({q[1] for q in QUERIES} & {case[0] for case in HOLDOUT},
                         "held-out cases must not repeat the development queries")


class RunTests(unittest.TestCase):
    def test_recall_run_report_with_the_fake_embedder(self):
        report = evaluate(HashingEmbedder(key="hashing-baseline:256", dimensions=256),
                          min_score=0.2)
        answered = sum(1 for q in QUERIES if q[0] not in ("abstain", "chitchat"))
        self.assertEqual(report["overall"]["queries"], answered)
        self.assertEqual(len(report["rows"]), len(QUERIES))
        for name in ("recall", "first", "silent"):
            self.assertTrue(0.0 <= report["overall"][name] <= 1.0)
        # The hard gates hold whatever the embedder's quality.
        self.assertEqual(report["private_leaks"], 0)
        self.assertEqual(report["stale_as_current"], 0)
        self.assertEqual(report["baseline"]["private_leaks"], 0)
        # Small talk is never searched, with any embedder.
        self.assertEqual(report["categories"]["chitchat"]["silent"], 1.0)

    def test_recall_run_without_an_embedder_still_answers_by_words(self):
        report = evaluate(None)
        self.assertEqual(report["private_leaks"], 0)
        self.assertEqual(report["stale_as_current"], 0)
        self.assertGreater(report["categories"]["exact"]["recall"], 0.5)
        self.assertTrue(all(row["degraded"] in (None, "no_embedder")
                            for row in report["rows"]))

    def test_rule_router_report(self):
        report = route_run.evaluate(route)
        self.assertEqual(report["dev"]["cases"], len(QUERIES))
        self.assertEqual(report["holdout"]["cases"], len(HOLDOUT))
        # The rules were developed on the dev set; the held-out number is the
        # honest one and must not silently get worse.
        self.assertEqual(report["dev"]["right"], len(QUERIES))
        self.assertGreaterEqual(report["holdout"]["accuracy"], 0.85)
        self.assertEqual(route("ok", NOW).search, False)
        self.assertEqual(READER, "ivy")


if __name__ == "__main__":
    unittest.main()
