"""
routes/call.py — the mobile voice-call page + its helpers (blueprint "call").

Extracted from app.py (2026-07, refactor step 4e):
  GET  /call              the phone-optimized voice UI (auth-gated)
  GET  /api/call-reason   return + clear the pending call opener (fetched on load)
  GET/POST /api/call-notify   manual Bark trigger (test only)

The opener state lives in state.py (_PENDING_CALL_REASON); the bark sender in
services/bark.py; agent/theme metadata in shard_web.py; the auth gate in auth.py.
"""

from flask import Blueprint, render_template, jsonify

import state
from state import _CALL_REASON_LOCK, _PENDING_CALL_REASON
from auth import _require_auth
from shard_web import _agent_config_for, _read_shard_theme
from services.bark import _bark_call

bp = Blueprint("call", __name__)


@bp.route("/api/call-notify", methods=["GET", "POST"])
def call_notify():
    """Manually trigger a Bark push — for testing."""
    ok = _bark_call()
    return jsonify({"sent": ok})


@bp.route("/api/call-reason", methods=["GET"])
def call_reason():
    """Return and clear the pending call opener.
    Called by /call on page load to get Ivy's opening message."""
    with _CALL_REASON_LOCK:
        text = _PENDING_CALL_REASON.get("text", "")
        _PENDING_CALL_REASON["text"]     = ""
        _PENDING_CALL_REASON["fallback"] = ""
    return jsonify({"text": text})


@bp.route("/call")
def call_page():
    auth = _require_auth()
    if auth: return auth
    agent         = _agent_config_for(state._ACTIVE_SHARD)
    initial_theme = _read_shard_theme(state._ACTIVE_SHARD) or {}
    return render_template(
        "call.html",
        agent         = agent,
        active_shard  = state._ACTIVE_SHARD,
        initial_theme = initial_theme,
    )
