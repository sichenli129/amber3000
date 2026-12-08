"""The Router: what kind of memory lookup a message needs (Stage 5).

Pure rules, standard library only, Chinese and English, no model and no
network: a decision takes microseconds. ``route(message, now)`` answers
three questions:

1. Search at all? Small talk ("哈哈哈", "ok", "晚安") skips retrieval.
2. Is it about the past? Words such as "以前", "原来", "used to",
   "previously", or a named past month or year, ask for older versions of
   facts as well (``history``), and a named period also gives the moment
   whose facts are wanted (``at``).
3. Is it about a time? "昨天", "last week", "2025年" give a time window
   (``window``) in which dated events are preferred. When the message asks
   about nothing but that time ("主人昨天做了什么？"), ``window_only`` is set:
   the answer is simply what happened then.

The Router never decides who may see what: it runs after the reader's
privacy filter is fixed, and everything it returns is a search preference.
A wrong route can only make recall miss a memory or spend a little effort
for nothing; it can never show a hidden one.

Both search methods always run when a search is wanted (they are cheap and
merged search already copes with a missing embedder), so the Router does
not choose between them. Rules were chosen over a small LLM call by
measurement: see docs/design/amber_memory_v2_schema.md, "Stage 5 design".
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from typing import Optional, Tuple

from .timephrases import find_time_phrase
from .tokenizer import segments

# Chinese small talk, removed piece by piece; what is left decides.
_CN_SMALL_TALK = sorted((
    "笑死我了", "笑死", "好的", "好吧", "好滴", "好嘞", "可以", "收到", "知道了", "明白了",
    "明白", "懂了", "谢谢你", "谢谢", "谢了", "多谢", "晚安", "早安", "早上好", "晚上好",
    "中午好", "下午好", "你好", "您好", "在吗", "在不在", "在么", "拜拜", "再见", "是的",
    "对的", "没事", "没关系", "不客气", "辛苦了", "厉害", "不错", "真的吗", "真的假的",
    "行吧", "随便", "算了", "牛", "好", "行", "对", "早", "嗯", "哦", "噢", "啊", "呀",
    "哈", "嘿", "呵", "嘻", "额", "呃", "唔", "哎", "唉", "诶", "欸", "喔", "哇", "耶",
    "嘛", "啦", "吧", "呢", "吗", "了", "的", "哼", "切", "呜", "咦",
), key=len, reverse=True)
_EN_SMALL_TALK = frozenset((
    "ok okay k kk okie yes yeah yep yup no nope nah sure fine cool nice great good "
    "awesome alright right thanks thank thx ty you u hi hello hey yo bye goodbye night "
    "morning evening gn gm got it i see lol lmao rofl omg wow oh ah um uh hmm hm huh "
    "well so and then please pls np welcome sorry oops yay haha hehe xd").split())
_EN_LAUGH = re.compile(r"(?:(?:a?ha)+h?|(?:he)+h?|l+o+l+|h+m+|u+[hm]+|a+h+|o+h+|"
                       r"e+h+|y+a+y+|k+|z+|w+o+w+|x+d+)")

# "This asks about how things were": older versions are wanted.
_CN_HISTORY = re.compile(
    "以前|之前|原来|原本|原先|曾经|过去|当时|那时|那会儿|最开始|一开始|最初|起初|"
    "当初|从前|先前|上一个|上一任|旧的|换.{0,6}前")
_EN_HISTORY = re.compile(
    r"\b(?:used to|previously|formerly|originally|initially|at first|back then|"
    r"at that time|at the time|in the past|(?:previous|former|original) \w+|"
    r"(?:the|his|her|their|my|your|owner's) old \w+|"
    r"before (?:that|then|this|the change|switching|changing|moving|\w+ing)|"
    r"before\s*[?.!]*$)")


# Words that carry no topic of their own in a "what happened then" question.
_CN_GENERIC = sorted((
    "主人", "我们", "自己", "什么", "哪些", "哪里", "哪儿", "事情", "发生", "怎么样", "如何",
    "有没有", "一下", "告诉", "记得", "还", "我", "你", "他", "她", "做", "干", "了", "过",
    "有", "吗", "呢", "都", "的", "是", "在", "去", "些", "啥", "事", "忙", "哪", "那", "这",
    "呀", "啊", "吧", "着", "来", "和", "跟",
), key=len, reverse=True)
_EN_GENERIC = frozenset((
    "what which who when where how did do does done doing the a an owner i you he she "
    "they we me my your his her their our it was were is are be been am have has had "
    "anything something everything things thing stuff happen happened happening happens "
    "up to go went gone anywhere on in at of and or so tell about remember any all "
    "that this then there please").split())


@dataclass(frozen=True)
class Route:
    """How to look up memories for one message.

    ``window`` is a half-open time range [start, end); ``at`` a moment for
    "what was true then". Both are preferences, never access rules.
    """
    search: bool
    history: bool = False
    window: Optional[Tuple[datetime, datetime]] = None
    at: Optional[datetime] = None
    window_only: bool = False
    reason: str = ""


SKIP = Route(search=False, reason="small talk")


def route(message: str, now: datetime) -> Route:
    """The rule-based route for ``message``. ``now`` must carry a timezone
    (the owner's, so that "yesterday" means the owner's yesterday)."""
    if not isinstance(message, str):
        raise TypeError("message must be a string")
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    if is_small_talk(message):
        return SKIP
    text = unicodedata.normalize("NFKC", message).casefold()
    history = bool(_CN_HISTORY.search(text) or _EN_HISTORY.search(text))
    reasons = ["history words"] if history else []
    window = at = None
    phrase = find_time_phrase(message, now)
    if phrase is not None:
        window = (phrase.start, phrase.end)
        reasons.append(f"time phrase {phrase.text!r}")
        if phrase.calendar and phrase.unit in ("month", "year") and phrase.end <= now:
            # A named past period: also "what was true then".
            at = phrase.start + (phrase.end - phrase.start) / 2
            history = True
    window_only = phrase is not None and only_about_time(message, phrase.text)
    if window_only:
        reasons.append("nothing but the time")
    return Route(search=True, history=history, window=window, at=at,
                 window_only=window_only, reason=", ".join(reasons) or "default")


def only_about_time(message: str, phrase_text: str) -> bool:
    """True when, apart from the time phrase, the message has only words
    without a topic ("what did the owner do", "主人做了什么")."""
    text = unicodedata.normalize("NFKC", message).casefold().replace(phrase_text, " ")
    for is_cjk, run in segments(text):
        if is_cjk:
            for word in _CN_GENERIC:
                run = run.replace(word, "")
            if run:
                return False
        elif run not in _EN_GENERIC:
            return False
    return True


def is_small_talk(message: str) -> bool:
    """True when nothing but greetings, thanks, laughter or fillers is left
    after removing punctuation and emoji. A message with any other word, or
    a number, is not small talk."""
    for is_cjk, run in segments(message):
        if is_cjk:
            for phrase in _CN_SMALL_TALK:
                run = run.replace(phrase, "")
            if run:
                return False
        elif run not in _EN_SMALL_TALK and not _EN_LAUGH.fullmatch(run):
            return False
    return True
