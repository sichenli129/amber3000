"""
core/plaza.py — 碎片广场 (Plaza) storage layer.  [Chunk P1a]

WeChat-Moments-style shared feed for the shards. This module is the STORAGE +
CONFIG core ONLY. It owns shared_state/plaza/ and provides thread-safe
primitives to create posts, comments, and likes. There are deliberately NO
LLM calls and NO shard-memory writes in here yet — generation + the selective
memory-logging model arrive in P1b (pending owner approval for Ivy memory;
see docs/design/plaza_v1_design.md §3 / §11).

Why this split: P1a is decision-free and side-effect-free w.r.t. the shards,
so it can be built and verified on its own. P1b layers the "mind" on top of
this "ledger".

State layout (see docs/design/plaza_v1_design.md §2):
    shared_state/plaza/
      feed.json            ← runtime: list of posts, newest first
      relationships.json   ← owner-authored config (directional 称呼 + 态度)
      rhythm.json          ← owner-authored config (per-shard timing)
      plaza_state.json     ← runtime: scheduler + caps state
      archive/             ← feed.json rotated out when it grows too large

Concurrency: every read-modify-write of feed.json / plaza_state.json goes
through `_LOCK` and is written atomically (temp file + os.replace). This is
the same single-writer discipline app.py uses for _ACTIVE_SHARD — it lets the
future scheduler daemon and Flask request threads share the feed without
corrupting it mid-write.
"""

import json
import os
import threading
import uuid
from datetime import datetime

try:
    # Match the memory_logs.json convention (Asia/Shanghai timestamps).
    from zoneinfo import ZoneInfo
    _TZ = ZoneInfo("Asia/Shanghai")
except Exception:  # zoneinfo or tzdata missing → fall back to local clock
    _TZ = None


# ── Paths ───────────────────────────────────────────────────────────────────
_HERE         = os.path.dirname(os.path.abspath(__file__))
_PROJECT_ROOT = os.path.dirname(_HERE)
_PLAZA_DIR    = os.path.join(_PROJECT_ROOT, "shared_state", "plaza")
_ARCHIVE_DIR  = os.path.join(_PLAZA_DIR, "archive")

FEED_PATH    = os.path.join(_PLAZA_DIR, "feed.json")
RHYTHM_PATH  = os.path.join(_PLAZA_DIR, "rhythm.json")
# NOTE: relationships are PER-SHARD (shards/<name>/relationships.txt), read by
# plaza_minds._load_relationships — there is no central relationships file.
STATE_PATH   = os.path.join(_PLAZA_DIR, "plaza_state.json")

# feed.json is archived once it grows past this many posts (keeps reads light).
FEED_MAX_POSTS = 100

# Owner's display name in the feed (author field of owner posts/announcements).
OWNER_NAME = "十分"


# ── Concurrency ───────────────────────────────────────────────────────────────
# Reentrant so a high-level op (e.g. add_comment) can call helpers that also
# take the lock without deadlocking.
_LOCK = threading.RLock()


# ── Time / id helpers ─────────────────────────────────────────────────────────
def _now_str() -> str:
    """Timestamp string matching memory_logs.json: 'YYYY-MM-DD HH:MM:SS'."""
    now = datetime.now(_TZ) if _TZ else datetime.now()
    return now.strftime("%Y-%m-%d %H:%M:%S")


def _new_post_id() -> str:
    """Collision-safe post id, e.g. 'p_20260612_021409_3f9a'."""
    now = datetime.now(_TZ) if _TZ else datetime.now()
    return "p_" + now.strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:4]


# ── Low-level JSON IO (atomic) ─────────────────────────────────────────────────
def _load_json(path: str, default):
    """Load JSON from `path`, returning `default` if missing/corrupt."""
    if not os.path.exists(path):
        return default
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        print(f"[plaza] WARN: failed to read {os.path.basename(path)}: {e}")
        return default


def _save_json(path: str, data) -> None:
    """Atomically write `data` as pretty JSON to `path` (temp + os.replace)."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)  # atomic on Windows + POSIX


# ── Setup ───────────────────────────────────────────────────────────────────
def ensure_plaza() -> None:
    """Create the plaza dir + runtime files if absent.

    NOTE: never clobbers owner-authored config (relationships.json /
    rhythm.json). Those ship as templates created separately; if they're
    missing we only warn, so a careless run can't wipe the owner's edits.
    """
    os.makedirs(_ARCHIVE_DIR, exist_ok=True)
    if not os.path.exists(FEED_PATH):
        _save_json(FEED_PATH, [])
    if not os.path.exists(STATE_PATH):
        _save_json(STATE_PATH, _default_state())
    if not os.path.exists(RHYTHM_PATH):
        print("[plaza] WARN: rhythm.json not found — scheduler config incomplete.")


def _default_state() -> dict:
    return {
        "enabled": False,          # scheduler off until v1 is verified
        "owner_last_seen": None,   # set when owner posts/visits (P1b/P3)
        "post_counts": {},         # {shard: count_today} (P3 caps)
        "last_seed_fired": {},     # {seed_type: ts} (P3 de-dup)
    }


# ── Feed access ────────────────────────────────────────────────────────────────
def load_feed() -> list:
    """Return the full feed (list of post dicts, newest first)."""
    with _LOCK:
        return _load_json(FEED_PATH, [])


def _save_feed(feed: list) -> None:
    with _LOCK:
        _save_json(FEED_PATH, feed)


def list_feed(n: int = 20) -> list:
    """Return the newest `n` posts."""
    with _LOCK:
        return load_feed()[:n]


def get_post(post_id: str):
    """Return the post dict with `post_id`, or None."""
    with _LOCK:
        for post in load_feed():
            if post.get("id") == post_id:
                return post
    return None


# ── Config access ──────────────────────────────────────────────────────────────
def load_rhythm() -> dict:
    return _load_json(RHYTHM_PATH, {})


def load_state() -> dict:
    with _LOCK:
        return _load_json(STATE_PATH, _default_state())


def save_state(state: dict) -> None:
    with _LOCK:
        _save_json(STATE_PATH, state)


# ── Mutations ──────────────────────────────────────────────────────────────────
def add_post(author: str, text: str, emotion: str = "neutral",
             seed: dict | None = None, is_announcement: bool = False) -> dict:
    """Append a new post to the feed and return it.

    Auto-archives the feed if it exceeds FEED_MAX_POSTS.
    """
    post = {
        "id": _new_post_id(),
        "author": author,
        "is_announcement": bool(is_announcement),
        "text": (text or "").strip(),
        "emotion": emotion or "neutral",
        "created_at": _now_str(),
        "seed": seed,
        "likes": [],
        "comments": [],
        "status": "open",
    }
    with _LOCK:
        feed = load_feed()
        feed.insert(0, post)            # newest first
        if len(feed) > FEED_MAX_POSTS:
            _archive_overflow(feed)
        else:
            _save_feed(feed)
    return post


def add_comment(post_id: str, author: str, text: str,
                emotion: str = "neutral") -> bool:
    """Append a comment to a post. Returns False if post is missing/cooled."""
    with _LOCK:
        feed = load_feed()
        for post in feed:
            if post.get("id") == post_id:
                if post.get("status") == "cooled":
                    return False
                post.setdefault("comments", []).append({
                    "author": author,
                    "text": (text or "").strip(),
                    "emotion": emotion or "neutral",
                    "ts": _now_str(),
                })
                _save_feed(feed)
                return True
    return False


def add_like(post_id: str, author: str) -> bool:
    """Add `author` to a post's likes (idempotent). False if post missing."""
    with _LOCK:
        feed = load_feed()
        for post in feed:
            if post.get("id") == post_id:
                likes = post.setdefault("likes", [])
                if author not in likes:
                    likes.append(author)
                    _save_feed(feed)
                return True
    return False


def cool_post(post_id: str) -> bool:
    """Mark a post 'cooled' so no further comments are accepted (anti-necro)."""
    with _LOCK:
        feed = load_feed()
        for post in feed:
            if post.get("id") == post_id:
                post["status"] = "cooled"
                _save_feed(feed)
                return True
    return False


def _archive_overflow(feed: list) -> None:
    """Move older posts beyond FEED_MAX_POSTS into a timestamped archive file.

    Caller must hold _LOCK. Keeps the active feed light while preserving history.
    """
    keep, overflow = feed[:FEED_MAX_POSTS], feed[FEED_MAX_POSTS:]
    stamp = datetime.now(_TZ).strftime("%Y%m%d_%H%M%S") if _TZ \
        else datetime.now().strftime("%Y%m%d_%H%M%S")
    arch = os.path.join(_ARCHIVE_DIR, f"feed_{stamp}.json")
    _save_json(arch, overflow)
    _save_feed(keep)
    print(f"[plaza] archived {len(overflow)} old posts → {os.path.basename(arch)}")


# ── Self-test ──────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    # Smoke test the storage layer end-to-end. Safe: only touches plaza files.
    print("[plaza] self-test starting…")
    ensure_plaza()

    p = add_post("Ivy", "又是凌晨两点，某人还不睡。我盯着呢。",
                 emotion="angry", seed={"type": "deep_night",
                                        "data": {"time": "02:14"}})
    print("  created post:", p["id"])

    ok_c = add_comment(p["id"], "Nomi", "茵姐又开始查岗了哈哈。", emotion="smug")
    ok_l = add_like(p["id"], "Nomi")
    print("  comment ok:", ok_c, "| like ok:", ok_l)

    feed = list_feed()
    print(f"  feed now has {len(feed)} post(s); newest:")
    print(json.dumps(feed[0], ensure_ascii=False, indent=2))
    print("[plaza] self-test done.")
