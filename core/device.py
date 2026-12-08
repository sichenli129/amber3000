"""
core/device.py — AMBER PET device shard binding.  [Phase 1b]

The pendant (/pet) talks to _DEVICE_SHARD, independent of the web UI's
_ACTIVE_SHARD. Persists to shared_state/device.json (runtime, gitignored).

Verbal handoff via [DEVICE_SWITCH:ShardName] is scanned in app.py on pet turns.
"""

import json
import os
import threading
from datetime import datetime

_HERE         = os.path.dirname(os.path.abspath(__file__))
_PROJECT_ROOT = os.path.dirname(_HERE)
DEVICE_PATH   = os.path.join(_PROJECT_ROOT, "shared_state", "device.json")

DEFAULT_SHARD = "Ivy"

_LOCK   = threading.RLock()
_STATE  = {"shard": DEFAULT_SHARD, "updated_at": "", "updated_by": "boot_default"}


def _now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _load_json(path: str, default):
    if not os.path.exists(path):
        return default
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        print(f"[device] WARN: failed to read {os.path.basename(path)}: {e}", flush=True)
        return default


def _save_json(path: str, data) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def ensure_device() -> None:
    """Load device.json into memory, or create default Ivy bind."""
    global _STATE
    with _LOCK:
        if os.path.exists(DEVICE_PATH):
            data = _load_json(DEVICE_PATH, None)
            if isinstance(data, dict) and (data.get("shard") or "").strip():
                _STATE = {
                    "shard":      data["shard"].strip(),
                    "updated_at": data.get("updated_at") or "",
                    "updated_by": data.get("updated_by") or "load",
                }
                return
        _STATE = {
            "shard":      DEFAULT_SHARD,
            "updated_at": _now_str(),
            "updated_by": "boot_default",
        }
        _save_json(DEVICE_PATH, _STATE)


def get_shard() -> str:
    with _LOCK:
        return _STATE["shard"]


def get_state() -> dict:
    with _LOCK:
        return dict(_STATE)


def set_shard(name: str, updated_by: str = "api") -> str:
    """Persist a new bind. Returns the previous shard name."""
    global _STATE
    name = (name or "").strip()
    if not name:
        raise ValueError("empty shard name")
    with _LOCK:
        prev = _STATE["shard"]
        if name == prev:
            return prev
        _STATE = {
            "shard":      name,
            "updated_at": _now_str(),
            "updated_by": updated_by,
        }
        _save_json(DEVICE_PATH, _STATE)
        print(f"[device] bind: {prev} → {name} ({updated_by})", flush=True)
        return prev
