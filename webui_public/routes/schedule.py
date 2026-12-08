"""
routes/schedule.py — Ivy's 日程 read/write API (blueprint "schedule").

Extracted from app.py (2026-07, refactor step 4h). Thin JSON wrappers over
core/schedule.py (storage + due-logic):
  GET  /api/schedule          list all schedule items
  POST /api/schedule/add      add one item (title, time HH:MM, recurrence, note)
  POST /api/schedule/remove   remove by id

NOTE: the firing DAEMON (schedule_loop) and its reminder generator
(_fire_schedule_reminder, which CALLs 十分 in Ivy's voice) live in
daemons/schedule.py (step 5). These routes only touch the store, so they need
nothing but core.schedule.
"""

from flask import Blueprint, jsonify, request

from core import schedule as _schedule

bp = Blueprint("schedule", __name__)


@bp.route("/api/schedule", methods=["GET"])
def schedule_list():
    return jsonify({"schedule": _schedule.list_items()})


@bp.route("/api/schedule/add", methods=["POST"])
def schedule_add():
    """Body: {title, time:"HH:MM", recurrence:{...}, note}. recurrence defaults
    to daily. Used for testing now; Ivy's [SCHEDULE] tag will call this in S2."""
    data   = request.get_json(silent=True) or {}
    title  = (data.get("title") or "").strip()
    time_s = (data.get("time") or "").strip()
    if not title or not time_s:
        return jsonify({"ok": False, "error": "title and time required"}), 400
    rec  = data.get("recurrence") or {"type": "daily"}
    item = _schedule.add_item(title, time_s, rec, data.get("note", ""))
    return jsonify({"ok": True, "item": item})


@bp.route("/api/schedule/remove", methods=["POST"])
def schedule_remove():
    data = request.get_json(silent=True) or {}
    return jsonify({"ok": _schedule.remove_item((data.get("id") or "").strip())})
