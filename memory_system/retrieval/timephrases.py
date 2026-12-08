"""Finding the time a message talks about ("last week", "去年", "2026年9月").

Pure functions, standard library only, Chinese and English. Given a message
and the current moment, ``find_time_phrase`` returns the first past or
present time expression as a half-open window [start, end) in the same
timezone as ``now`` (calendar days and weeks are the owner's local ones, so
pass ``now`` in the owner's timezone). Weeks start on Monday.

Deliberately small: the common everyday expressions only. Anything it does
not recognize is simply not a time phrase (the Router then searches without
a time preference, which can only miss, never show more). Phrases about the
future ("明天", "next week") are not recognized on purpose: recall looks
back. A month or date without a year ("9月", "Nov 6", "in December") means
this year's; when that is still ahead it is the future and is ignored.

``calendar`` is True when the phrase names a calendar period ("2026年9月",
"in 2025", "March 3") and False when it is relative to now ("昨天",
"last week").
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional

_CN_DIGITS = {"零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
              "六": 6, "七": 7, "八": 8, "九": 9}
_EN_NUMBERS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
               "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "couple of": 2,
               "a couple of": 2, "few": 3, "a few": 3}
_MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august",
           "september", "october", "november", "december")
_N = r"(\d{1,2}|[一二两三四五六七八九十]{1,3})"          # a small number, 3 or 三
_MONTH = "(" + "|".join(f"{name}|{name[:3]}" for name in _MONTHS) + r"|sept)\.?"
_EN_N = r"(\d{1,3}|an?|one|two|three|four|five|six|seven|eight|nine|ten|a couple of|a few)"
_WEEK = r"(?:周|星期|礼拜)"


@dataclass(frozen=True)
class TimePhrase:
    start: datetime      # inclusive
    end: datetime        # exclusive
    unit: str            # "day", "week", "month", "year" or "days"
    calendar: bool       # a named calendar period, not relative to now
    text: str            # the words that matched


def find_time_phrase(message: str, now: datetime) -> Optional[TimePhrase]:
    """The first time expression in ``message`` that is not in the future."""
    text = unicodedata.normalize("NFKC", message).casefold()
    best = None
    for pattern, build in _RULES:
        for match in pattern.finditer(text):
            if best is not None and match.start() >= best[0]:
                break
            try:
                window = build(match, now)
            except ValueError:       # 13月, February 30: not a date
                continue
            if window is None or window[0] > now:
                continue
            start, end, unit, calendar = window
            best = (match.start(), TimePhrase(start, end, unit, calendar, match.group(0)))
            break
    return best[1] if best else None


def small_number(text: str) -> int:
    """3, 三, 十一, 二十五 -> int (ValueError when it is not a number)."""
    if text.isdigit():
        return int(text)
    if not text or any(ch not in _CN_DIGITS and ch != "十" for ch in text):
        raise ValueError(text)
    if "十" not in text:
        if len(text) != 1:
            raise ValueError(text)
        return _CN_DIGITS[text]
    tens, _, ones = text.partition("十")
    return (_CN_DIGITS[tens] if tens else 1) * 10 + (_CN_DIGITS[ones] if ones else 0)


# --- window builders: (start, end, unit, calendar) ---------------------------

def _midnight(moment: datetime) -> datetime:
    return moment.replace(hour=0, minute=0, second=0, microsecond=0)


def _day(now, year, month, day, calendar=True):
    start = _midnight(now).replace(year=year, month=month, day=day)
    return start, start + timedelta(days=1), "day", calendar


def _days_back(now, back, length=1, unit="day"):
    start = _midnight(now) - timedelta(days=back)
    return start, start + timedelta(days=length), unit, False


def _week(now, weeks_back):
    monday = _midnight(now) - timedelta(days=now.weekday() + 7 * weeks_back)
    return monday, monday + timedelta(days=7), "week", False


def _month(now, year, month, calendar):
    year, month = year + (month - 1) // 12, (month - 1) % 12 + 1
    start = _midnight(now).replace(year=year, month=month, day=1)
    following = start.replace(year=year + month // 12, month=month % 12 + 1)
    return start, following, "month", calendar


def _year(now, year, calendar):
    start = _midnight(now).replace(year=year, month=1, day=1)
    return start, start.replace(year=year + 1), "year", calendar


def _month_number(name: str) -> int:
    return next(i for i, month in enumerate(_MONTHS, 1) if month.startswith(name[:3]))


_CN_YEAR = {"今年": 0, "去年": 1, "前年": 2}
_CN_DAY = {"今天": 0, "今日": 0, "今晚": 0, "今早": 0, "刚才": 0, "刚刚": 0,
           "昨天": 1, "昨日": 1, "昨晚": 1, "前天": 2, "大前天": 3}
_EN_DAY = {"today": 0, "tonight": 0, "this morning": 0, "this afternoon": 0,
           "this evening": 0, "yesterday": 1, "last night": 1,
           "the day before yesterday": 2, "day before yesterday": 2}
_UNIT_DAYS = {"day": 1, "week": 7, "month": 30, "year": 365}


def _rule(pattern, build):
    return re.compile(pattern), build


def _en_ago(match, now):
    count = _EN_NUMBERS.get(match.group(1)) or int(match.group(1))
    unit = match.group(2)
    if unit == "day":
        return _days_back(now, count)
    if unit == "week":
        return _week(now, count)
    if unit == "month":
        return _month(now, now.year, now.month - count, False)
    return _year(now, now.year - count, False)


_RULES = (
    # 2026-11-06, 2026年11月6日, 2026年9月, 2025年
    _rule(r"(\d{4})-(\d{1,2})-(\d{1,2})",
          lambda m, now: _day(now, int(m[1]), int(m[2]), int(m[3]))),
    _rule(rf"(\d{{4}})年{_N}月{_N}[日号]",
          lambda m, now: _day(now, int(m[1]), small_number(m[2]), small_number(m[3]))),
    _rule(rf"(\d{{4}})年{_N}月",
          lambda m, now: _month(now, int(m[1]), small_number(m[2]), True)),
    _rule(r"(\d{4})年", lambda m, now: _year(now, int(m[1]), True)),
    # 去年三月, 今年3月6号
    _rule(rf"(今年|去年|前年){_N}月(?:{_N}[日号])?",
          lambda m, now: (_day(now, now.year - _CN_YEAR[m[1]], small_number(m[2]),
                               small_number(m[3])) if m[3] else
                          _month(now, now.year - _CN_YEAR[m[1]], small_number(m[2]), True))),
    # 十一月六号, 上个月3号, 9月
    _rule(rf"{_N}月{_N}[日号]",
          lambda m, now: _day(now, now.year,
                              small_number(m[1]), small_number(m[2]))),
    _rule(rf"上个?月{_N}[日号]",
          lambda m, now: (lambda w: _day(now, w[0].year, w[0].month, small_number(m[1]),
                                         False))(_month(now, now.year, now.month - 1, False))),
    _rule(rf"(?<![\d一二三四五六七八九十个]){_N}月份?(?![\d一二三四五六七八九十]*[日号])",
          lambda m, now: _month(now, now.year,
                                small_number(m[1]), True)),
    # 大前天 / 前天 / 昨天 / 今天
    _rule("大前天|前天|昨天|昨日|昨晚|今天|今日|今晚|今早|刚才|刚刚",
          lambda m, now: _days_back(now, _CN_DAY[m[0]])),
    # 上上周, 上周, 这周; 上个月, 这个月; 去年, 今年, 前年
    _rule(rf"上上个?{_WEEK}", lambda m, now: _week(now, 2)),
    _rule(rf"上个?{_WEEK}", lambda m, now: _week(now, 1)),
    _rule(rf"(?:这个?|本){_WEEK}", lambda m, now: _week(now, 0)),
    _rule("上上个?月", lambda m, now: _month(now, now.year, now.month - 2, False)),
    _rule("上个?月", lambda m, now: _month(now, now.year, now.month - 1, False)),
    _rule("这个?月|本月", lambda m, now: _month(now, now.year, now.month, False)),
    _rule("今年|去年|前年", lambda m, now: _year(now, now.year - _CN_YEAR[m[0]], False)),
    # 三天前, 两周前, 两个月前, 最近
    _rule(rf"{_N}天前", lambda m, now: _days_back(now, small_number(m[1]))),
    _rule(rf"{_N}个?{_WEEK}前", lambda m, now: _week(now, small_number(m[1]))),
    _rule(rf"{_N}个月前",
          lambda m, now: _month(now, now.year, now.month - small_number(m[1]), False)),
    _rule("最近|近来|这几天|这两天|前几天", lambda m, now: _days_back(now, 7, 8, "days")),
    # November 6 2026, Nov 6, September 2026, in 2025
    _rule(rf"\b(?:on )?{_MONTH} (\d{{1,2}})(?:st|nd|rd|th)?(?:,? (\d{{4}}))?\b",
          lambda m, now: _day(now, int(m[3]) if m[3] else
                              now.year,
                              _month_number(m[1]), int(m[2]))),
    _rule(rf"\b(?:(?:in|during|of|since) )?{_MONTH},? (\d{{4}})\b",
          lambda m, now: _month(now, int(m[2]), _month_number(m[1]), True)),
    _rule(r"\b(?:in|during|of|since) (\d{4})\b", lambda m, now: _year(now, int(m[1]), True)),
    _rule(rf"\b(?:in|during|last) {_MONTH}\b",
          lambda m, now: _month(now, now.year,
                                _month_number(m[1]), True)),
    # yesterday, last night, today
    _rule(r"\b(?:the )?day before yesterday\b|\byesterday\b|\blast night\b|\btoday\b|"
          r"\btonight\b|\bthis (?:morning|afternoon|evening)\b",
          lambda m, now: _days_back(now, _EN_DAY[m[0]])),
    # this/last week, month, year; N days ago; recently
    _rule(r"\b(this|last) week\b", lambda m, now: _week(now, m[1] == "last")),
    _rule(r"\b(this|last) month\b",
          lambda m, now: _month(now, now.year, now.month - (m[1] == "last"), False)),
    _rule(r"\b(this|last) year\b",
          lambda m, now: _year(now, now.year - (m[1] == "last"), False)),
    _rule(rf"\b{_EN_N} (day|week|month|year)s? ago\b", _en_ago),
    _rule(r"\brecently\b|\blately\b|\bthese days\b|\bthe (?:past|last) few days\b",
          lambda m, now: _days_back(now, 7, 8, "days")),
)
