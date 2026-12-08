"""
core/registry.py — Shard dispatcher (the "receptionist") for amber3000.

Single entry point that hands the caller the right Session object for a shard.
Routing rules:
    "Ivy"           → shards/Ivy/speaker.py's Session    (Ivy's fully custom stack)
    anything else   → core/shard_session.GenericShardSession(name)

Phones are cached per process — first call to get_session("Nomi") instantiates,
subsequent calls return the same instance. This is why conversation history
persists across messages within one program run but evaporates on restart.

Typical use:
    from core.registry import get_session
    session = get_session("Nomi")
    text, emotion, _ = session.get_reply("你好")
"""

import os
import sys


# ── Paths ─────────────────────────────────────────────────────────────────────
_HERE         = os.path.dirname(os.path.abspath(__file__))
_PROJECT_ROOT = os.path.dirname(_HERE)
_SHARDS_DIR   = os.path.join(_PROJECT_ROOT, "shards")


# ── Cache ─────────────────────────────────────────────────────────────────────
# Maps shard_name → Session instance. Lives for the duration of the process.
_SESSIONS: dict = {}


# ── Public API ────────────────────────────────────────────────────────────────
def get_session(shard_name: str, owner_name: str = ""):
    """Return a cached Session for `shard_name`. Builds it on first call.

    Returns either:
      - Ivy's custom Session (from shards/Ivy/speaker.py)        when shard_name == "Ivy"
      - A GenericShardSession (from core/shard_session.py)        for any other name

    Both expose the same `get_reply(user_input) -> (text, emotion, diary_triggered)`
    contract, so callers don't need to branch on shard type.

    Raises FileNotFoundError if the requested shard folder doesn't exist.
    """
    if not shard_name or not isinstance(shard_name, str):
        raise ValueError(f"shard_name must be a non-empty string, got: {shard_name!r}")

    if shard_name in _SESSIONS:
        return _SESSIONS[shard_name]

    shard_dir = os.path.join(_SHARDS_DIR, shard_name)
    if not os.path.isdir(shard_dir):
        raise FileNotFoundError(
            f"Shard folder not found: {shard_dir}\n"
            f"Available shards: {list_shards()}"
        )

    if shard_name == "Ivy":
        session = _build_ivy_session(owner_name)
    else:
        # Lazy import keeps Ivy-only callers from paying the cost of importing
        # the generic engine if they never need it.
        from core.shard_session import GenericShardSession
        session = GenericShardSession(shard_name, owner_name=owner_name)

    _SESSIONS[shard_name] = session
    return session


def list_shards() -> list:
    """Return the names of all shard folders present on disk under shards/."""
    if not os.path.isdir(_SHARDS_DIR):
        return []
    return sorted(
        name for name in os.listdir(_SHARDS_DIR)
        if os.path.isdir(os.path.join(_SHARDS_DIR, name)) and not name.startswith("_")
    )


def clear_cache() -> None:
    """Drop all cached Sessions. Mainly useful for tests / hot reloads."""
    _SESSIONS.clear()


# ── Ivy's session is special: imported via her own folder, not via core/ ──────
def _build_ivy_session(owner_name: str):
    """Instantiate Ivy's custom Session from shards/Ivy/speaker.py.

    Ivy's stack assumes shards/Ivy/ is on sys.path (her core.py imports
    `from utils import ...` etc., expecting that folder as a root). We add it
    here on first Ivy lookup. Idempotent — multiple calls won't duplicate.
    """
    ivy_dir = os.path.join(_SHARDS_DIR, "Ivy")
    if ivy_dir not in sys.path:
        sys.path.insert(0, ivy_dir)

    # Imported lazily so that `import core.registry` alone doesn't trigger
    # Ivy's heavy startup (DeepSeek client, memory loads, etc.).
    from speaker import Session as IvySession  # noqa: E402  (lazy by design)
    return IvySession(owner_name=owner_name)
