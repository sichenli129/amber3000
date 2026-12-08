"""
routes/companion.py — companion state, sessions, chat-history, shard switch
(blueprint "companion").

Extracted from app.py (2026-07, refactor step 4c; /api/switch-shard added 4h).
Small JSON endpoints the sidebar/chat panel poll:
  GET  /api/chat-history       last N turns from a shard's memory_logs.json
  GET  /api/companion/state    snapshot of the live COMPANION_STATE gauges
  POST /api/companion/state    patch selected gauge fields
  GET  /api/sessions           list the (in-memory) chat-session tabs
  POST /api/sessions           create a new chat-session tab
  POST /api/switch-shard       activate a different shard + refresh gauges

State lives in state.py (COMPANION_STATE + _COMPANION_LOCK); SESSIONS + the
shard read helpers come from shard_web.py. No auth on these (same as before).
"""

import os
import json

from flask import Blueprint, jsonify, request

import state
from state import COMPANION_STATE, _COMPANION_LOCK
from config import PROJECT_ROOT
from core.registry import get_session as _get_session_from_registry
from shard_web import (
    _list_shard_folders, SESSIONS,
    _agent_config_for, _read_shard_theme,
    _amber_pct_for, _memory_count_for,
    _active_amber_path, _active_log_path,
)

bp = Blueprint("companion", __name__)


@bp.route("/api/chat-history", methods=["GET"])
def chat_history():
    """Return the last N turns from a shard's memory_logs.json. Used by the
    frontend after a shard switch to populate the chat panel with the new
    contact's recent conversation. N defaults to the WARMSTART_TURNS constant
    so the chat panel matches what the LLM sees as warm context."""
    shard = (request.args.get("shard") or state._ACTIVE_SHARD).strip()
    try:
        n = max(1, min(200, int(request.args.get("n", "10"))))
    except ValueError:
        n = 10

    if shard not in _list_shard_folders():
        return jsonify({"error": f"unknown shard: {shard}"}), 404

    log_path = os.path.join(PROJECT_ROOT, "shards", shard, "memories", "memory_logs.json")
    try:
        with open(log_path, "r", encoding="utf-8") as f:
            entries = json.load(f)
        if not isinstance(entries, list):
            entries = []
    except Exception:
        entries = []

    recent = entries[-n:] if entries else []
    history = []
    for e in recent:
        history.append({
            "turn_index":   e.get("turn_index"),
            "user":         e.get("user", ""),
            "assistant":    e.get("assistant", ""),
            "timestamp":    e.get("timestamp", ""),
            "user_sent_at": e.get("user_sent_at", ""),
        })
    return jsonify({"shard": shard, "count": len(history), "history": history})


@bp.route("/api/companion/state", methods=["GET"])
def get_companion_state():
    with _COMPANION_LOCK:
        snapshot = dict(COMPANION_STATE)
    return jsonify(snapshot)


@bp.route("/api/companion/state", methods=["POST"])
def update_companion_state():
    data = request.get_json(silent=True) or {}
    with _COMPANION_LOCK:
        for key in ("amber", "memory", "confusion", "link", "status", "emotion"):
            if key in data:
                COMPANION_STATE[key] = data[key]
        snapshot = dict(COMPANION_STATE)
    return jsonify(snapshot)


@bp.route("/api/sessions", methods=["GET"])
def list_sessions():
    return jsonify(SESSIONS)


@bp.route("/api/sessions", methods=["POST"])
def create_session():
    data = request.get_json(silent=True) or {}
    new  = {
        "id":     max((s["id"] for s in SESSIONS), default=0) + 1,
        "title":  data.get("title", "新的对话"),
        "tag":    data.get("tag",   "CHAT"),
        "time":   "now",
        "pinned": False,
        "active": False,
    }
    SESSIONS.insert(0, new)
    return jsonify(new), 201


@bp.route("/api/switch-shard", methods=["POST"])
def switch_shard():
    """Activate a different shard. Updates state._ACTIVE_SHARD, refreshes
    COMPANION_STATE to reflect the new shard's amber/memory counts, and
    returns the new active shard's metadata for the frontend to apply.

    Body: {"shard": "Nomi"}
    """
    data   = request.get_json(silent=True) or {}
    target = (data.get("shard") or "").strip()
    if not target:
        return jsonify({"error": "missing 'shard' in body"}), 400

    available = _list_shard_folders()
    if target not in available:
        return jsonify({
            "error":     f"unknown shard: {target}",
            "available": available,
        }), 404

    with state._ACTIVE_SHARD_LOCK:
        prev = state._ACTIVE_SHARD
        if target == prev:
            # No-op: already active. Return current state so client can refresh
            # without flagging it as an error.
            return jsonify({
                "previous":  prev,
                "active":    target,
                "changed":   False,
                "agent":     _agent_config_for(target),
                "companion": COMPANION_STATE,
                "theme":     _read_shard_theme(target),     # may be None
            })
        state._ACTIVE_SHARD = target
        # Lazy-build the target's session (or return cached one). Doing this
        # under the active-shard lock means the next /api/chat call won't race.
        _get_session_from_registry(target)
        # Reset companion stats to the new shard's data.
        with _COMPANION_LOCK:
            COMPANION_STATE["amber"]     = _amber_pct_for(_active_amber_path())
            COMPANION_STATE["memory"]    = _memory_count_for(_active_log_path())
            COMPANION_STATE["confusion"] = 5
            COMPANION_STATE["link"]      = 90
            COMPANION_STATE["status"]    = "ONLINE"
            # Default emotion until the new shard speaks for the first time.
            COMPANION_STATE["emotion"]   = "Ivy_neutral.png" if target == "Ivy" else "neutral.png"

    print(f"[switch] active shard: {prev} → {target}")
    return jsonify({
        "previous":  prev,
        "active":    target,
        "changed":   True,
        "agent":     _agent_config_for(target),
        "companion": COMPANION_STATE,
        "theme":     _read_shard_theme(target),     # may be None if file missing
    })
