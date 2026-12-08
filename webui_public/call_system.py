"""
call_system.py — [CALL] orchestration: waiting-for-pickup + timed call opener.

Extracted from app.py (2026-07, refactor step 4d). The mechanics behind Ivy's
phone calls, shared by the chat + task routes AND the schedule daemon:
  _start_waiting_state()  after a real bark, spawn the 5× retry watcher
  _clear_waiting_state()  owner replied → cancel the watcher
  _waiting_retry_thread() the 5-attempt / 5-min-apart nag loop (worker thread)
  _pick_waiting_script()  pull a random line from Ivy's waiting_for_call#N group
  _call_timer_thread()    [CALL_IN:N] — sleep N s, get a fresh opener, then bark

Imports foundations only (state / config / shard_web / core.tag_parsing /
services.bark), never app.py. Rebound waiting flags live in state and are reached
as state._WAITING_FOR_PICKUP / state._WAITING_ATTEMPT.
"""

import os
import json
import time
import random
import threading

import state
from state import _WAITING_LOCK, _CALL_REASON_LOCK, _PENDING_CALL_REASON, _session_lock
from config import PROJECT_ROOT
from shard_web import _get_active_session, _parse_reply
from core.tag_parsing import _scan_call_tags
from services.bark import _bark_call


# ── Waiting-for-pickup helpers ────────────────────────────────────────────────

def _pick_waiting_script(attempt: int) -> dict:
    """Load a random script item dict from waiting_for_call#{attempt} in rules.json.
    Returns the full item dict so callers can check Icecream_tag. Text is under 'text' key."""
    group_id = f"waiting_for_call#{attempt}"
    try:
        rules_path = os.path.join(PROJECT_ROOT, "shards", "Ivy", "rules.json")
        with open(rules_path, "r", encoding="utf-8") as f:
            rules = json.load(f)
        for rule in rules:
            if rule.get("group_id") == group_id:
                items = rule.get("text", [])
                if items:
                    return random.choice(items)
    except Exception as e:
        print(f"[WAITING] script load error: {e}", flush=True)
    return {}


def _start_waiting_state():
    """Called after a real _bark_call() — starts the 5-retry watch thread."""
    with _WAITING_LOCK:
        state._WAITING_FOR_PICKUP = True
        state._WAITING_ATTEMPT    = 0
    print("[WAITING] state ON — retry thread starting", flush=True)
    threading.Thread(target=_waiting_retry_thread, daemon=True).start()


def _clear_waiting_state() -> bool:
    """Called when owner sends a message. Returns True if we were waiting."""
    with _WAITING_LOCK:
        was_waiting         = state._WAITING_FOR_PICKUP
        state._WAITING_FOR_PICKUP = False
    if was_waiting:
        print("[WAITING] state OFF — owner responded", flush=True)
    return was_waiting


def _waiting_retry_thread():
    """Retry loop: up to 5 attempts, 5 min apart.
    Each attempt picks a script from waiting_for_call#{n}, sends it to Ivy,
    and fires another bark. On attempt 5, Ivy gives up and loop ends."""
    for attempt in range(5):
        time.sleep(300)  # 5 minutes

        with _WAITING_LOCK:
            if not state._WAITING_FOR_PICKUP:
                print(f"[WAITING] owner responded — stopping at attempt {attempt + 1}", flush=True)
                return
            state._WAITING_ATTEMPT = attempt

        elapsed_min = (attempt + 1) * 5
        is_last     = (attempt == 4)
        script_item = _pick_waiting_script(attempt)
        script_text = script_item.get("text", "")
        if isinstance(script_text, list):
            script_text = "".join(script_text)
        print(f"[WAITING] retry {attempt + 1}/5 | {elapsed_min}min elapsed", flush=True)

        # Fire icecream increment if the chosen script item carries the tag
        try:
            from utils import _apply_icecream_tag_if_present
            _apply_icecream_tag_if_present(script_item)
        except Exception as e:
            print(f"[WAITING] icecream tag check failed: {e}", flush=True)

        if is_last:
            trigger = (
                f"[系统] 十分已经过了{elapsed_min}分钟没有接你的电话。"
                f"这是你第{attempt + 1}次重新呼叫，也是最后一次——你决定放弃继续等待。"
            )
        else:
            trigger = (
                f"[系统] 十分已经过了{elapsed_min}分钟没有接你的电话。"
                f"这是你第{attempt + 1}次重新呼叫。请在回复末尾加上[CALL]标签再次呼叫。"
            )
        if script_text:
            trigger += f"\n\n参考风格（自由演绎，不要照抄）：\n{script_text}"

        # Get Ivy's fresh response
        try:
            session = _get_active_session()
            with _session_lock:
                result    = session.get_reply(trigger, source="system")
                raw_reply = result[0]
            reply_text, _ = _parse_reply(raw_reply, state._ACTIVE_SHARD)
            _, _, _, clean = _scan_call_tags(reply_text)
            opener = clean.strip() or reply_text
            with _CALL_REASON_LOCK:
                _PENDING_CALL_REASON["text"] = opener
            print(f"[WAITING] opener: {opener[:60]}", flush=True)
        except Exception as e:
            print(f"[WAITING] LLM call failed: {e}", flush=True)

        # Fire bark (including on last attempt — Ivy's farewell message)
        _bark_call()

        if is_last:
            with _WAITING_LOCK:
                state._WAITING_FOR_PICKUP = False
            print("[WAITING] gave up after 5 attempts", flush=True)
            return

    with _WAITING_LOCK:
        state._WAITING_FOR_PICKUP = False


# ── Call timer thread ─────────────────────────────────────────────────────────

def _call_timer_thread(delay: int, note: str, fallback_text: str):
    """Background thread: sleep delay seconds, then ask Ivy to generate a
    fresh call opener based on the saved note, then fire _bark_call()."""
    print(f"[CALL TIMER] started: {delay}s | note: {note!r}", flush=True)
    time.sleep(delay)
    print(f"[CALL TIMER] fired after {delay}s — requesting fresh opener from Ivy", flush=True)

    opener = fallback_text  # fallback if LLM call fails
    try:
        trigger_msg = (
            f"[系统定时触发] 备忘：{note}。"
            "请根据备忘内容，以你的风格，简短地开始这次通话。"
            "就好像你主动打电话给十分一样，直接说话，不要解释系统触发。"
        ) if note.strip() else (
            "[系统定时触发] 定时任务到时，请主动开始通话，简短问候十分。"
        )
        session = _get_active_session()
        with _session_lock:
            result    = session.get_reply(trigger_msg, source="system")
            raw_reply = result[0]  # always first element regardless of tuple size
        # Strip emotion tag and any accidental call tags from the fresh reply
        reply_text, _ = _parse_reply(raw_reply, state._ACTIVE_SHARD)
        _, _, _, clean = _scan_call_tags(reply_text)
        if clean.strip():
            opener = clean.strip()
            print(f"[CALL TIMER] fresh opener: {opener[:80]}", flush=True)
    except Exception as e:
        print(f"[CALL TIMER] fresh opener failed, using fallback | {e}", flush=True)

    with _CALL_REASON_LOCK:
        _PENDING_CALL_REASON["text"]     = opener
        _PENDING_CALL_REASON["fallback"] = fallback_text
    _bark_call()
    _start_waiting_state()
