"""The owner's clock for Memory v2: "now" in the owner's timezone.

recall needs a timezone-aware "now" so that "yesterday" is the owner's
yesterday and event dates are shown on the owner's calendar day. The setting
(settings.py) is one of:

- "auto"            this PC's clock and timezone (the default);
- an IANA name      "Asia/Singapore", "Asia/Shanghai", "America/New_York";
- a fixed offset    "+08:00", "-05:00", "+0530".

A stored value that can no longer be understood (for example the timezone
data is missing on this PC) falls back to "auto": a wrong day label is a
smaller harm than no recall.
"""

import re
from datetime import datetime, timedelta, timezone, tzinfo
from typing import Optional

from . import settings
from .paths import MemoryV2Paths

_OFFSET = re.compile(r"([+-])(\d{2}):?(\d{2})")


def parse_timezone(value: str) -> Optional[tzinfo]:
    """None for "auto", else the tzinfo. ValueError when not understood."""
    text = (value or "").strip()
    if text.lower() == "auto":
        return None
    match = _OFFSET.fullmatch(text)
    if match:
        sign, hours, minutes = match.groups()
        delta = timedelta(hours=int(hours), minutes=int(minutes))
        if delta > timedelta(hours=14) or int(minutes) > 59:
            raise ValueError(f"offset out of range: {text}")
        return timezone(delta if sign == "+" else -delta)
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(text)
    except Exception as exc:        # unknown name, bad key, no timezone data
        raise ValueError(
            f"unknown timezone {text!r}: use auto, a name such as Asia/Singapore, "
            "or an offset such as +08:00") from exc


def normalize_timezone(value: str) -> str:
    """The text to store for ``value``; ValueError when not understood."""
    parse_timezone(value)
    text = value.strip()
    return "auto" if text.lower() == "auto" else text


def owner_now(paths: MemoryV2Paths, *, clock=datetime.now) -> datetime:
    """The current moment as the owner's wall clock (always timezone-aware)."""
    try:
        zone = parse_timezone(settings.stored_timezone(paths))
    except ValueError:
        zone = None
    return clock().astimezone(zone)
