"""
routes/pages.py — the human-facing HTML pages + login gate (blueprint "pages").

Extracted from app.py (2026-07, refactor step 4h):
  GET/POST /login    passcode gate (PASSCODE from config.py); sets the session
  GET      /logout   clear the session → back to /login
  GET      /         the main chat UI (auth-gated), rendered with the active
                     shard's roster/theme/companion gauges + recent memory

Endpoint names are now blueprint-qualified: url_for("pages.login") etc. The
shared _require_auth() (auth.py) redirects to url_for("pages.login"); other page
blueprints (/call, /pet, /plaza) reach login the same way.
"""

from flask import (
    Blueprint, render_template, request,
    redirect, url_for, session,
)

import state
from state import COMPANION_STATE
from config import PASSCODE
from auth import _require_auth
from shard_web import (
    SESSIONS, _read_amber, _build_shard_roster,
    _read_shard_theme, _agent_config_for,
)

bp = Blueprint("pages", __name__)


@bp.route("/login", methods=["GET", "POST"])
def login():
    error = False
    if request.method == "POST":
        code = (request.form.get("code") or "").strip()
        if code == PASSCODE:
            session["authenticated"] = True
            next_page = request.form.get("next") or request.args.get("next") or "/"
            # safety check: only allow relative paths
            if not next_page.startswith("/"):
                next_page = "/"
            return redirect(next_page)
        else:
            error = True
    return render_template("login.html", error=error)


@bp.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("pages.login"))


@bp.route("/")
def index():
    auth = _require_auth()
    if auth: return auth
    pinned = [s for s in SESSIONS if s["pinned"]]
    recent = [s for s in SESSIONS if not s["pinned"]]
    memory = _read_amber(3) or [{"ts": "—", "note": "(no memory yet)"}]
    shards = _build_shard_roster()
    # Initial theme — inlined into the page's <style> block to avoid a flash
    # of default colors before chat.js gets a chance to apply the theme via JS
    # on first paint. Filtered to just the "--*" entries; meta keys go to JS.
    initial_theme = _read_shard_theme(state._ACTIVE_SHARD) or {}
    return render_template(
        "index.html",
        agent           = _agent_config_for(state._ACTIVE_SHARD),
        pinned_sessions = pinned,
        recent_sessions = recent,
        companion       = COMPANION_STATE,
        memory          = memory,
        shards          = shards,
        active_shard    = state._ACTIVE_SHARD,
        initial_theme   = initial_theme,
    )
