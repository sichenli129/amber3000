"""The Stage 4 meaning-search benchmark runs end to end (fake embedder only;
no model, no network, temporary database)."""

import unittest

from core.memory_v2.bench.cases import MEMORIES, QUERIES
from core.memory_v2.bench.run import evaluate
from memory_system.tests.fake_embedder import HashingEmbedder


class BenchTests(unittest.TestCase):
    def test_cases_are_consistent(self):
        groups = {g for g, _, _ in QUERIES}
        self.assertEqual(groups, {"en", "zh", "cross", "mixed", "none"})
        for group, query, relevant in QUERIES:
            self.assertTrue(relevant <= set(MEMORIES), query)
            self.assertEqual(group == "none", not relevant, query)

    def test_report_shape_with_the_fake_embedder(self):
        report = evaluate(HashingEmbedder(key="hashing-baseline:256", dimensions=256))
        self.assertEqual(report["overall"]["queries"],
                         sum(1 for g, _, _ in QUERIES if g != "none"))
        for name in ("hit@1", "hit@5", "mrr"):
            self.assertTrue(0.0 <= report["overall"][name] <= 1.0)
        self.assertEqual(len(report["none_top_scores"]), 8)
        self.assertIn("fulltext_overall", report)


if __name__ == "__main__":
    unittest.main()
