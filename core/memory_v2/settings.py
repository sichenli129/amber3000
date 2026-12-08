"""The Memory v2 settings file: the on/off switch, the chat recall mode, and
the owner's timezone.

Three separate questions: does the database exist, is it healthy, is it
enabled? Chat integration may use Memory v2 only when it is enabled AND
healthy. The owner's admin commands always work regardless.

- Default OFF. A missing or garbled settings file means OFF (fail closed).
- Emergency kill switch: AMBER_MEMORY_V2=off forces OFF without editing files.
  The environment can only turn Memory v2 off, never on.
- Chat recall mode (Stage 6), only meaningful while the switch is ON:
  "off" (default; chat never asks), "shadow" (recall runs and is logged, the
  prompt is unchanged), "on" (recalled memories are added to the prompt).
  Anything unexpected reads as "off".
- Timezone: "auto" (this PC's clock, the default), an IANA name such as
  "Asia/Singapore", or a fixed offset such as "+08:00". Validation and the
  clock itself live in owner_time.py.
"""

import json
import os

from memory_system.lifecycle.launch import inspect_launch

from .paths import MemoryV2Paths

KILL_SWITCH_ENV = "AMBER_MEMORY_V2"
_OFF_VALUES = {"off", "0", "false", "no", "disabled"}

RECALL_MODES = ("off", "shadow", "on")
DEFAULT_TIMEZONE = "auto"


def kill_switch_active() -> bool:
    return os.environ.get(KILL_SWITCH_ENV, "").strip().lower() in _OFF_VALUES


def _read(paths: MemoryV2Paths) -> dict:
    """The settings as a dict; anything unreadable is an empty dict."""
    try:
        with open(paths.settings, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write(paths: MemoryV2Paths, **changes) -> None:
    """Change some keys, keep the others (a garbled file starts again)."""
    data = _read(paths)
    data.update(changes)
    os.makedirs(paths.home, exist_ok=True)
    tmp = paths.settings + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(data, fh, indent=2)
        fh.write("\n")
    os.replace(tmp, paths.settings)


# -- the switch ---------------------------------------------------------------

def stored_enabled(paths: MemoryV2Paths) -> bool:
    """What the settings file says; anything unexpected reads as False."""
    return _read(paths).get("enabled") is True


def is_enabled(paths: MemoryV2Paths) -> bool:
    return stored_enabled(paths) and not kill_switch_active()


def set_enabled(paths: MemoryV2Paths, enabled: bool) -> None:
    if not isinstance(enabled, bool):
        raise TypeError("enabled must be True or False")
    _write(paths, enabled=enabled)


def integration_allowed(paths: MemoryV2Paths) -> bool:
    """The single gate chat integration must ask: enabled AND healthy."""
    return is_enabled(paths) and inspect_launch(paths.database).is_healthy


# -- chat recall mode (Stage 6) -------------------------------------------------

def stored_recall_mode(paths: MemoryV2Paths) -> str:
    mode = _read(paths).get("chat_recall")
    return mode if mode in RECALL_MODES else "off"


def recall_mode(paths: MemoryV2Paths) -> str:
    """The mode chat must obey: "off" unless the switch is ON as well."""
    return stored_recall_mode(paths) if is_enabled(paths) else "off"


def set_recall_mode(paths: MemoryV2Paths, mode: str) -> None:
    if mode not in RECALL_MODES:
        raise ValueError(f"chat recall mode must be one of {', '.join(RECALL_MODES)}")
    _write(paths, chat_recall=mode)


# -- owner timezone (Stage 6) ---------------------------------------------------

def stored_timezone(paths: MemoryV2Paths) -> str:
    value = _read(paths).get("timezone")
    return value if isinstance(value, str) and value.strip() else DEFAULT_TIMEZONE


def set_timezone(paths: MemoryV2Paths, value: str) -> None:
    """Store an already validated value (see owner_time.parse_timezone)."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError("timezone must be text")
    _write(paths, timezone=value.strip())
