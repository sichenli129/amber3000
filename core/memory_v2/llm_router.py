"""An LLM Router for Memory v2: the alternative to memory_system's rules.

Asks a small chat model (DeepSeek, through the OpenAI SDK the rest of
amber3000 uses) the same three questions the rule Router answers: search at
all, older versions wanted, and which time window. It exists so the two can
be compared by measurement (``python -m core.memory_v2.bench.recall_run
--router llm``); the default Router stays the rules (see the Stage 5 design
record for the numbers).

Like the rule Router it only returns search preferences. The model sees the
message and today's date, never any memory, and its reply is parsed
strictly: anything unexpected falls back to the rule Router's answer, so a
confused or manipulated model can at worst make recall miss.

The message text is sent to the DeepSeek API. Nothing here is imported by
chat code before Stage 6.
"""

import json
import os
from datetime import datetime, timedelta

from memory_system.retrieval.router import SKIP, Route, route as rule_route

DEFAULT_MODEL = "deepseek-v4-flash"
_PROMPT = """You route a chat message for a personal memory system. Today is {today} ({weekday}).
Reply with one JSON object only:
{{"search": true/false, "history": true/false, "start": "YYYY-MM-DD" or null, "end": "YYYY-MM-DD" or null}}

- search: false only for small talk with nothing to look up (greetings, thanks, laughter, "ok").
- history: true when the message asks how things were BEFORE (an earlier address, a previous
  advisor, "used to", "以前", "原来"), or about a named past month or year. Otherwise false.
- start / end: the time period the message is about, as a half-open range [start, end) of whole
  days, only when it mentions a past or present time ("yesterday", "上周", "2025年", "十一月六号").
  Weeks start on Monday. Future times and messages without a time: null.

Message: {message}"""


class LlmRouter:
    """Callable like ``memory_system.retrieval.router.route``: (message, now) -> Route."""

    def __init__(self, client=None, model=None, timeout=20.0):
        if client is None:
            from openai import OpenAI

            from core.llm_keys import load_deepseek_key
            client = OpenAI(api_key=load_deepseek_key(), base_url="https://api.deepseek.com",
                            timeout=timeout)
        self._client = client
        self._model = model or os.environ.get("AMBER_ROUTER_MODEL") or DEFAULT_MODEL
        self.fallbacks = 0      # replies that could not be used

    def __call__(self, message: str, now: datetime) -> Route:
        try:
            reply = self._client.chat.completions.create(
                # Room for the model's own reasoning before the short JSON
                # (measured: 80 tokens cut more than half the replies off).
                model=self._model, temperature=0, max_tokens=1200,
                response_format={"type": "json_object"},
                messages=[{"role": "user", "content": _PROMPT.format(
                    today=now.date().isoformat(), weekday=now.strftime("%A"),
                    message=message)}])
            return _parse(reply.choices[0].message.content, now)
        except Exception:     # network, quota, a reply that is not the JSON asked for
            self.fallbacks += 1
            return rule_route(message, now)


def _parse(content: str, now: datetime) -> Route:
    data = json.loads(content)
    if not isinstance(data, dict) or not isinstance(data.get("search"), bool):
        raise ValueError("unexpected routing reply")
    if not data["search"]:
        return SKIP
    history = data.get("history") is True
    window = at = None
    start, end = data.get("start"), data.get("end")
    if isinstance(start, str) and isinstance(end, str):
        first = _day(start, now)
        last = _day(end, now)
        if first < last and first <= now:
            window = (first, last)
            if history and last <= now and last - first >= timedelta(days=28):
                at = first + (last - first) / 2
    return Route(search=True, history=history, window=window, at=at, reason="llm")


def _day(text: str, now: datetime) -> datetime:
    parsed = datetime.strptime(text, "%Y-%m-%d")
    return now.replace(year=parsed.year, month=parsed.month, day=parsed.day,
                       hour=0, minute=0, second=0, microsecond=0)
