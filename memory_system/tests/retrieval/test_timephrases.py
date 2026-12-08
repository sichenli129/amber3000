"""Time expressions in Chinese and English (timephrases.py): pure functions.

"Now" is fixed at Tuesday 2026-11-10 12:00 UTC.

Run (from the folder that contains memory_system/):
    python -m unittest discover -s memory_system/tests -t . -v
"""

import unittest
from datetime import datetime, timedelta, timezone

from memory_system.retrieval.timephrases import find_time_phrase, small_number

NOW = datetime(2026, 11, 10, 12, 0, tzinfo=timezone.utc)


def window(message, now=NOW):
    phrase = find_time_phrase(message, now)
    if phrase is None:
        return None
    return phrase.start.date().isoformat(), phrase.end.date().isoformat()


class RelativePhraseTests(unittest.TestCase):
    CASES = {
        "主人昨天做了什么？": ("2026-11-09", "2026-11-10"),
        "前天吃了什么": ("2026-11-08", "2026-11-09"),
        "大前天的会": ("2026-11-07", "2026-11-08"),
        "今天有什么安排": ("2026-11-10", "2026-11-11"),
        "昨晚几点睡的": ("2026-11-09", "2026-11-10"),
        "上周和谁吃饭了": ("2026-11-02", "2026-11-09"),
        "上个星期去哪了": ("2026-11-02", "2026-11-09"),
        "上上周的事": ("2026-10-26", "2026-11-02"),
        "这周跑步了吗": ("2026-11-09", "2026-11-16"),
        "上个月去哪里玩了": ("2026-10-01", "2026-11-01"),
        "这个月交房租了吗": ("2026-11-01", "2026-12-01"),
        "去年平安夜在哪里": ("2025-01-01", "2026-01-01"),
        "前年的事": ("2024-01-01", "2025-01-01"),
        "三天前发生了什么": ("2026-11-07", "2026-11-08"),
        "两周前的会议": ("2026-10-26", "2026-11-02"),
        "两个月前买的": ("2026-09-01", "2026-10-01"),
        "最近在读什么书": ("2026-11-03", "2026-11-11"),
        "What did the owner do yesterday?": ("2026-11-09", "2026-11-10"),
        "what did I eat the day before yesterday": ("2026-11-08", "2026-11-09"),
        "Who called last night?": ("2026-11-09", "2026-11-10"),
        "What did the owner do last week?": ("2026-11-02", "2026-11-09"),
        "anything this week": ("2026-11-09", "2026-11-16"),
        "What happened last month?": ("2026-10-01", "2026-11-01"),
        "the trip last year": ("2025-01-01", "2026-01-01"),
        "What did I do two weeks ago?": ("2026-10-26", "2026-11-02"),
        "3 days ago": ("2026-11-07", "2026-11-08"),
        "a month ago": ("2026-10-01", "2026-11-01"),
        "what have I been reading recently": ("2026-11-03", "2026-11-11"),
    }

    def test_relative_phrases(self):
        for message, expected in self.CASES.items():
            with self.subTest(message=message):
                self.assertEqual(window(message), expected)
                self.assertFalse(find_time_phrase(message, NOW).calendar)

    def test_month_arithmetic_crosses_the_year(self):
        january = datetime(2026, 1, 15, 8, 0, tzinfo=timezone.utc)
        self.assertEqual(window("上个月", january), ("2025-12-01", "2026-01-01"))
        self.assertEqual(window("two months ago", january), ("2025-11-01", "2025-12-01"))
        december = datetime(2026, 12, 31, 23, 0, tzinfo=timezone.utc)
        self.assertEqual(window("这个月", december), ("2026-12-01", "2027-01-01"))

    def test_weeks_start_on_monday(self):
        sunday = datetime(2026, 11, 15, 22, 0, tzinfo=timezone.utc)
        self.assertEqual(window("这周", sunday), ("2026-11-09", "2026-11-16"))
        monday = datetime(2026, 11, 16, 0, 30, tzinfo=timezone.utc)
        self.assertEqual(window("last week", monday), ("2026-11-09", "2026-11-16"))


class CalendarPhraseTests(unittest.TestCase):
    CASES = {
        "2026年9月主人住在哪里？": ("2026-09-01", "2026-10-01"),
        "2025年毕业了吗": ("2025-01-01", "2026-01-01"),
        "2026年11月6日为什么没去上课": ("2026-11-06", "2026-11-07"),
        "十一月六号主人为什么没去上课？": ("2026-11-06", "2026-11-07"),
        "11月3号和谁吃饭": ("2026-11-03", "2026-11-04"),
        "去年三月在忙什么": ("2025-03-01", "2025-04-01"),
        "今年3月6号": ("2026-03-06", "2026-03-07"),
        "十月份都干了什么": ("2026-10-01", "2026-11-01"),
        "2026-11-06 的记录": ("2026-11-06", "2026-11-07"),
        "Where was the owner living in September 2026?": ("2026-09-01", "2026-10-01"),
        "Did the owner run any race in 2025?": ("2025-01-01", "2026-01-01"),
        "what happened on November 3rd": ("2026-11-03", "2026-11-04"),
        "Nov 6, 2025": ("2025-11-06", "2025-11-07"),
        "Did I go anywhere in October?": ("2026-10-01", "2026-11-01"),
    }

    def test_calendar_phrases(self):
        for message, expected in self.CASES.items():
            with self.subTest(message=message):
                self.assertEqual(window(message), expected)

    def test_named_periods_are_marked_calendar(self):
        self.assertTrue(find_time_phrase("2026年9月", NOW).calendar)
        self.assertTrue(find_time_phrase("in 2025", NOW).calendar)
        self.assertEqual(find_time_phrase("2026年9月", NOW).unit, "month")
        self.assertEqual(find_time_phrase("in 2025", NOW).unit, "year")

    def test_the_longer_phrase_wins(self):
        self.assertEqual(find_time_phrase("in September 2026", NOW).text,
                         "in september 2026")
        self.assertEqual(find_time_phrase("去年三月", NOW).text, "去年三月")

    def test_the_first_phrase_wins(self):
        self.assertEqual(window("昨天说的上个月的事"), ("2026-11-09", "2026-11-10"))


class NotATimePhraseTests(unittest.TestCase):
    def test_future_and_plain_messages_have_no_window(self):
        for message in ("明天要交什么", "下周有什么 deadline", "next week's plan",
                        "Where is the owner flying to in December?", "十二月的机票",
                        "主人现在住在哪里？", "What is the owner's shoe size?", "",
                        "三个月的预算", "E1042", "decide 5 things", "may I ask"):
            with self.subTest(message=message):
                self.assertIsNone(window(message))

    def test_impossible_dates_are_ignored(self):
        self.assertIsNone(window("2026-02-30"))
        self.assertIsNone(window("13月40号"))
        # A year with a nonsense month still names the year.
        self.assertEqual(window("2026年13月"), ("2026-01-01", "2027-01-01"))

    def test_windows_keep_the_timezone_of_now(self):
        singapore = timezone(timedelta(hours=8))
        late = datetime(2026, 11, 10, 0, 30, tzinfo=singapore)   # still Nov 9 in UTC
        phrase = find_time_phrase("昨天", late)
        self.assertEqual(phrase.start, datetime(2026, 11, 9, tzinfo=singapore))
        self.assertEqual(phrase.end - phrase.start, timedelta(days=1))


class SmallNumberTests(unittest.TestCase):
    def test_digits_and_chinese_numerals(self):
        for text, value in (("3", 3), ("三", 3), ("两", 2), ("十", 10), ("十一", 11),
                            ("二十", 20), ("二十五", 25), ("31", 31)):
            self.assertEqual(small_number(text), value)

    def test_not_a_number(self):
        for text in ("", "三四", "abc"):
            with self.assertRaises(ValueError):
                small_number(text)


if __name__ == "__main__":
    unittest.main()
