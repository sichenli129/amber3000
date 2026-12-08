"""Held-out routing cases: written after the Router rules, never used to tune them.

The Router rules were developed against the queries in recall_queries.py, so
a perfect score there says little. These cases were written afterwards, in
one go, and the rules were NOT changed after seeing the result; they give
an honest (and less flattering) comparison between the rule Router and an
LLM Router. Some are deliberately beyond what simple rules can do (holiday
names, "上周三", "半年前").

"Now" is recall_world.NOW (Tuesday 2026-11-10). Each case:
(message, search, history, window)
- history: True / False, or None when either is acceptable;
- window: (start day, end day), None for "no time window", or ANY when
  either is acceptable.
"""

ANY = "any"

HOLDOUT = (
    # --- small talk: do not search -------------------------------------------
    ("哈哈哈哈哈哈", False, None, ANY),
    ("嗯呢", False, None, ANY),
    ("okk", False, None, ANY),
    ("好哒", False, None, ANY),
    ("笑死我了哈哈", False, None, ANY),
    ("ok!", False, None, ANY),
    ("谢谢你呀", False, None, ANY),
    ("good night~", False, None, ANY),
    ("hahaha", False, None, ANY),
    ("嘿嘿", False, None, ANY),
    ("收到收到", False, None, ANY),
    ("行行行", False, None, ANY),
    ("emmm", False, None, ANY),
    ("嗯？", False, None, ANY),
    ("哦哦哦好", False, None, ANY),
    ("nice!", False, None, ANY),
    # --- small-talk words around a real question: search ------------------------
    ("哈哈你还记得我妹妹吗", True, False, None),
    ("ok so what's my advisor's name", True, False, None),
    ("好的 那我的牙医预约是几点", True, False, None),
    ("晚安 对了房租交了吗", True, False, None),
    ("thanks, and when is the ML exam?", True, False, None),
    ("嗯 那个 deadline 是什么时候", True, False, None),
    ("你好 我是谁", True, False, None),
    ("在吗 帮我查下 CS5340 老师是谁", True, False, None),
    ("早 我今天有什么安排", True, False, ("2026-11-10", "2026-11-11")),
    # --- about the past: older versions wanted ----------------------------------
    ("我以前的手机是什么型号", True, True, None),
    ("I used to live where?", True, True, None),
    ("我之前不是说过要把狗带去北京吗", True, True, None),
    ("what was my old editor", True, True, None),
    ("我最初的论文方向是什么", True, True, None),
    ("which advisor did I have before switching", True, True, None),
    ("搬家前我住哪", True, True, None),
    ("半年前我住在哪里", True, True, ANY),
    # --- about now or the future: no older versions, no window ----------------------
    ("我现在的导师是谁", True, False, None),
    ("what's my current phone", True, False, None),
    ("How old is my sister?", True, False, None),
    ("那个 server 叫什么来着", True, False, None),
    ("下周有什么 deadline", True, False, None),
    ("明天要交什么作业", True, False, None),
    ("What should I prepare for next month?", True, False, None),
    # --- about a time -------------------------------------------------------------------
    ("前天我吃了什么", True, None, ("2026-11-08", "2026-11-09")),
    ("上上周我去哪了", True, None, ("2026-10-26", "2026-11-02")),
    ("三天前发生了什么", True, None, ("2026-11-07", "2026-11-08")),
    ("What did I do two weeks ago?", True, None, ("2026-10-26", "2026-11-02")),
    ("我十月份都干了什么", True, None, ("2026-10-01", "2026-11-01")),
    ("what happened on November 3rd", True, None, ("2026-11-03", "2026-11-04")),
    ("去年我在哪过的年", True, None, ("2025-01-01", "2026-01-01")),
    ("今年三月我在忙什么", True, None, ("2026-03-01", "2026-04-01")),
    ("how much was last month's rent", True, None, ("2026-10-01", "2026-11-01")),
    ("这周我跑步了吗", True, None, ("2026-11-09", "2026-11-16")),
    ("2025年我毕业了吗", True, None, ("2025-01-01", "2026-01-01")),
    ("Did I go anywhere in October?", True, None, ("2026-10-01", "2026-11-01")),
    ("昨晚我几点睡的", True, None, ("2026-11-09", "2026-11-10")),
    ("大前天的组会讲了什么", True, None, ("2026-11-07", "2026-11-08")),
    ("what did I eat the day before yesterday", True, None, ("2026-11-08", "2026-11-09")),
    ("上周三我做了什么", True, None, ("2026-11-04", "2026-11-05")),
    ("国庆节我去哪玩了", True, None, ("2026-10-01", "2026-10-08")),
    ("last Friday's meeting was about what?", True, None, ("2026-11-06", "2026-11-07")),
    ("我八月刚到新加坡那几天住哪", True, None, ("2026-08-01", "2026-09-01")),
)
