"""
shard_web.py — shard / emotion / roster / memory read helpers for the web UI.

Extracted from app.py (2026-07, refactor step 4b). This is the shard-facing read
layer the routes lean on: emotion-tag parsing, the active-session accessor, the
sidebar shard roster, per-shard theme/tagline reads, and the amber/memory gauge
math. All read-only or pure — no Flask, no routes, no daemons.

Imports only foundations (state, config, ivy_core, core.registry), never app.py,
so blueprints can pull these helpers in without a circular import. Rebound state
(the active shard) is reached as state._ACTIVE_SHARD.
"""

import os
import re
import json
import random
import datetime

import state
from config import PROJECT_ROOT
from ivy_core import AMBER_RULES_PATH, MEMORY_LOG_PATH
from core.registry import get_session as _get_session_from_registry

# ── amber3000 root config (screen coordinates, owner name, python exe) ─────────
def _load_amber_config() -> dict:
    try:
        with open(os.path.join(PROJECT_ROOT, "config.json"), "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}

_AMBER_CFG        = _load_amber_config()
OWNER_WECHAT_NAME = _AMBER_CFG.get("owner_wechat_name", "YOUR_WECHAT_NAME")

# Archive thresholds (amber lines / memory rounds) → gauge math below.
AMBER_MAX_LINES   = 500
MEMORY_MAX_ROUNDS = 1000

# ── Emotion helpers ───────────────────────────────────────────────────────────
# Ivy has two-variant emotions (Ivy_smug1 / Ivy_smug2 etc.) that get randomized
# on each reply. Other shards use clean naming (smug.png) and no variants.
# The /shard-portrait route handles Ivy's "Ivy_" prefix fallback transparently
# — so _emotion_to_file returns just the bare "<emotion>.png" and the route
# layer figures out which file to serve per shard.
_IVY_EMOTION_VARIANTS = {
    "smug":     ["Ivy_smug1.png",     "Ivy_smug2.png"],
    "confused": ["Ivy_confused1.png", "Ivy_confused2.png"],
}
_EMOTION_RE = re.compile(r"\[EMOTION:(\w+)\]", re.IGNORECASE)
_VALID_EMOTIONS = {
    "angry", "comforting", "confused", "flustered", "focus", "happy",
    "neutral", "proud", "sad", "shy", "skeptical", "smug",
    "speechless", "surprised", "thinking", "worried",
}


def _emotion_to_file(name: str, shard_name: str = None) -> str:
    """Resolve a raw emotion tag (e.g. "surprised") into the filename that
    should be served for the given shard.

    For Ivy: returns the legacy-prefixed name (Ivy_surprised.png), and if the
        emotion has variants (smug, confused), picks one randomly.
    For other shards: returns clean "<emotion>.png" — matches how Nomi and
        future generic shards name their files in shards/<name>/emotions/.
    """
    name = name.lower().strip()
    if name not in _VALID_EMOTIONS:
        name = "neutral"
    if shard_name == "Ivy":
        if name in _IVY_EMOTION_VARIANTS:
            return random.choice(_IVY_EMOTION_VARIANTS[name])
        return f"Ivy_{name}.png"
    return f"{name}.png"


def _parse_reply(text: str, shard_name: str = None):
    """Strip [EMOTION:xxx] tag; return (clean_text, emotion_filename or None).
    shard_name controls which naming convention the emotion file uses."""
    m = _EMOTION_RE.search(text)
    if m:
        return _EMOTION_RE.sub("", text).strip(), _emotion_to_file(m.group(1), shard_name)
    return text, None


def _get_active_session():
    """Return the cached Session for whichever shard is currently active.
    First call per shard lazy-builds; subsequent calls return the cached
    instance — switching shards is instant (no LLM warmup, no file re-read)."""
    with state._ACTIVE_SHARD_LOCK:
        return _get_session_from_registry(state._ACTIVE_SHARD)


# Per-shard memory paths (used by the post-turn COMPANION_STATE refresh and
# the /api/chat-history endpoint).
def _active_log_path():
    return os.path.join(PROJECT_ROOT, "shards", state._ACTIVE_SHARD, "memories", "memory_logs.json")

def _active_amber_path():
    return os.path.join(PROJECT_ROOT, "shards", state._ACTIVE_SHARD, "memories", "amber.txt")


# ── Agent identity (dynamic per active shard) ─────────────────────────────────
# The character_image points to the parameterized portrait route, which handles
# Ivy's `Ivy_<file>` prefix quirk transparently.
def _agent_config_for(shard_name: str) -> dict:
    meta = _SHARD_DISPLAY.get(shard_name, {})
    display = meta.get("display_name", shard_name)
    return {
        "name":            display,
        "kana":            f"{meta.get('codename', shard_name.upper())} · {meta.get('role', 'SHARD')}",
        "kanji":           display[0] if display else shard_name[0],
        "version":         "v0.0.1",
        "model":           "amber3000",
        "character_image": f"/shard-portrait/{shard_name}/neutral.png",
    }

SESSIONS = [
    {"id": 1, "title": "新的对话", "tag": "CHAT", "time": "now", "pinned": True, "active": True},
]

# ── Memory helpers ────────────────────────────────────────────────────────────

def _read_amber(n: int = 3) -> list:
    try:
        if not os.path.exists(AMBER_RULES_PATH):
            return []
        with open(AMBER_RULES_PATH, "r", encoding="utf-8") as f:
            lines = [l.strip() for l in f if l.strip() and not l.strip().startswith("#")]
        return [{"ts": "AMBER", "note": line} for line in lines[-n:]]
    except Exception:
        return []


def _calc_amber_pct() -> int:
    try:
        if not os.path.exists(AMBER_RULES_PATH):
            return 0
        with open(AMBER_RULES_PATH, "r", encoding="utf-8") as f:
            lines = [l.strip() for l in f if l.strip() and not l.strip().startswith("#")]
        return min(100, int(len(lines) / AMBER_MAX_LINES * 100))
    except Exception:
        return 0


def _calc_memory_round() -> int:
    try:
        if not os.path.exists(MEMORY_LOG_PATH):
            return 0
        with open(MEMORY_LOG_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        return min(MEMORY_MAX_ROUNDS, len(data))
    except Exception:
        return 0


# ══════════════════════════════════════════════════════════════════════════════
# Shard roster (sidebar shard cards)
# ══════════════════════════════════════════════════════════════════════════════
# The active shard lives in the state module (default "Ivy") — accessed via that
# module so rebinds (shard switching) are visible everywhere.

# Per-shard display metadata. Could move to per-shard `display.json` later.
# Format: codename = English ALL CAPS shown under the Chinese name.
#         role    = the slash-suffix shown after codename (COMPANION / SUPPORT / ...).
_SHARD_DISPLAY = {
    "Ivy":  {"display_name": "茶晓茵", "codename": "IVY",  "role": "COMPANION"},
    "Nomi": {"display_name": "浮元子", "codename": "NOMI", "role": "SUPPORT"},
}

# Regex for stripping the [EMOTION:xxx] tag (mirrors core/shard_session.py).
_CARD_EMOTION_RE = re.compile(r'\[EMOTION:([^\]]+)\]', re.IGNORECASE)


def _read_tagline(shard_dir: str) -> str:
    """Read shards/<name>/tagline.txt (single short line). Falls back to empty."""
    path = os.path.join(shard_dir, "tagline.txt")
    if not os.path.exists(path):
        return ""
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.read().strip().splitlines()[0].strip() if f else ""
    except Exception:
        return ""


def _read_shard_theme(shard_name: str) -> dict | None:
    """Read shards/<name>/theme.json. Returns the parsed dict (with CSS-variable
    keys like '--bg-deep') or None if missing/invalid. The frontend's
    applyShardTheme() ignores any non-'--' keys, so meta fields like 'name' and
    '_comment' are safe to include — they'll be passed through but not applied
    as CSS variables.

    Used by /api/switch-shard so each shard's response carries the palette the
    frontend should flip the UI to."""
    path = os.path.join(PROJECT_ROOT, "shards", shard_name, "theme.json")
    if not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except Exception as e:
        print(f"[theme] warn: failed to read {path}: {e}")
        return None


def _last_log_entry(shard_dir: str) -> dict | None:
    """Return the most recent entry from shards/<name>/memories/memory_logs.json
    or None if the log is empty or unreadable."""
    log_path = os.path.join(shard_dir, "memories", "memory_logs.json")
    if not os.path.exists(log_path):
        return None
    try:
        with open(log_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data[-1] if isinstance(data, list) and data else None
    except Exception:
        return None


def _format_last_seen(timestamp_str: str | None) -> str:
    """Convert a 'YYYY-MM-DD HH:MM:SS' timestamp into a friendly relative label.
      < 1 min → 'just now'
      < 1 hr  → 'Nm ago'
      < 24 hr → 'Nh ago'
      < 7 day → 'Nd ago'
      else    → YYYY-MM-DD (absolute date for older)
    Returns 'never' if timestamp is missing/invalid."""
    if not timestamp_str:
        return "never"
    try:
        dt   = datetime.datetime.strptime(timestamp_str, "%Y-%m-%d %H:%M:%S")
        diff = datetime.datetime.now() - dt
        secs = diff.total_seconds()
        if secs < 60:
            return "just now"
        if secs < 3600:
            return f"{int(secs // 60)}m ago"
        if secs < 86400:
            return f"{int(secs // 3600)}h ago"
        if secs < 7 * 86400:
            return f"{int(secs // 86400)}d ago"
        return dt.strftime("%Y-%m-%d")
    except Exception:
        return "—"


def _last_emotion_from_log(entry: dict | None) -> str:
    """Extract the [EMOTION:xxx] tag from the assistant field of a log entry,
    lowercased. Returns 'neutral' if missing or unparseable.

    NOTE: currently unused after the card redesign (emotion line was removed),
    but kept because we may want it back in a future card variant."""
    if not entry:
        return "neutral"
    text = entry.get("assistant") or ""
    m = _CARD_EMOTION_RE.search(text)
    return m.group(1).strip().lower() if m else "neutral"


def _amber_pct_for(amber_path: str) -> int:
    """Path-parameterized version of _calc_amber_pct so any shard's amber.txt
    can be measured. Returns 0-100. Ignores blank lines and `# 更新批次:` headers."""
    try:
        if not os.path.exists(amber_path):
            return 0
        with open(amber_path, "r", encoding="utf-8") as f:
            lines = [l.strip() for l in f if l.strip() and not l.strip().startswith("#")]
        return min(100, int(len(lines) / AMBER_MAX_LINES * 100))
    except Exception:
        return 0


def _memory_count_for(log_path: str) -> int:
    """Path-parameterized version of _calc_memory_round. Returns 0..MEMORY_MAX_ROUNDS."""
    try:
        if not os.path.exists(log_path):
            return 0
        with open(log_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return min(MEMORY_MAX_ROUNDS, len(data))
    except Exception:
        return 0


# ── Per-turn companion gauge math (CNF + LINK) ────────────────────────────────
# Extracted from routes/chat.py (2026-07 cleanup) — the constants used to be
# inline magic numbers. Purely cosmetic gauges on the companion card.
CONFUSION_STEP_PER_TURN = 3     # each chat turn nudges CNF up a little
CONFUSION_CAP           = 95    # CNF never quite maxes out
LINK_FLOOR              = 10    # LINK never drops below this
LINK_BASELINE_MS        = 200   # replies faster than this all score the same LINK
LINK_MS_PER_POINT       = 50    # every 50ms of latency costs one LINK point


def _bump_confusion(current: int) -> int:
    """CNF after one more turn: +CONFUSION_STEP_PER_TURN, capped."""
    return min(CONFUSION_CAP, current + CONFUSION_STEP_PER_TURN)


def _link_from_latency(elapsed_ms: int) -> int:
    """LINK quality from reply latency: 100 minus one point per
    LINK_MS_PER_POINT of latency (latencies under LINK_BASELINE_MS are
    treated as LINK_BASELINE_MS), clamped to [LINK_FLOOR, 100]."""
    penalty = max(LINK_BASELINE_MS, elapsed_ms) // LINK_MS_PER_POINT
    return max(LINK_FLOOR, min(100, 100 - penalty))


def _list_shard_folders() -> list:
    """Mirror of core.registry.list_shards(), inlined here to avoid the
    `core` name collision with Ivy's shards/Ivy/core.py (see note at top of
    app.py about sys.path). Returns sorted shard folder names."""
    shards_root = os.path.join(PROJECT_ROOT, "shards")
    if not os.path.isdir(shards_root):
        return []
    return sorted(
        name for name in os.listdir(shards_root)
        if os.path.isdir(os.path.join(shards_root, name)) and not name.startswith("_")
    )


def _build_shard_roster() -> list:
    """Discover all shards on disk and build the list of dicts the template
    renders as shard cards. Appends one synthetic 'locked' placeholder at the
    end. Pure read — does not instantiate any shard session.
    """
    roster = []
    shards_root = os.path.join(PROJECT_ROOT, "shards")

    for name in _list_shard_folders():
        shard_dir = os.path.join(shards_root, name)
        meta      = _SHARD_DISPLAY.get(name, {})
        last      = _last_log_entry(shard_dir)
        is_active = (name == state._ACTIVE_SHARD)
        # Active shard wears happy face on the card, inactive ones wear angry.
        card_emotion = "happy" if is_active else "angry"
        # Portrait URL uses the parameterized route added in task #13.
        portrait_url = f"/shard-portrait/{name}/{card_emotion}.png"

        # Per-shard mood bars. amber_pct is already 0-100; memory_count is an
        # absolute round count (we cap the bar fill at 100% client-side via
        # memory_count / MEMORY_MAX_ROUNDS).
        amber_path = os.path.join(shard_dir, "memories", "amber.txt")
        log_path   = os.path.join(shard_dir, "memories", "memory_logs.json")
        amber_pct  = _amber_pct_for(amber_path)
        mem_count  = _memory_count_for(log_path)
        mem_pct    = min(100, int(mem_count / MEMORY_MAX_ROUNDS * 100))

        roster.append({
            "name":         name,
            "display_name": meta.get("display_name", name),
            "codename":     meta.get("codename", name.upper()),
            "role":         meta.get("role", "SHARD"),
            "tagline":      _read_tagline(shard_dir) or "(no tagline)",
            "status":       "active" if is_active else "inactive",
            "last_emotion": _last_emotion_from_log(last),   # kept for future variants
            "last_seen":    _format_last_seen(last.get("timestamp") if last else None),
            "portrait_url": portrait_url,
            "amber_pct":    amber_pct,                       # 0-100, bar fill %
            "memory_count": mem_count,                       # raw round count for label
            "memory_pct":   mem_pct,                         # 0-100, bar fill %
        })

    # Synthetic locked placeholder (one slot, encourages adding more shards).
    roster.append({
        "name":         None,
        "display_name": "?????",
        "codename":     "UNKNOWN",
        "role":         "—",
        "tagline":      "awaiting deployment",
        "status":       "locked",
        "last_emotion": None,
        "last_seen":    None,
        "portrait_url": None,
        "amber_pct":    0,
        "memory_count": 0,
        "memory_pct":   0,
    })
    return roster
