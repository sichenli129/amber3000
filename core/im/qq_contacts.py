"""
core/im/qq_contacts.py — per-QQ-user / per-group short-term memory.

Mirrors skills_public/wechat/nav/contact_memory.py but keys folders by
stable QQ id (not nickname):

  shards/Ivy/contacts/qq_<user_id>/conversation_public_v1.json
  shards/Ivy/contacts/qq_<user_id>/profile.json      (nickname, first_seen)
  shards/Ivy/contacts/qq_group_<group_id>/conversation_public_v1.json
"""

import json
import time
from pathlib import Path

MAX_ROUNDS = 10
CONVERSATION_FILENAME = "conversation_public_v1.json"

_PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _contacts_root(shard_name: str = "Ivy") -> Path:
    return _PROJECT_ROOT / "shards" / shard_name / "contacts"


def _user_dir(user_id: str, shard_name: str = "Ivy") -> Path:
    safe = str(user_id).strip().replace("/", "_").replace("\\", "_")
    return _contacts_root(shard_name) / f"qq_{safe}"


def _group_dir(group_id: str, shard_name: str = "Ivy") -> Path:
    safe = str(group_id).strip().replace("/", "_").replace("\\", "_")
    return _contacts_root(shard_name) / f"qq_group_{safe}"


def ensure_user_profile(user_id: str, nickname: str, shard_name: str = "Ivy") -> Path:
    """Create contact folder on first sight; refresh nickname in profile.json."""
    d = _user_dir(user_id, shard_name)
    d.mkdir(parents=True, exist_ok=True)
    profile_path = d / "profile.json"
    profile = {}
    if profile_path.is_file():
        try:
            with open(profile_path, "r", encoding="utf-8") as f:
                profile = json.load(f)
        except Exception:
            profile = {}
    if not profile.get("first_seen"):
        profile["first_seen"] = time.strftime("%Y-%m-%d %H:%M:%S")
    if nickname:
        profile["nickname"] = nickname
    profile["qq_id"] = str(user_id)
    with open(profile_path, "w", encoding="utf-8") as f:
        json.dump(profile, f, ensure_ascii=False, indent=2)
    return d


def ensure_group_dir(group_id: str, shard_name: str = "Ivy") -> Path:
    """Return the isolated group-history directory, creating it if needed."""
    d = _group_dir(group_id, shard_name)
    d.mkdir(parents=True, exist_ok=True)
    return d


def load_history(contact_dir: Path) -> list:
    # Do not ingest legacy conversation.json: replies produced before the
    # privacy boundary may already contain owner-memory leakage.  The old file
    # remains untouched for forensic/manual review.
    conv_path = contact_dir / CONVERSATION_FILENAME
    if not conv_path.is_file():
        return []
    try:
        with open(conv_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data[-MAX_ROUNDS:]
    except Exception:
        return []


def save_round(contact_dir: Path, user_msg: str, assistant_msg: str) -> None:
    contact_dir.mkdir(parents=True, exist_ok=True)
    conv_path = contact_dir / CONVERSATION_FILENAME
    try:
        if conv_path.is_file():
            with open(conv_path, "r", encoding="utf-8") as f:
                data = json.load(f)
        else:
            data = []
    except Exception:
        data = []
    data.append({
        "turn":      len(data) + 1,
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "user":      user_msg,
        "assistant": assistant_msg,
    })
    data = data[-MAX_ROUNDS:]
    with open(conv_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def format_history(history: list) -> str:
    if not history:
        return ""
    lines = []
    for h in history:
        lines.append(f"用户: {h['user']}")
        lines.append(f"小叶: {h['assistant']}")
    return "\n".join(lines)
