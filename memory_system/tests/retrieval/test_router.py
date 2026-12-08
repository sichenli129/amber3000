"""The rule Router (router.py): search or not, history, and time windows.

Run (from the folder that contains memory_system/):
    python -m unittest discover -s memory_system/tests -t . -v
"""

import unittest
from datetime import datetime, timezone

from memory_system.retrieval.router import SKIP, Route, is_small_talk, route

NOW = datetime(2026, 11, 10, 12, 0, tzinfo=timezone.utc)


class SmallTalkTests(unittest.TestCase):
    def test_small_talk_is_not_searched(self):
        for message in ("哈哈哈", "哈哈哈哈哈笑死", "嗯嗯", "ok", "好的", "晚安", "早",
                        "lol", "？？？", "😂😂", "thanks!", "在吗", "hmm", "好吧好吧",
                        "", "   ", "OK!!", "Thank you", "good night", "hahaha",
                        "嘿嘿", "收到收到", "行行行", "哦哦哦好", "ＯＫ", "nice!"):
            with self.subTest(message=message):
                self.assertTrue(is_small_talk(message))
                self.assertIs(route(message, NOW), SKIP)

    def test_a_real_question_behind_small_talk_is_searched(self):
        for message in ("哈哈哈 那我的导师是谁来着", "ok 那 deadline 是哪天",
                        "好的 那牙医是几点", "thanks, and when is the ML exam?",
                        "晚安 对了房租交了吗", "你好 我是谁", "E1042", "CS5340", "42",
                        "Wingstop", "狗", "tokyo", "okra"):
            with self.subTest(message=message):
                self.assertFalse(is_small_talk(message))
                self.assertTrue(route(message, NOW).search)


class HistoryTests(unittest.TestCase):
    def test_words_about_the_past_ask_for_older_versions(self):
        for message in ("主人以前住在哪里？", "主人原来的导师是谁？", "之前用什么编辑器",
                        "狗原本的计划是什么？", "论文题目最开始是什么？", "曾经学过什么",
                        "What phone did the owner use previously?",
                        "Where did the owner live before moving to Clementi?",
                        "What was the thesis topic originally?", "I used to live where?",
                        "what was my old editor", "which one did I use before?",
                        "who was the former advisor"):
            with self.subTest(message=message):
                self.assertTrue(route(message, NOW).history)

    def test_ordinary_questions_do_not(self):
        for message in ("主人现在住在哪里？", "Who is the owner's advisor?",
                        "How old is my sister?", "What does the owner drink before class?",
                        "主人上周和谁吃饭了？", "What did the owner do yesterday?",
                        "去年平安夜主人在哪里？"):
            with self.subTest(message=message):
                self.assertFalse(route(message, NOW).history)


class WindowTests(unittest.TestCase):
    def days(self, decided):
        return tuple(day.date().isoformat() for day in decided.window)

    def test_a_relative_time_gives_a_window_only(self):
        decided = route("What did the owner do last week?", NOW)
        self.assertEqual(self.days(decided), ("2026-11-02", "2026-11-09"))
        self.assertFalse(decided.history)
        self.assertIsNone(decided.at)

    def test_a_named_past_period_also_asks_what_was_true_then(self):
        decided = route("2026年9月主人住在哪里？", NOW)
        self.assertEqual(self.days(decided), ("2026-09-01", "2026-10-01"))
        self.assertTrue(decided.history)
        self.assertEqual(decided.at.date().isoformat(), "2026-09-16")
        self.assertTrue(route("Did the owner run any race in 2025?", NOW).history)

    def test_the_current_period_is_not_the_past(self):
        decided = route("2026年11月有什么安排", NOW)
        self.assertEqual(self.days(decided), ("2026-11-01", "2026-12-01"))
        self.assertFalse(decided.history)
        self.assertIsNone(decided.at)

    def test_no_time_no_window(self):
        decided = route("主人对什么过敏？", NOW)
        self.assertEqual(decided, Route(search=True, reason="default"))

    def test_the_reason_names_what_matched(self):
        self.assertIn("上周", route("上周主人以前的事", NOW).reason)
        self.assertIn("history words", route("上周主人以前的事", NOW).reason)


class ArgumentTests(unittest.TestCase):
    def test_now_needs_a_timezone_and_message_must_be_text(self):
        with self.assertRaises(ValueError):
            route("hello there", datetime(2026, 11, 10))
        with self.assertRaises(TypeError):
            route(None, NOW)


if __name__ == "__main__":
    unittest.main()
