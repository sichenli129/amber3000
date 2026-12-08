"""The merging rule (fusion.py): pure functions, no database.

Run (from the folder that contains memory_system/):
    python -m unittest discover -s memory_system/tests -t . -v
"""

import unittest

from memory_system.retrieval import fusion


def ids(fused):
    return [item[0] for item in fused]


class RelativeScoreTests(unittest.TestCase):
    def test_scores_are_relative_to_the_best_match(self):
        self.assertEqual(fusion.relative_scores([("a", 4.0), ("b", 1.0)]),
                         {"a": 1.0, "b": 0.25})

    def test_empty_and_all_zero(self):
        self.assertEqual(fusion.relative_scores([]), {})
        self.assertEqual(fusion.relative_scores([("a", 0.0)]), {"a": 0.0})


class FuseTests(unittest.TestCase):
    def test_meaning_leads(self):
        # "b" is the best full-text match but clearly further in meaning.
        fused = fusion.fuse({"a": 0.70, "b": 0.50}, {"b": 1.0, "a": 0.1}, ())
        self.assertEqual(ids(fused), ["a", "b"])

    def test_words_break_near_ties(self):
        fused = fusion.fuse({"a": 0.60, "b": 0.59}, {"b": 1.0}, ())
        self.assertEqual(ids(fused), ["b", "a"])
        self.assertAlmostEqual(fused[0][1], 0.59 + fusion.DEFAULT_LEXICAL_WEIGHT)

    def test_nothing_close_returns_nothing(self):
        self.assertEqual(fusion.fuse({"a": 0.30}, {"a": 1.0}, (), min_score=0.45), [])
        self.assertEqual(fusion.fuse({}, {}, (), min_score=0.45), [])

    def test_without_min_score_everything_scored_is_returned(self):
        self.assertEqual(ids(fusion.fuse({"a": 0.30, "b": 0.10}, {}, ())), ["a", "b"])

    def test_floor_drops_single_weak_results(self):
        fused = fusion.fuse({"a": 0.70, "b": 0.41, "c": 0.20}, {}, (), min_score=0.45)
        self.assertEqual(ids(fused), ["a", "b"])      # default floor: 0.45 - 0.06
        fused = fusion.fuse({"a": 0.70, "b": 0.41}, {}, (), min_score=0.45, floor=0.45)
        self.assertEqual(ids(fused), ["a"])

    def test_every_word_rescues_a_memory(self):
        # Low cosine and below the gate, but it contains every query word.
        fused = fusion.fuse({"a": 0.20}, {"a": 1.0}, {"a"}, min_score=0.45)
        self.assertEqual(ids(fused), ["a"])
        self.assertTrue(fused[0][4])

    def test_a_memory_without_a_vector_is_kept_only_when_exact(self):
        fused = fusion.fuse({"a": 0.60}, {"b": 1.0, "c": 0.9}, {"b"}, min_score=0.45)
        self.assertEqual(set(ids(fused)), {"a", "b"})
        by_id = {item[0]: item for item in fused}
        self.assertIsNone(by_id["b"][2])                         # no cosine
        self.assertAlmostEqual(by_id["b"][1], 0.45 + fusion.DEFAULT_LEXICAL_WEIGHT)

    def test_without_meaning_search_exact_matches_come_first(self):
        fused = fusion.fuse(None, {"a": 1.0, "b": 0.4}, {"b"})
        self.assertEqual(ids(fused), ["b", "a"])
        self.assertTrue(all(item[2] is None for item in fused))

    def test_merging_never_invents_a_memory(self):
        fused = fusion.fuse({"a": 0.6}, {"b": 1.0}, {"c"}, min_score=0.1)
        self.assertLessEqual(set(ids(fused)), {"a", "b", "c"})


if __name__ == "__main__":
    unittest.main()
