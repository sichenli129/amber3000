"""Bilingual text analysis (pure functions, no database).

All data is synthetic.
Run (from the folder that contains memory_system/):
    python -m unittest discover -s memory_system/tests -t . -v
"""

import unittest

from memory_system import ValidationError
from memory_system.retrieval.tokenizer import (
    MAX_QUERY_CHARS,
    MAX_QUERY_TERMS,
    index_tokens,
    match_expression,
    normalize,
    segments,
)


class NormalizeTests(unittest.TestCase):
    def test_full_width_and_case_fold_together(self):
        self.assertEqual(normalize("ＡＩ Cheesecake"), "ai cheesecake")

    def test_mixed_text_splits_into_cjk_and_word_runs(self):
        self.assertEqual(segments("Ivy今天说cheesecake太甜了!"), [
            (False, "ivy"), (True, "今天说"), (False, "cheesecake"), (True, "太甜了"),
        ])

    def test_punctuation_and_underscores_only_separate(self):
        self.assertEqual(segments("deepseek-v4_pro，好的。"), [
            (False, "deepseek"), (False, "v4"), (False, "pro"), (True, "好的"),
        ])

    def test_digits_stay_with_their_word(self):
        self.assertEqual(segments("NTU2026年"), [(False, "ntu2026"), (True, "年")])


class IndexTokenTests(unittest.TestCase):
    def test_cjk_runs_index_single_characters_and_pairs(self):
        self.assertEqual(index_tokens("北京烤鸭"), "北 京 烤 鸭 北京 京烤 烤鸭")

    def test_single_cjk_character_has_no_pair(self):
        self.assertEqual(index_tokens("茶"), "茶")

    def test_mixed_text(self):
        self.assertEqual(index_tokens("Ivy说AI"), "ivy 说 ai")

    def test_kana_is_treated_like_chinese(self):
        self.assertEqual(index_tokens("すし"), "す し すし")

    def test_text_with_nothing_searchable(self):
        self.assertEqual(index_tokens("!!! ... ？"), "")


class MatchExpressionTests(unittest.TestCase):
    def test_short_english_word_is_exact(self):
        self.assertEqual(match_expression("AI"), '"ai"')

    def test_long_english_word_is_also_a_prefix(self):
        self.assertEqual(match_expression("Cheese"), '"cheese"*')

    def test_numbers_are_never_prefixes(self):
        self.assertEqual(match_expression("2026"), '"2026"')

    def test_one_and_two_character_chinese(self):
        self.assertEqual(match_expression("茶"), '"茶"')
        self.assertEqual(match_expression("北京"), '"北京"')

    def test_longer_chinese_is_a_phrase_of_pairs_in_all_mode(self):
        self.assertEqual(match_expression("北京烤鸭"), '"北京 京烤 烤鸭"')

    def test_any_mode_splits_long_chinese_into_pairs(self):
        self.assertEqual(match_expression("北京烤鸭", mode="any"),
                         '"北京" OR "京烤" OR "烤鸭"')

    def test_mixed_query_joins_terms(self):
        self.assertEqual(match_expression("Ivy 太甜 cheesecake"),
                         '"ivy" AND "太甜" AND "cheesecake"*')

    def test_duplicate_terms_collapse(self):
        self.assertEqual(match_expression("AI ai Ａｉ"), '"ai"')

    def test_query_syntax_cannot_be_injected(self):
        expression = match_expression('ai" OR "x NEAR(a b) col:val *')
        self.assertEqual(expression,
                         '"ai" AND "or" AND "x" AND "near"* AND "a" AND "b" '
                         'AND "col" AND "val"')

    def test_too_many_terms_raise_in_all_mode_and_are_capped_in_any_mode(self):
        query = " ".join(f"w{i}" for i in range(MAX_QUERY_TERMS + 5))
        with self.assertRaises(ValidationError):
            match_expression(query)
        self.assertEqual(match_expression(query, mode="any").count(" OR ") + 1,
                         MAX_QUERY_TERMS)

    def test_turkish_dotted_capital_i_stays_one_word(self):
        self.assertEqual(index_tokens("İstanbul"), "istanbul")
        self.assertEqual(match_expression("istanbul"), '"istanbul"*')

    def test_ideographic_marks_are_cjk(self):
        self.assertEqual(index_tokens("〇〇七"), "〇 〇 七 〇〇 〇七")
        self.assertEqual(index_tokens("人々"), "人 々 人々")

    def test_emoji_only_separate(self):
        self.assertEqual(index_tokens("tea🍵time"), "tea time")
        with self.assertRaises(ValidationError):
            match_expression("🍵")

    def test_rejections(self):
        for bad in ("", "   ", "?!。", None, 42):
            with self.assertRaises(ValidationError):
                match_expression(bad)
        with self.assertRaises(ValidationError):
            match_expression("a" * (MAX_QUERY_CHARS + 1))
        with self.assertRaises(ValidationError):
            match_expression("ai", mode="some")


if __name__ == "__main__":
    unittest.main()
