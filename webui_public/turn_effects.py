"""
turn_effects.py — post-reply tag side-effects for a finished chat turn.

Extracted from routes/chat.py (2026-07 cleanup) so the route stays a thin SSE
generator. After a reply streams, four tag families may fire side effects:

    CALL / CALL_IN     → apply_call_tags()      phone-call orchestration
    POST               → apply_post_tag()       drop content onto the plaza
    SCHEDULE(_DEL)     → apply_schedule_tags()  Ivy-only schedule writes
    DEVICE_SWITCH      → apply_device_switch()  pet-only pendant re-bind

Each function scans reply_text with the pure parsers in core/tag_parsing,
performs the side effect, and returns reply_text with the tag stripped —
call them in the SAME ORDER the route always used (call → post → schedule
before finish_turn; device switch after finish_turn). Behavior is unchanged
from the monolith route.
"""

import threading

from state import _CALL_REASON_LOCK, _PENDING_CALL_REASON
from core import plaza as _plaza
from core import schedule as _schedule
from core import device as _device
from core.tag_parsing import (
    _scan_call_tags, _scan_post_tag, _norm_time, _scan_schedule_tags,
    _scan_device_switch_tag,
)
from shard_web import _EMOTION_RE, _VALID_EMOTIONS, _list_shard_folders
from services.bark import _bark_call
from call_system import _start_waiting_state, _call_timer_thread


def apply_call_tags(reply_text: str, active_shard: str) -> str:
    """[CALL] fires a Bark call now; [CALL_IN:N|note] schedules one in N seconds.
    Returns reply_text with the tag stripped."""
    call_action, call_delay, call_note, reply_text = _scan_call_tags(reply_text)
    if call_action == "call_now":
        print(f"[CALL] immediate call triggered by {active_shard}", flush=True)
        with _CALL_REASON_LOCK:
            _PENDING_CALL_REASON["text"]     = reply_text
            _PENDING_CALL_REASON["fallback"] = reply_text
        threading.Thread(target=_bark_call, daemon=True).start()
        _start_waiting_state()
    elif call_action == "call_later":
        print(f"[CALL_IN] {call_delay}s scheduled | note: {call_note!r}", flush=True)
        with _CALL_REASON_LOCK:
            _PENDING_CALL_REASON["fallback"] = reply_text
        t = threading.Thread(
            target=_call_timer_thread,
            args=(call_delay, call_note, reply_text),
            daemon=True,
        )
        t.start()
    return reply_text


def apply_post_tag(reply_text: str, full_text: str, active_shard: str) -> str:
    """[POST:内容] (or bare [POST]) drops content onto the plaza, authored by
    the active shard. Independent of the autonomous heartbeat timer.
    full_text is the raw reply (still carrying [EMOTION:xxx]) — the post
    inherits that emotion. Returns reply_text with the tag stripped."""
    post_found, post_content, reply_text = _scan_post_tag(reply_text)
    if post_found:
        _m = _EMOTION_RE.search(full_text)
        _post_emotion = _m.group(1).lower() if _m else "neutral"
        if _post_emotion not in _VALID_EMOTIONS:
            _post_emotion = "neutral"
        _post_text = post_content or reply_text
        try:
            _plaza.add_post(active_shard, _post_text, emotion=_post_emotion)
            print(f"[POST] {active_shard} -> plaza ({len(_post_text)} chars)", flush=True)
        except Exception as _e:
            print(f"[POST] failed: {_e}", flush=True)
    return reply_text


def apply_schedule_tags(reply_text: str, active_shard: str) -> str:
    """[SCHEDULE]<json>[/SCHEDULE] adds items, [SCHEDULE_DEL:id] removes.
    Ivy only — she is the schedule's sole writer; a no-op for anyone else.
    Returns reply_text with the tags stripped."""
    if active_shard != "Ivy":
        return reply_text
    _adds, _dels, reply_text = _scan_schedule_tags(reply_text)
    for _spec in _adds:
        try:
            _t  = (_spec.get("title") or "").strip()
            _tm = _norm_time(_spec.get("time"))
            if _t and _tm:
                _schedule.add_item(_t, _tm,
                                   _spec.get("recurrence") or {"type": "daily"},
                                   _spec.get("note", ""))
                print(f"[schedule] Ivy added: {_t} @ {_tm}", flush=True)
            else:
                print(f"[schedule] skipped invalid add: {_spec}", flush=True)
        except Exception as _e:
            print(f"[schedule] add failed: {_e}", flush=True)
    for _did in _dels:
        if _schedule.remove_item(_did):
            print(f"[schedule] Ivy removed: {_did}", flush=True)
    return reply_text


def apply_device_switch(reply_text: str, pet_mode: bool):
    """[DEVICE_SWITCH:Shard] re-binds the pendant — pet turns only, and only
    AFTER finish_turn so the turn is logged to the speaker that said it.
    Returns (device_switch_dict_or_None, reply_text_with_tag_stripped)."""
    if not pet_mode:
        return None, reply_text
    sw_found, sw_target, reply_text = _scan_device_switch_tag(reply_text)
    if not sw_found:
        return None, reply_text
    available = _list_shard_folders()
    match = next(
        (s for s in available if s.lower() == sw_target.lower()),
        None,
    )
    if match:
        prev = _device.set_shard(match, "device_switch")
        return {"from": prev, "to": match}, reply_text
    print(f"[DEVICE] invalid target: {sw_target!r}", flush=True)
    return None, reply_text
