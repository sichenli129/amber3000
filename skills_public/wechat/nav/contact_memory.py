"""
contact_memory.py  (skills_public/wechat/nav/)
Per-contact conversation memory — FIFO sliding window, max 10 rounds.

Folder structure (shard-aware):
  shards/{shard_name}/contacts/{contact_name}/conversation.json

All public functions accept an optional shard_name (default "Ivy") so the
WeChat skill can route contact memory to whichever shard is currently active.
"""
import json
import time
from pathlib import Path

MAX_ROUNDS = 10


def _contacts_root(shard_name: str = "Ivy") -> Path:
    # This file lives at skills_public/wechat/nav/contact_memory.py.
    # parents[3] is the amber3000 project root.
    return Path(__file__).resolve().parents[3] / "shards" / shard_name / "contacts"


def _contact_dir(contact_name: str, shard_name: str = "Ivy") -> Path:
    safe = contact_name.strip().replace("/", "_").replace("\\", "_").replace(":", "_")
    return _contacts_root(shard_name) / safe


def load_contact_history(contact_name: str, shard_name: str = "Ivy") -> list:
    """
    Load last MAX_ROUNDS rounds for this contact under the given shard.
    Returns [] if this is a new contact (no folder yet).
    """
    conv_path = _contact_dir(contact_name, shard_name) / "conversation.json"
    if not conv_path.is_file():
        return []
    try:
        with open(conv_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data[-MAX_ROUNDS:]
    except Exception:
        return []


def save_contact_round(
    contact_name: str,
    user_msg: str,
    assistant_msg: str,
    shard_name: str = "Ivy",
):
    """
    Append a new round to this contact's conversation.json under shard_name.
    FIFO: trims to MAX_ROUNDS after appending.
    """
    d = _contact_dir(contact_name, shard_name)
    d.mkdir(parents=True, exist_ok=True)
    conv_path = d / "conversation.json"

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

    # FIFO: keep only last MAX_ROUNDS
    data = data[-MAX_ROUNDS:]

    with open(conv_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def format_history_for_prompt(history: list) -> str:
    """Format contact history as readable text for prompt injection."""
    if not history:
        return ""
    lines = []
    for h in history:
        lines.append(f"用户: {h['user']}")
        lines.append(f"小叶: {h['assistant']}")
    return "\n".join(lines)
