"""
app.py — amber3000 web UI entry point.

Thin, post-refactor (2026-07): app.py only wires the pieces together.
  • create_app()    → builds the Flask app + registers every blueprint. Pure and
                      side-effect-free (NO daemons, NO MCP, NO network) → tests can
                      `from app import create_app; create_app().test_client()`.
  • start_runtime() → the one-time boot side-effects (runtime files, warm Ivy,
                      fill COMPANION_STATE, load plaza-auto flag, start the daemons,
                      load MCP). Called under __main__ (and by run.bat) only.

Everything else lives in its own module:
  routes/*.py        the HTTP endpoints (one blueprint per concern)
  daemons/*.py       the background threads (vision / plaza / schedule)
  system_control.py  vision/listen/mcp start-stop engines
  services/*.py       external adapters (Fish TTS, 讯飞 STT, Bark)
  shard_web.py        shard/emotion/roster/memory read layer
  chat_context.py     ambient turn-context injectors
  memory_context.py   Memory v2 recall injector (the only door to Memory v2)
  call_system.py      [CALL] waiting + timer orchestration
  state.py / config.py  shared mutable state / static paths + constants

Run: python webui_public/app.py   (from amber3000_v0.0.1/)   — or via run.bat.
"""

import os
import sys
import datetime
import logging

# ── Paths / constants → config.py (step 4a) ──────────────────────────────────
from config import BASE_DIR, PROJECT_ROOT, SHARD_IVY, SECRET_KEY, PORT

sys.path.insert(0, SHARD_IVY)
sys.path.insert(0, PROJECT_ROOT)   # for `from core.registry import ...`
# The `core` name collision (Ivy's brain vs our top-level package) was resolved
# 2026-05 by renaming shards/Ivy/core.py → shards/Ivy/ivy_core.py.

# ── Shared runtime state (step 3) ────────────────────────────────────────────
import state
from state import _LOG_LOCK, _LOG_QUEUE, _MAX_LOGS, COMPANION_STATE

# ── Web system-log capture ────────────────────────────────────────────────────
# Installed BEFORE the shard/core imports below so even startup prints are caught.


class _StdoutTee:
    """Mirror every print() to real stdout AND queue it for the web log panel."""
    def __init__(self, original):
        self._orig = original
        self._buf  = ""

    def write(self, s):
        self._orig.write(s)
        self._buf += s
        while "\n" in self._buf:
            line, self._buf = self._buf.split("\n", 1)
            line = line.strip()
            if line:
                entry = {
                    "ts":  datetime.datetime.now().strftime("%H:%M:%S"),
                    "msg": line,
                }
                with _LOG_LOCK:
                    _LOG_QUEUE.append(entry)
                    if len(_LOG_QUEUE) > _MAX_LOGS:
                        _LOG_QUEUE.pop(0)

    def flush(self):       self._orig.flush()
    def isatty(self):      return False
    def fileno(self):      return self._orig.fileno()
    def readable(self):    return False
    def writable(self):    return True


sys.stdout = _StdoutTee(sys.stdout)

from flask import Flask

log = logging.getLogger("werkzeug")
log.setLevel(logging.ERROR)

# ── Boot dependencies (used only by start_runtime) ────────────────────────────
from core.registry import get_session as _get_session_from_registry
from core import plaza as _plaza
from core import schedule as _schedule
from core import device as _device
from shard_web import _calc_amber_pct, _calc_memory_round
from system_control import _init_mcp
from memory_context import warm_up_memory
import daemons   # background threads → daemons/ (step 5); nothing runs on import

# ── Blueprints → registered by create_app() ───────────────────────────────────
# Each route group lives in routes/*.py and imports its deps from
# config/state/shard_web (never from app.py), so registration can't go circular.
from routes.assets import bp as assets_bp
from routes.companion import bp as companion_bp
from routes.chat import bp as chat_bp
from routes.agent import bp as agent_bp
from routes.tts import bp as tts_bp
from routes.stt import bp as stt_bp
from routes.call import bp as call_bp
from routes.pet import bp as pet_bp
from routes.plaza import bp as plaza_bp
from routes.system import bp as system_bp
from routes.schedule import bp as schedule_bp
from routes.qq import bp as qq_bp
from routes.qq_events import bp as qq_events_bp
from routes.pages import bp as pages_bp

_BLUEPRINTS = (
    assets_bp, companion_bp, chat_bp, agent_bp, tts_bp, stt_bp,
    call_bp, pet_bp, plaza_bp, system_bp, schedule_bp, qq_bp, qq_events_bp,
    pages_bp,
)


# ══════════════════════════════════════════════════════════════════════════════
# Application factory + runtime startup (refactor step 4i)
# ══════════════════════════════════════════════════════════════════════════════
def create_app():
    """Build the Flask app and register every blueprint. Pure + side-effect-free:
    NO daemons, NO MCP, NO network — safe to call from a test (app.test_client()).
    The background machinery lives in start_runtime()."""
    app = Flask(
        __name__,
        template_folder = os.path.join(BASE_DIR, "templates"),
        static_folder   = os.path.join(BASE_DIR, "static"),
        static_url_path = "/static",
    )
    app.secret_key = SECRET_KEY   # PASSCODE + SECRET_KEY live in config.py (step 4a)
    for _bp in _BLUEPRINTS:
        app.register_blueprint(_bp)
    return app


def start_runtime():
    """All the boot side-effects (step 4i moved these out of import; step 5 moved
    the daemon bodies into daemons/). Call ONCE, before serving: create runtime
    files, warm Ivy's session, fill COMPANION_STATE, load the plaza-auto flag,
    start the background daemons, and load MCP skills. NOT called on plain import,
    so tests can import app.py freely."""
    # Runtime files (create if absent).
    _plaza.ensure_plaza()        # shared_state/plaza/*
    _schedule.ensure_schedule()  # shared_state/schedule.json
    _device.ensure_device()      # shared_state/device.json

    # Warm Ivy's session so the first chat doesn't pay her ~2s init cost.
    _get_session_from_registry("Ivy")

    # Companion gauges — the dict lives in state.py (empty default); fill it here.
    COMPANION_STATE.update({
        "amber":     _calc_amber_pct(),
        "memory":    _calc_memory_round(),
        "confusion": 5,
        "link":      90,
        "status":    "ONLINE",
        "emotion":   "Ivy_neutral.png",
    })

    # Plaza-auto flag persisted on disk → in-memory state.
    try:
        state._PLAZA_AUTO = bool(_plaza.load_state().get("enabled", False))
    except Exception:
        state._PLAZA_AUTO = False

    # Background daemons (vision poller + nav checker + plaza heartbeat + schedule).
    daemons.start_all()

    # Memory v2 chat recall: load the embedding model in a background thread
    # (only if the owner switched chat recall on). Returns at once.
    warm_up_memory()

    # MCP skills into Ivy's live brain (launches stdio servers; ~seconds).
    _init_mcp()


# =============================================================================
if __name__ == "__main__":
    start_runtime()
    create_app().run(host="0.0.0.0", port=PORT, debug=True, use_reloader=False)   # PORT from config.py
