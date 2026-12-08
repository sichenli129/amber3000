"""
routes/system.py — Vision / Listen (PULSE) / MCP toggles + feeds (blueprint "system").

Extracted from app.py (2026-07, refactor step 4h). The owner-facing buttons that
drive the machine's skills:
  GET  /api/vision/feed     drain buffered WeChat incoming/reply events + state
  POST /api/vision/toggle   start/stop the WeChat OCR + red-dot nav subprocesses
  POST /api/listen/toggle   start/stop the local mic → STT → chat panel loop
  GET  /api/listen/feed     drain buffered PULSE transcriptions + state
  GET  /api/mcp/status      snapshot of loaded MCP servers/tools
  POST /api/mcp/reload      re-read mcp_servers.json + reconnect (SKILLS button)

The actual start/stop engines live in system_control.py (shared with the vision
file-poller daemon that stays in app.py until step 5). Feeds/locks/status come
from state.py; rebound flags (state._vision_active / state._listen_active) read
as state.*.
"""

from flask import Blueprint, jsonify

import state
from state import (
    _VISION_FEED_LOCK, _VISION_FEED,
    _LISTEN_FEED_LOCK, _LISTEN_FEED,
    _MCP_LOCK, _MCP_STATUS,
)
from system_control import (
    _start_vision_web, _stop_vision_web,
    _start_listen_web, _stop_listen_web,
    _init_mcp,
)

bp = Blueprint("system", __name__)


# ── Vision routes ─────────────────────────────────────────────────────────────

@bp.route("/api/vision/feed", methods=["GET"])
def get_vision_feed():
    """Drain buffered incoming-message / reply events and report vision state."""
    with _VISION_FEED_LOCK:
        msgs = list(_VISION_FEED)
        _VISION_FEED.clear()
    return jsonify({"active": state._vision_active, "messages": msgs})


@bp.route("/api/vision/toggle", methods=["POST"])
def toggle_vision():
    """Start or stop the vision module depending on current state."""
    if state._vision_active:
        msg = _stop_vision_web()
    else:
        msg = _start_vision_web()
    return jsonify({"active": state._vision_active, "message": msg})


# ── Listen (PULSE) routes ─────────────────────────────────────────────────────

@bp.route("/api/listen/toggle", methods=["POST"])
def toggle_listen():
    if state._listen_active:
        msg = _stop_listen_web()
    else:
        msg = _start_listen_web()
    return jsonify({"active": state._listen_active, "message": msg})


@bp.route("/api/listen/feed", methods=["GET"])
def get_listen_feed():
    with _LISTEN_FEED_LOCK:
        msgs = list(_LISTEN_FEED)
        _LISTEN_FEED.clear()
    return jsonify({"active": state._listen_active, "messages": msgs})


# ── MCP (Model Context Protocol) skills ───────────────────────────────────────

@bp.route("/api/mcp/status", methods=["GET"])
def mcp_status():
    with _MCP_LOCK:
        return jsonify(dict(_MCP_STATUS))


@bp.route("/api/mcp/reload", methods=["POST"])
def mcp_reload():
    """Re-read mcp_servers.json and reconnect — the SKILLS button calls this."""
    result = _init_mcp()
    with _MCP_LOCK:
        snapshot = dict(_MCP_STATUS)
    snapshot["reloaded"] = result.get("ok", False)
    return jsonify(snapshot)
