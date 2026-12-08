"""
daemons/schedule.py — Ivy's 日程 firing loop (Scheduler S1).

Extracted from app.py (2026-07, refactor step 5). One long-running loop + its
reminder generator:
  schedule_loop()            wake every 30s, fire any due items, stamp them.
  _fire_schedule_reminder()  generate the reminder in Ivy's voice, CALL 十分 via
                             Bark, and start the existing 5× waiting-for-pickup nag.

Ivy is the caller even when another shard is active — she owns the schedule. The
daemon always runs; it only fires items 十分 created, so it's safe on. Storage +
due-logic live in core/schedule.py; the [CALL] waiting machinery in call_system.py.
Foundations only — never imports app.py.
"""

import time
import threading

from state import _session_lock, _CALL_REASON_LOCK, _PENDING_CALL_REASON
from core.registry import get_session as _get_session_from_registry
from core import schedule as _schedule
from core.tag_parsing import _scan_call_tags, _scan_post_tag
from services.bark import _bark_call
from call_system import _start_waiting_state


def _fire_schedule_reminder(item: dict) -> None:
    """Generate Ivy's reminder in her own voice, then CALL 十分 and start the
    existing 5× retry nag (waiting-for-pickup). Falls back to a plain line if
    her LLM call fails."""
    title = item.get("title", "")
    note  = item.get("note") or title
    trigger = (f"[日程提醒] 现在到了你给十分安排的日程：「{title}」。备注：{note}。"
               f"请用你自己的语气给他打个电话提醒他，简短自然，别啰嗦。")
    opener = f"「{title}」的时间到了，记得哦。"
    try:
        ivy = _get_session_from_registry("Ivy")
        with _session_lock:
            clean, _emotion, _ = ivy.get_reply(trigger, source="system")
        # Defensive: strip any tags so the opener can't nest a CALL/POST.
        _a, _d, _n, clean = _scan_call_tags(clean or "")
        _f, _c, clean     = _scan_post_tag(clean or "")
        if clean.strip():
            opener = clean.strip()
    except Exception as e:
        print(f"[schedule] reminder generation failed: {e}", flush=True)

    with _CALL_REASON_LOCK:
        _PENDING_CALL_REASON["text"]     = opener
        _PENDING_CALL_REASON["fallback"] = opener
    print(f"[schedule] firing reminder '{title}' -> CALL", flush=True)
    threading.Thread(target=_bark_call, daemon=True).start()
    _start_waiting_state()


def schedule_loop():
    """Wake every 30s, fire any due items, stamp them. (≥1 tick per minute, so
    no minute is skipped while the program runs.)"""
    while True:
        try:
            now = _schedule._now()
            for item in _schedule.due_items(now):
                _fire_schedule_reminder(item)
                _schedule.mark_fired(item["id"], now.strftime("%Y-%m-%d"))
        except Exception as e:
            print(f"[schedule] loop error: {e}", flush=True)
        time.sleep(30)
