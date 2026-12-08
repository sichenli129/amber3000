"""
routes/assets.py — static-ish serving endpoints (blueprint "assets").

Extracted from app.py (2026-07, refactor step 4c). These routes serve files or
tiny status payloads and hold no business logic:
  GET /ping                              health check + route dump
  GET /ivy/emotion/<file>                Ivy's emotion PNGs (legacy path)
  GET /shard-portrait/<shard>/<file>     any shard's portrait (Ivy_ fallback)
  GET /api/logs                          drain the web system-log queue
  GET /api/farewell                      pop Ivy's pending spoken farewell

Same URL paths as before; only the Flask endpoint names gain the "assets."
prefix (nothing references them via url_for, so this is safe).
"""

import os

from flask import Blueprint, jsonify, send_from_directory, current_app

from config import EMOTIONS_DIR, PROJECT_ROOT
from state import _LOG_LOCK, _LOG_QUEUE

bp = Blueprint("assets", __name__)


@bp.route("/ping")
def ping():
    return jsonify({"ok": True, "routes": [str(r) for r in current_app.url_map.iter_rules()]})


@bp.route("/ivy/emotion/<path:filename>")
def ivy_emotion(filename):
    return send_from_directory(EMOTIONS_DIR, filename)


@bp.route("/shard-portrait/<shard_name>/<path:filename>")
def shard_portrait(shard_name, filename):
    """Parameterized portrait route for any shard's emotions/ folder.

    URL convention used by sidebar cards: /shard-portrait/<Shard>/<emotion>.png
    e.g. /shard-portrait/Nomi/happy.png → shards/Nomi/emotions/happy.png

    Special-case: Ivy's emotion files are prefixed Ivy_<emotion>.png on disk
    (legacy naming). If the bare <filename> doesn't exist for Ivy, transparently
    fall back to Ivy_<filename> so callers can use the same clean URL style
    for every shard. Generic shards (Nomi+) use clean <emotion>.png naming.

    Returns 404 if neither candidate exists, or if shard_name is invalid.
    """
    # Reject path traversal — shard_name must be a simple folder name.
    if not shard_name or "/" in shard_name or "\\" in shard_name or shard_name.startswith("."):
        return "invalid shard name", 400

    emotions_dir = os.path.join(PROJECT_ROOT, "shards", shard_name, "emotions")
    if not os.path.isdir(emotions_dir):
        return "shard has no emotions folder", 404

    direct = os.path.join(emotions_dir, filename)
    if os.path.exists(direct):
        return send_from_directory(emotions_dir, filename)

    # Ivy legacy: try Ivy_<filename>
    if shard_name == "Ivy":
        prefixed = f"Ivy_{filename}"
        if os.path.exists(os.path.join(emotions_dir, prefixed)):
            return send_from_directory(emotions_dir, prefixed)

    return "portrait not found", 404


@bp.route("/api/logs", methods=["GET"])
def get_logs():
    with _LOG_LOCK:
        msgs = list(_LOG_QUEUE)
        _LOG_QUEUE.clear()
    return jsonify(msgs)


@bp.route("/api/farewell", methods=["GET"])
def farewell_pending():
    """Return + clear the spoken farewell Ivy stashed when an era of memory
    sealed. The BIG farewell fires at startup (amber archive), so the main UI
    fetches this on load; the small one rides the /api/chat done event. Ivy-only —
    empty for other shards or when nothing is pending."""
    text = ""
    try:
        from ivy_core import pop_pending_farewell
        text = pop_pending_farewell()
    except Exception:
        text = ""
    return jsonify({"text": text})
