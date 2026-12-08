"""
routes/agent.py — the agent-loop task endpoints (blueprint "agent").

Extracted from app.py (2026-07, refactor step 4d):
  POST /api/task           run an agent-loop task on the active shard (SSE events)
  POST /api/task/approve   owner's verdict on a pending confirm gate

The confirm gate parks the worker thread until the owner clicks 允许/拒绝 (or the
timeout auto-denies). Same behavior as the monolith; deps come from the neutral
modules (state / shard_web / call_system / core.agent_loop).
"""

import os
import json
import datetime
import threading

from flask import Blueprint, request, jsonify, Response, stream_with_context

import state
from state import (
    _COMPANION_LOCK, COMPANION_STATE, _session_lock,
    _CONFIRM_LOCK, _PENDING_CONFIRMS, _CONFIRM_TIMEOUT_S,
    _CALL_REASON_LOCK, _PENDING_CALL_REASON,
)
from config import PROJECT_ROOT
from core.tag_parsing import _scan_call_tags
from ivy_core import get_display_tz
from shard_web import _get_active_session, _memory_count_for, _emotion_to_file
from services.bark import _bark_call
from call_system import _start_waiting_state, _clear_waiting_state, _call_timer_thread

bp = Blueprint("agent", __name__)


@bp.route("/api/task/approve", methods=["POST"])
def task_approve():
    """Owner's verdict on a pending confirm gate. Body: {"id": ..., "approve": bool}"""
    data    = request.get_json(silent=True) or {}
    cid     = data.get("id") or ""
    approve = bool(data.get("approve"))
    with _CONFIRM_LOCK:
        entry = _PENDING_CONFIRMS.get(cid)
        if entry is None:
            return jsonify({"error": "unknown or expired confirm id"}), 404
        entry["decision"] = approve
        entry["event"].set()
    return jsonify({"ok": True, "approved": approve})


@bp.route("/api/task", methods=["POST"])
def agent_task():
    """Run an agent-loop task on the active shard, streaming progress via SSE.

    Differences from /api/chat, all deliberate:
      - Streams EVENTS (tool calls / results / done), not tokens. The agent
        loop is non-streaming by design — tool_call deltas in streams are
        fragile, and the chat path must stay untouched.
      - Holds _session_lock for the WHOLE task, so chat / vision / call wait
        until the task finishes. Single-user system: correctness over
        concurrency. Tasks are owner-initiated and owner-watched.
      - Memory: exactly ONE clean turn is logged via finish_turn
        (【任务】<task> → final report). The internal tool transcript never
        touches memory_logs.json, so crystallization never sees tool noise.
    """
    import queue as _queuemod
    import uuid as _uuidmod
    from core.agent_loop import run_task

    data      = request.get_json(silent=True) or {}
    task_text = (data.get("task") or "").strip()
    if not task_text:
        return jsonify({"error": "empty task"}), 400

    with _COMPANION_LOCK:
        COMPANION_STATE["status"] = "WORKING"
    sess = _get_active_session()

    def _generate():
        # A task is real owner activity — cancel any waiting-for-pickup loop.
        _clear_waiting_state()
        active_shard = state._ACTIVE_SHARD
        started_at   = datetime.datetime.now(get_display_tz())
        events       = _queuemod.Queue()
        outcome      = {}

        # Confirm gate: runs ON the worker thread, so blocking here pauses the
        # agent loop mid-task. The confirm_request event rides the same SSE
        # stream to the browser; the owner's click comes back via
        # POST /api/task/approve, which sets the decision and wakes us.
        def _confirm(tool_name, args):
            cid = _uuidmod.uuid4().hex
            ev  = threading.Event()
            with _CONFIRM_LOCK:
                _PENDING_CONFIRMS[cid] = {"event": ev, "decision": None}
            events.put({
                "type": "confirm_request", "id": cid,
                "tool": tool_name, "args": args,
                "timeout": _CONFIRM_TIMEOUT_S,
            })
            answered = ev.wait(timeout=_CONFIRM_TIMEOUT_S)
            with _CONFIRM_LOCK:
                decision = _PENDING_CONFIRMS.pop(cid, {}).get("decision")
            if not answered:
                events.put({"type": "confirm_timeout", "id": cid, "tool": tool_name})
                return False  # silence = no
            return bool(decision)

        # run_task blocks for the whole task, but we must yield SSE events as
        # they happen — so the loop runs in a worker thread and forwards its
        # on_event callbacks through a queue that this generator drains.
        def _worker():
            try:
                with _session_lock:
                    outcome["result"] = run_task(
                        sess, task_text, on_event=events.put, confirm=_confirm)
            except Exception as e:
                outcome["error"] = f"{type(e).__name__}: {e}"
            finally:
                events.put({"type": "_thread_done"})

        threading.Thread(target=_worker, daemon=True).start()

        try:
            while True:
                ev = events.get()
                if ev.get("type") == "_thread_done":
                    break
                yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"

            if "error" in outcome:
                with _COMPANION_LOCK:
                    COMPANION_STATE["status"] = "ONLINE"
                yield f"data: {json.dumps({'error': outcome['error']}, ensure_ascii=False)}\n\n"
                return

            res     = outcome["result"]
            report  = res["report"]
            emotion = res["emotion"]

            # ── Call tag detection — her existing CALL skill composes with
            # task mode: "整理完打电话给我" ends the report with [CALL] and the
            # same machinery as /api/chat fires (bark + waiting state).
            call_action, call_delay, call_note, report = _scan_call_tags(report)
            if call_action == "call_now":
                print(f"[CALL] immediate call triggered by task ({active_shard})", flush=True)
                with _CALL_REASON_LOCK:
                    _PENDING_CALL_REASON["text"]     = report
                    _PENDING_CALL_REASON["fallback"] = report
                threading.Thread(target=_bark_call, daemon=True).start()
                _start_waiting_state()
            elif call_action == "call_later":
                print(f"[CALL_IN] {call_delay}s scheduled by task | note: {call_note!r}", flush=True)
                with _CALL_REASON_LOCK:
                    _PENDING_CALL_REASON["fallback"] = report
                threading.Thread(
                    target=_call_timer_thread,
                    args=(call_delay, call_note, report),
                    daemon=True,
                ).start()

            # One clean memory turn. Emotion tag re-attached so the stored
            # assistant text matches the normal chat-turn log format.
            with _session_lock:
                sess.finish_turn(
                    f"【任务】{task_text}",
                    f"{report} [EMOTION:{emotion}]",
                    user_sent_at  = started_at,
                    reply_done_at = datetime.datetime.now(get_display_tz()),
                    is_owner      = True,
                    matched_kw    = "",
                )

            mem_count = _memory_count_for(
                os.path.join(PROJECT_ROOT, "shards", active_shard, "memories", "memory_logs.json")
            )
            emotion_file = _emotion_to_file(emotion, active_shard)
            with _COMPANION_LOCK:
                if emotion_file:
                    COMPANION_STATE["emotion"] = emotion_file
                COMPANION_STATE["status"] = "ONLINE"
                COMPANION_STATE["memory"] = mem_count

            yield f"data: {json.dumps({'done': True, 'report': report, 'emotion': emotion, 'iterations': res['iterations'], 'tool_calls': res['tool_calls'], 'hit_cap': res['hit_cap']}, ensure_ascii=False)}\n\n"

        except Exception as e:
            with _COMPANION_LOCK:
                COMPANION_STATE["status"] = "ONLINE"
            yield f"data: {json.dumps({'error': str(e)})}\n\n"

    return Response(
        stream_with_context(_generate()),
        mimetype = "text/event-stream",
        headers  = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
