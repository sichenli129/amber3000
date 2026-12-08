"""Choosing what fits the prompt (budget.py): pure functions.

Run (from the folder that contains memory_system/):
    python -m unittest discover -s memory_system/tests -t . -v
"""

import unittest

from memory_system.retrieval.budget import Candidate, estimate_tokens, select


def C(key, cosine, text=None, pinned=False):
    return Candidate(key=key, text=text or f"memory {key}", cosine=cosine, pinned=pinned)


def keys(result):
    return [candidate.key for candidate, _ in result[0]]


class EstimateTests(unittest.TestCase):
    def test_chinese_counts_per_character_english_per_four(self):
        self.assertEqual(estimate_tokens("主人喜欢喝茶"), 6 + 2)
        self.assertEqual(estimate_tokens("abcdefgh"), 2 + 2)
        self.assertEqual(estimate_tokens(""), 2)
        self.assertGreater(estimate_tokens("主人 likes tea"), estimate_tokens("主人"))

    def test_the_estimate_leans_high(self):
        # About 1.3 real tokens per English word; the estimate must not be lower.
        text = "The owner prefers small reviewable commits over large ones."
        self.assertGreaterEqual(estimate_tokens(text), round(len(text.split()) * 1.3))


class SelectTests(unittest.TestCase):
    def test_keeps_the_given_order(self):
        self.assertEqual(keys(select([C("a", 0.8), C("b", 0.75), C("c", 0.7)])),
                         ["a", "b", "c"])

    def test_margin_drops_much_weaker_matches(self):
        result = select([C("a", 0.80), C("b", 0.70), C("c", 0.50)], margin=0.12)
        self.assertEqual(keys(result), ["a", "b"])

    def test_margin_is_measured_from_the_best_not_the_first(self):
        result = select([C("a", 0.50), C("b", 0.80)], margin=0.12)
        self.assertEqual(keys(result), ["b"])

    def test_pinned_and_unscored_candidates_skip_the_margin(self):
        result = select([C("a", 0.80), C("exact", 0.20, pinned=True), C("x", None)],
                        margin=0.12)
        self.assertEqual(keys(result), ["a", "exact", "x"])

    def test_no_margin_keeps_everything(self):
        self.assertEqual(len(keys(select([C("a", 0.9), C("b", 0.1)], margin=None))), 2)

    def test_duplicates_are_kept_once(self):
        result = select([C("a", 0.8, "Likes tea."), C("b", 0.8, "likes  TEA."),
                         C("a", 0.8, "Likes tea."), C("c", 0.8, "Likes coffee.")])
        self.assertEqual(keys(result), ["a", "c"])

    def test_max_memories(self):
        many = [C(str(i), 0.8) for i in range(20)]
        self.assertEqual(len(keys(select(many, max_memories=3))), 3)

    def test_token_budget_skips_what_does_not_fit_and_goes_on(self):
        long_text = "x" * 400                       # ~102 tokens
        result = select([C("a", 0.8, "short one"), C("long", 0.8, long_text),
                         C("b", 0.8, "short two")], token_budget=20)
        self.assertEqual(keys(result), ["a", "b"])
        self.assertLessEqual(result[1], 20)
        self.assertEqual(result[1], sum(tokens for _, tokens in result[0]))

    def test_a_custom_counter_is_used(self):
        result = select([C("a", 0.8), C("b", 0.8)], token_budget=1,
                        count_tokens=lambda text: 1)
        self.assertEqual(keys(result), ["a"])

    def test_nothing_in_nothing_out(self):
        self.assertEqual(select([]), ([], 0))

    def test_bad_limits_are_rejected(self):
        for bad in ({"token_budget": 0}, {"max_memories": 0}, {"max_memories": True}):
            with self.assertRaises(ValueError):
                select([C("a", 0.8)], **bad)


if __name__ == "__main__":
    unittest.main()
