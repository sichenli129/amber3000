"""
routes/chat.py — the streaming chat endpoint (blueprint "chat").

Extracted from app.py (2026-07, refactor step 4d); slimmed again 2026-07
cleanup: the post-reply tag side-effects now live in turn_effects.py and the
gauge math in shard_web.py, so this file is just the SSE generator:
lock → prepare_turn → stream → gauges → finish_turn → effects → done event.

The heart of the system — behavior is unchanged from the monolith. It borrows
its pieces from the neutral modules: turn-context injectors (chat_context),
tag side-effects (turn_effects), emotion parsing + gauges (shard_web), and
shared state (state).
"""

import os
import json
import time
import datetime

from flask import Blueprint, request, jsonify, Response, stream_with_context

import state
from state import _COMPANION_LOCK, COMPANION_STATE, _session_lock
from config import PROJECT_ROOT
from core.registry import get_session as _get_session_from_registry
from core import device as _device
from core import pet_body as _pet_body
from ivy_core import get_display_tz
from shard_web import (
    _parse_reply, _emotion_to_file,
    _memory_count_for, _amber_pct_for,
    _bump_confusion, _link_from_latency,
)
from call_system import _clear_waiting_state
from turn_effects import (
    apply_call_tags, apply_post_tag, apply_schedule_tags, apply_device_switch,
)
from chat_context import (
    _CALL_MODE_BREVITY,
    _shard_relationships_msg, _device_switch_capability, _plaza_chat_context,
    _plaza_read_render, _plaza_read_memory_note, PLAZA_READ_KEYWORD,
    _schedule_view_msg, _schedule_write_capability,
)
from memory_context import _memory_recall_msg

bp = Blueprint("chat", __name__)


@bp.route("/api/chat", methods=["POST"])
def chat():
    """Stream a shard reply token-by-token via SSE.

    Web UI + /call route to state._ACTIVE_SHARD. /pet (source:'pet') routes to the
    pendant's bound shard (_DEVICE_SHARD) — independent of sidebar selection."""
    data         = request.get_json(silent=True) or {}
    user_message = (data.get("message") or "").strip()
    source       = (data.get("source") or "").strip()
    pet_mode     = (source == "pet")
    call_mode    = (source in ("call", "pet"))   # /call + /pet → brief voice replies
    if not user_message:
        return jsonify({"error": "empty message"}), 400

    if not pet_mode:
        with _COMPANION_LOCK:
            COMPANION_STATE["status"] = "THINKING"
    # Snapshot turn shard before streaming — pet uses device bind, not sidebar.
    turn_shard = _device.get_shard() if pet_mode else state._ACTIVE_SHARD
    session    = _get_session_from_registry(turn_shard)

    def _generate():
        t0        = time.time()
        full_text = ""
        elapsed_ms = 0
        device_switch = None

        # If owner sends a real message, cancel the waiting-for-pickup retry loop.
        _clear_waiting_state()

        try:
            # Snapshotted at request entry — consistent for emotion paths + memory.
            active_shard = turn_shard

            # ── Flavor B: PLAZA read is rendered ENTIRELY by the server ─────
            # The magic word PLAZA (exact, case-sensitive) short-circuits the LLM:
            # the server prints the feed verbatim, so the model never enters the
            # recall loop → nothing to confabulate → 100% faithful. Flavor A (a strong
            # "read verbatim" system directive) failed — DeepSeek still blended it with
            # episodic memory and hallucinated; only bypassing the model works.
            # 十分 SEES the full verbatim read; a COMPACT summary is logged to memory
            # (via prepare_turn + finish_turn) so she remembers the read for follow-ups
            # without the whole feed bloating memory_logs.
            if PLAZA_READ_KEYWORD in user_message:
                print(f"[PLAZA] server-rendered read (shard={active_shard}) — LLM bypassed", flush=True)
                with _session_lock:
                    turn = session.prepare_turn(
                        user_message, source="web", owner_activity=True,
                    )
                # Signal the client NOT to speak this reply — BEFORE any tokens, so
                # the UI's speak-as-you-stream never fires. A 10-post feed dump would
                # burst TTS past Fish's concurrency cap (429), and reading a feed
                # aloud is awkward anyway.
                yield f"data: {json.dumps({'no_tts': True})}\n\n"
                read_text = _plaza_read_render()
                for _line in read_text.splitlines(keepends=True):
                    yield f"data: {json.dumps({'token': _line}, ensure_ascii=False)}\n\n"
                elapsed_ms = int((time.time() - t0) * 1000)
                if not pet_mode:
                    with _COMPANION_LOCK:
                        COMPANION_STATE["status"]  = "ONLINE"
                        COMPANION_STATE["emotion"] = _emotion_to_file("focus", active_shard)
                with _session_lock:
                    session.finish_turn(
                        user_message, _plaza_read_memory_note(),
                        user_sent_at  = turn["user_sent_at"],
                        reply_done_at = datetime.datetime.now(get_display_tz()),
                        is_owner      = turn.get("is_owner", True),
                        owner_activity = turn.get("owner_activity", True),
                        matched_kw    = turn.get("matched_kw", ""),
                    )
                yield f"data: {json.dumps({'done': True, 'latency': f'{elapsed_ms}ms', 'reply_text': read_text, 'no_tts': True}, ensure_ascii=False)}\n\n"
                return

            # Lock only covers prepare_turn (mutates session._history + reads
            # amber files). The DeepSeek stream itself is pure network I/O and
            # holds no shared state, so we release the lock before iterating
            # chunks. This lets the vision poller acquire the lock and reply to
            # WeChat messages while the web stream is in flight.
            with _session_lock:
                turn = session.prepare_turn(
                    user_message, source="web", owner_activity=True,
                )

            # Inject ambient context just before the user's message (writes no
            # memory): relationships, the current schedule (all shards may VIEW),
            # the POST capability + recent plaza activity, and — only for Ivy —
            # the schedule WRITE capability (she is the sole writer).
            _rel_msg    = _shard_relationships_msg(active_shard)
            _sched_view = _schedule_view_msg()
            # PLAZA reads are handled above (server-rendered); here we only add the
            # light ambient awareness note for ordinary turns.
            _plaza_ctx  = _plaza_chat_context()
            _extra = [m for m in (_rel_msg, _sched_view, _plaza_ctx) if m]
            if active_shard == "Ivy":
                _extra.append(_schedule_write_capability())
            if call_mode:
                _extra.append(_CALL_MODE_BREVITY)
            if pet_mode:
                _extra.append(_device_switch_capability(active_shard))
            # Memory v2 recall (Stage 6): a few stored memories relevant to this
            # message. Web text chat only; None when switched off, in shadow
            # mode, still loading, or nothing relevant. Never blocks, never raises.
            _memory_msg = _memory_recall_msg(active_shard, user_message, source)
            if _memory_msg:
                _extra.append(_memory_msg)
            if _extra:
                _idx = max(1, len(turn["messages"]) - 1)
                turn["messages"][_idx:_idx] = _extra

            response = turn["client"].chat.completions.create(
                model       = turn["model"],
                messages    = turn["messages"],
                temperature = turn["temperature"],
                stream      = True,
                timeout     = 60,
            )

            for chunk in response:
                token = chunk.choices[0].delta.content or ""
                if token:
                    full_text += token
                    yield f"data: {json.dumps({'token': token}, ensure_ascii=False)}\n\n"

            elapsed_ms = int((time.time() - t0) * 1000)

            # Pass the snapshotted shard name so emotion filename uses the right
            # naming convention (Ivy_<x>.png for Ivy, <x>.png for everyone else).
            reply_text, emotion_file = _parse_reply(full_text, active_shard)

            # Mirror the emotion onto the physical pet body (ESP-Claw screen).
            # Fire-and-forget: no-op when amber_pet is disabled/offline.
            _pet_body.mirror_reply(full_text)

            # ── Tag side-effects (turn_effects.py) — order preserved ───────
            reply_text = apply_call_tags(reply_text, active_shard)
            reply_text = apply_post_tag(reply_text, full_text, active_shard)
            reply_text = apply_schedule_tags(reply_text, active_shard)

            mem_count  = _memory_count_for(
                os.path.join(PROJECT_ROOT, "shards", active_shard, "memories", "memory_logs.json")
            )
            amber_pct  = _amber_pct_for(
                os.path.join(PROJECT_ROOT, "shards", active_shard, "memories", "amber.txt")
            )
            # Pet has its own bind — don't mirror device-shard stats onto the web
            # companion card (sidebar still tracks state._ACTIVE_SHARD).
            if not pet_mode:
                with _COMPANION_LOCK:
                    if emotion_file:
                        COMPANION_STATE["emotion"] = emotion_file
                    COMPANION_STATE["status"]    = "ONLINE"
                    COMPANION_STATE["memory"]    = mem_count
                    COMPANION_STATE["confusion"] = _bump_confusion(COMPANION_STATE["confusion"])
                    COMPANION_STATE["link"]      = _link_from_latency(elapsed_ms)
                    COMPANION_STATE["amber"]     = amber_pct

            # finish_turn mutates session state (logs the turn, fires
            # crystallization) — needs the lock again.
            with _session_lock:
                session.finish_turn(
                    user_message, full_text,
                    user_sent_at  = turn["user_sent_at"],
                    reply_done_at = datetime.datetime.now(get_display_tz()),
                    is_owner      = turn.get("is_owner", True),
                    owner_activity = turn.get("owner_activity", True),
                    # matched_kw is generic-shard-specific; Ivy's finish_turn
                    # ignores unknown kwargs (**_ignored in speaker.py).
                    matched_kw    = turn.get("matched_kw", ""),
                )

            # ── Device switch (pet only — after memory logged to speaker) ───
            device_switch, reply_text = apply_device_switch(reply_text, pet_mode)

            # Farewell surfacing (Layer 2): if an era of memory sealed during
            # finish_turn, Ivy stashed a spoken goodbye — pop it and ride it out
            # on the done event so the UI shows + speaks it. Ivy-only.
            _farewell = ""
            if active_shard == "Ivy":
                try:
                    from ivy_core import pop_pending_farewell
                    _farewell = pop_pending_farewell()
                except Exception as e:
                    print(f"[farewell] pop failed: {e}", flush=True)
            _done = {'done': True, 'latency': f'{elapsed_ms}ms', 'reply_text': reply_text}
            if _farewell:
                _done['farewell'] = _farewell
            if device_switch:
                _done['device_switch'] = device_switch
            yield f"data: {json.dumps(_done, ensure_ascii=False)}\n\n"

        except Exception as e:
            if not pet_mode:
                with _COMPANION_LOCK:
                    COMPANION_STATE["status"] = "ONLINE"
            yield f"data: {json.dumps({'error': str(e)})}\n\n"

    return Response(
        stream_with_context(_generate()),
        mimetype = "text/event-stream",
        headers  = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
