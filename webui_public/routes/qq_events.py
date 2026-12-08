"""Authenticated web API for the quarantined QQ request approval inbox.

  GET  /api/qq/events
  POST /api/qq/events/<id>/decision  {"decision": "accept"|"reject"}
"""

from __future__ import annotations

import re

from flask import Blueprint, jsonify, request, session

from core.im.qq_config import load_qq_config
from core.im.qq_event_service import (
    EventActionFailed,
    EventInboxDisabled,
    QQEventInbox,
)
from core.im.qq_event_store import EventConflict, EventNotFound

bp = Blueprint("qq_events", __name__)

_EVENT_ID_RE = re.compile(r"^[0-9a-f]{24}$")
_PUBLIC_FIELDS = (
    "id", "kind", "sub_type", "user_id", "group_id", "comment",
    "event_time", "created_at", "updated_at", "status", "decision", "error",
)


def _auth_error():
    if session.get("authenticated"):
        return None
    return jsonify({"ok": False, "error": "authentication required"}), 401


def _public_event(event: dict) -> dict:
    """Never expose NapCat's one-use request flag to the browser."""
    return {key: event.get(key) for key in _PUBLIC_FIELDS}


@bp.route("/api/qq/events", methods=["GET"])
def qq_events_get():
    auth = _auth_error()
    if auth:
        return auth
    cfg = load_qq_config()
    if not cfg:
        return jsonify({"ok": True, "enabled": False, "events": [], "pending": 0})
    try:
        events = QQEventInbox(config=cfg).list_events()
    except EventInboxDisabled:
        return jsonify({"ok": True, "enabled": False, "events": [], "pending": 0})
    public = [_public_event(event) for event in events]
    pending = sum(event.get("status") == "pending" for event in events)
    return jsonify({
        "ok": True,
        "enabled": True,
        "events": public,
        "pending": pending,
    })


@bp.route("/api/qq/events/<event_id>/decision", methods=["POST"])
def qq_event_decision(event_id: str):
    auth = _auth_error()
    if auth:
        return auth
    if not _EVENT_ID_RE.fullmatch(event_id or ""):
        return jsonify({"ok": False, "error": "invalid event id"}), 400

    body = request.get_json(silent=True) or {}
    decision = str(body.get("decision") or "").strip().lower()
    if decision not in {"accept", "reject"}:
        return jsonify({"ok": False, "error": "decision must be accept or reject"}), 400

    cfg = load_qq_config()
    if not cfg:
        return jsonify({"ok": False, "error": "QQ is disabled"}), 503
    try:
        event = QQEventInbox(config=cfg).decide(event_id, decision)
        return jsonify({"ok": True, "event": _public_event(event)})
    except EventNotFound:
        return jsonify({"ok": False, "error": "request not found"}), 404
    except EventConflict as e:
        return jsonify({
            "ok": False,
            "error": str(e),
            "event": _public_event(e.event),
        }), 409
    except EventInboxDisabled:
        return jsonify({"ok": False, "error": "QQ event inbox is disabled"}), 503
    except EventActionFailed as e:
        return jsonify({
            "ok": False,
            "error": str(e),
            "event": _public_event(e.event),
        }), 502
