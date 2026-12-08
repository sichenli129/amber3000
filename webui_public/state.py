"""
state.py — shared runtime state for the web UI (globals + locks).

Extracted from app.py (2026-07, refactor step 3). This is the ONE home for the
mutable state that multiple parts of the web UI touch (routes today; the planned
routes/ blueprints + daemons/ after later steps). Keeping it in a neutral module
lets route files read/write shared state WITHOUT importing app.py — which would
be a circular import.

Two access patterns, and it matters which you use:
  • IMPORT-ONLY objects — locks, Events, queues, and the dicts/lists that are only
    ever mutated IN PLACE — are used by name:  from state import COMPANION_STATE
  • REASSIGNED scalars — flags/counters that get rebound (e.g. _ACTIVE_SHARD,
    the vision/listen flags, the waiting counters, _PLAZA_AUTO) — MUST be read and
    written through the module:  state._ACTIVE_SHARD = "Nomi".  A bare
    `from state import _ACTIVE_SHARD` would freeze a stale copy after rebinding.
    (Siblings that merely share a name-prefix, e.g. _ACTIVE_SHARD_LOCK or
    _PLAZA_AUTO_MIN_SEC, are also reached as state.* — harmless, just consistent.)

Values that need runtime computation at startup (COMPANION_STATE's contents,
_PLAZA_AUTO from plaza_state.json) are declared here as empty/default and filled
in by app.py at boot, so this module stays dependency-free (imports nothing from
the app or core).
"""

import threading

# ── Web system-log capture ────────────────────────────────────────────────────
_LOG_LOCK  = threading.Lock()
_LOG_QUEUE = []
_MAX_LOGS  = 300

# ── Session / shard locks ─────────────────────────────────────────────────────
# _session_lock: serializes shard LLM turns so concurrent requests can't corrupt
#                a shard's state (single-active-shard-at-a-time by design).
# _ACTIVE_SHARD_LOCK: protects mutations to _ACTIVE_SHARD itself.
_session_lock       = threading.Lock()
_ACTIVE_SHARD_LOCK  = threading.Lock()
_COMPANION_LOCK     = threading.Lock()

# ── Active shard (REASSIGNED — access as state._ACTIVE_SHARD) ──────────────────
_ACTIVE_SHARD = "Ivy"

# ── Companion state (populated by app.py at startup; mutated in place after) ───
COMPANION_STATE = {}

# ── Vision / nav runtime state ────────────────────────────────────────────────
# Flags/handles below are REASSIGNED (access via state.*); the feed list + its
# lock + Event are used in place (import by name).
_vision_active       = False
_vision_process      = None          # watcher.py subprocess
_dot_watcher_process = None          # dot_watcher.py subprocess
_vision_enabled      = threading.Event()   # set → poller runs; clear → sleeps
_vision_responding   = False               # True while a vision turn is in-flight
_watcher_was_ready   = False               # first-time ready transition (flush stale msgs)

_VISION_FEED_LOCK = threading.Lock()
_VISION_FEED: list = []
_VISION_FEED_MAX  = 200

# ── Listen (PULSE) runtime state ──────────────────────────────────────────────
_listen_active     = False           # REASSIGNED (access via state.*)
_listen_stop_event = threading.Event()

_LISTEN_FEED_LOCK = threading.Lock()
_LISTEN_FEED: list = []
_LISTEN_FEED_MAX  = 100

# ── Call scheduling ────────────────────────────────────────────────────────────
_CALL_REASON_LOCK    = threading.Lock()
_PENDING_CALL_REASON = {"text": "", "fallback": ""}  # opener shown when /call loads

# ── Waiting-for-pickup state (counters REASSIGNED — access via state.*) ────────
_WAITING_LOCK        = threading.Lock()
_WAITING_FOR_PICKUP  = False   # True while Ivy is waiting for owner to respond
_WAITING_ATTEMPT     = 0       # current retry index (0–4)

# ── Agent confirm gate ─────────────────────────────────────────────────────────
_PENDING_CONFIRMS  = {}                  # confirm_id -> {"event": Event, "decision": bool|None}
_CONFIRM_LOCK      = threading.Lock()
_CONFIRM_TIMEOUT_S = 120

# ── MCP status ─────────────────────────────────────────────────────────────────
_MCP_LOCK   = threading.Lock()
_MCP_STATUS = {"loaded": False, "servers": {}, "tools": {}}

# ── Plaza autonomous heartbeat ────────────────────────────────────────────────
# _PLAZA_AUTO is REASSIGNED (access via state.*); populated by app.py at startup
# from plaza_state.json. The MIN/MAX dice bounds share the prefix so they're also
# reached as state.* (constants, never rebound).
_PLAZA_AUTO_MIN_SEC = 60          # 1 minute  (shortest dice)
_PLAZA_AUTO_MAX_SEC = 4 * 3600    # 4 hours   (longest dice)
_PLAZA_AUTO         = False
