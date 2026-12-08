"""
routes/plaza.py — the Shard Plaza (碎片广场) feed + its endpoints (blueprint "plaza").

Extracted from app.py (2026-07, refactor step 4g):
  GET  /plaza             the amber Moments-style page (auth-gated)
  GET  /api/plaza/feed    newest N posts
  POST /api/plaza/spark   one shard posts + everyone reacts (author=None → random)
  POST /api/plaza/post    十分 posts / 公告 (announcement → everyone acknowledges)
  GET/POST /api/plaza/auto   read / flip the autonomous heartbeat toggle

Storage lives in core/plaza.py (the ledger); generation in core/plaza_minds.py
(borrows each shard's brain, writes NO memory). The autonomous heartbeat DAEMON
(plaza_scheduler_loop) lives in daemons/plaza.py (step 5); its startup flag-load
is in app.start_runtime(). This blueprint only flips the shared state._PLAZA_AUTO
flag the daemon watches.
"""

from flask import Blueprint, render_template, request, jsonify

import state
from state import _session_lock
from auth import _require_auth
from shard_web import _agent_config_for, _read_shard_theme
from core import plaza as _plaza
from core import plaza_minds as _plaza_minds

bp = Blueprint("plaza", __name__)


@bp.route("/api/plaza/feed", methods=["GET"])
def plaza_feed():
    """Return the newest N plaza posts (default 20)."""
    try:
        n = int(request.args.get("n", 20))
    except (TypeError, ValueError):
        n = 20
    return jsonify({"feed": _plaza.list_feed(n)})


@bp.route("/api/plaza/spark", methods=["POST"])
def plaza_spark():
    """Trigger one plaza thread: a shard posts, everyone else reacts.
    Body (optional): {"author": "<shard>", "seed": {...}}. author=None → random."""
    data   = request.get_json(silent=True) or {}
    author = (data.get("author") or "").strip() or None
    seed   = data.get("seed")
    with _session_lock:
        post = _plaza_minds.spark(author=author, seed=seed)
    if not post:
        return jsonify({"ok": False, "error": "no active shards / generation failed"}), 503
    return jsonify({"ok": True, "post": _plaza.get_post(post["id"])})


@bp.route("/api/plaza/post", methods=["POST"])
def plaza_owner_post():
    """十分 posts to the plaza. Body: {"text": "...", "announcement": false}.
    An announcement makes every shard leave an acknowledgment comment (§7)."""
    data = request.get_json(silent=True) or {}
    text = (data.get("text") or "").strip()
    if not text:
        return jsonify({"ok": False, "error": "empty text"}), 400
    announcement = bool(data.get("announcement"))
    with _session_lock:
        post = _plaza_minds.owner_post(text, is_announcement=announcement)
    return jsonify({"ok": True, "post": _plaza.get_post(post["id"])})


@bp.route("/plaza")
def plaza_page():
    """The Shard Plaza — a Moments-style feed with its OWN 'amber' identity
    (deliberately NOT tied to any single shard's theme). Auth-gated like /.
    Each shard's accent + display name + kanji are passed so a post carries its
    author's identity (avatar ring + name tint) over the shared amber canvas."""
    auth = _require_auth()
    if auth:
        return auth
    feed = _plaza.list_feed(30)
    shards = {}
    for name in _plaza_minds.active_roster():
        cfg   = _agent_config_for(name)
        theme = _read_shard_theme(name) or {}
        shards[name] = {
            "display": cfg.get("name") or name,
            "kanji":   cfg.get("kanji") or name[:1],
            "accent":  theme.get("--acid") or "#f0a83c",
        }
    return render_template("plaza.html", feed=feed, shards=shards,
                           owner_name=_plaza.OWNER_NAME, auto_on=state._PLAZA_AUTO)


def _plaza_set_auto(on: bool) -> None:
    """Flip the heartbeat and persist it to plaza_state.json. The daemon in app.py
    watches state._PLAZA_AUTO, so flipping it here is enough to steer the loop."""
    state._PLAZA_AUTO = bool(on)
    try:
        st = _plaza.load_state()
        st["enabled"] = state._PLAZA_AUTO
        _plaza.save_state(st)
    except Exception as e:
        print(f"[plaza-auto] failed to persist toggle: {e}", flush=True)
    print(f"[plaza-auto] {'ON' if state._PLAZA_AUTO else 'OFF'}", flush=True)


@bp.route("/api/plaza/auto", methods=["GET", "POST"])
def plaza_auto():
    """GET → current heartbeat state. POST {on: bool} → flip it."""
    if request.method == "POST":
        data = request.get_json(silent=True) or {}
        _plaza_set_auto(bool(data.get("on")))
    return jsonify({"on": state._PLAZA_AUTO})
