"""
core/im/qq_config.py — load QQ / OneBot settings from secrets.json.

Expected secrets.json shape:

    "qq": {
      "enabled": true,
      "owner_qq": "10000001",
      "bot_qq": "10000002",
      "shard": "Ivy",
      "http_url": "http://127.0.0.1:3000",
      "http_token": "...",
      "ws_url": "ws://127.0.0.1:3001",
      "ws_token": "...",
      "group_names": ["茶晓茵", "Ivy", "小叶"],
      "voice_enabled": true,
      "voice_max_chars": 350,
      "reaction_enabled": true,
      "reaction_chance": 0.35,
      "quote_enabled": true,
      "sticker_enabled": true,
      "sticker_max_per_10": 5,
      "poke_enabled": true,
      "poke_outbound_max_per_10": 2,
      "poke_incoming_sticker_chance": 0.70,
      "poke_idle_enabled": true,
      "poke_idle_after_hours": 4,
      "poke_idle_chance_per_minute": 0.02,
      "poke_idle_poke_chance": 0.70,
      "event_inbox_enabled": true
    }

Access lists (whitelist / blacklist) live in shared_state/qq_access.json so
the owner can edit them without touching secrets.
"""

import json
import os
import threading

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_SECRETS_PATH = os.path.join(_PROJECT_ROOT, "secrets.json")
_ACCESS_PATH  = os.path.join(_PROJECT_ROOT, "shared_state", "qq_access.json")

DEFAULT_GROUP_NAMES = ("茶晓茵", "Ivy", "小叶", "斜光到晓")
DEFAULT_VOICE_MAX_CHARS = 350
DEFAULT_REACTION_CHANCE = 0.35
_ACCESS_LOCK = threading.Lock()


def _bounded_number(raw, default, low, high, cast=float):
    try:
        value = cast(raw)
    except (TypeError, ValueError):
        value = cast(default)
    return max(low, min(value, high))


def _load_json(path: str) -> dict:
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def load_access_lists() -> dict:
    """Return normal and super access lists with all QQ ids as strings."""
    with _ACCESS_LOCK:
        data = _load_json(_ACCESS_PATH)

    def _ids(key: str) -> list[str]:
        return list(dict.fromkeys(
            str(x).strip() for x in (data.get(key) or []) if str(x).strip()
        ))

    return {
        "whitelist": _ids("whitelist"),
        "blacklist": _ids("blacklist"),
        "super_users": _ids("super_users"),
        "super_groups": _ids("super_groups"),
    }


def save_access_lists(
    whitelist: list,
    blacklist: list,
    super_users: list | None = None,
    super_groups: list | None = None,
    *,
    owner_qq: str = "",
) -> None:
    """Atomically save access lists while keeping the owner immutable."""
    owner = str(owner_qq or "").strip()

    def _clean(values) -> list[str]:
        return list(dict.fromkeys(
            str(x).strip() for x in (values or []) if str(x).strip()
        ))

    payload = {
        "whitelist": _clean(whitelist),
        "blacklist": _clean(blacklist),
        "super_users": _clean(super_users),
        "super_groups": _clean(super_groups),
    }
    if owner and any(
        owner in payload[key] for key in ("whitelist", "blacklist", "super_users")
    ):
        raise ValueError("owner QQ is immutable and cannot appear in access lists")

    os.makedirs(os.path.dirname(_ACCESS_PATH), exist_ok=True)
    temp_path = _ACCESS_PATH + ".tmp"
    with _ACCESS_LOCK:
        try:
            with open(temp_path, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(temp_path, _ACCESS_PATH)
        finally:
            if os.path.exists(temp_path):
                try:
                    os.remove(temp_path)
                except OSError:
                    pass


def load_owner_qq() -> str:
    """Return the configured owner identity even while the QQ bridge is disabled."""
    raw = (_load_json(_SECRETS_PATH).get("qq") or {})
    return str(raw.get("owner_qq") or "").strip()


def load_qq_config() -> dict | None:
    """Return normalised QQ config, or None when disabled / incomplete."""
    raw = (_load_json(_SECRETS_PATH).get("qq") or {})
    if not raw or raw.get("disabled") or raw.get("enabled") is False:
        return None

    http_url = (raw.get("http_url") or "").strip().rstrip("/")
    ws_url   = (raw.get("ws_url") or "").strip()
    if not http_url or not ws_url:
        return None

    group_names = raw.get("group_names") or list(DEFAULT_GROUP_NAMES)
    if isinstance(group_names, str):
        group_names = [group_names]
    voice_max_chars = _bounded_number(
        raw.get("voice_max_chars", DEFAULT_VOICE_MAX_CHARS),
        DEFAULT_VOICE_MAX_CHARS, 1, 2000, int,
    )
    reaction_chance = _bounded_number(
        raw.get("reaction_chance", DEFAULT_REACTION_CHANCE),
        DEFAULT_REACTION_CHANCE, 0.0, 1.0,
    )
    sticker_max_per_10 = _bounded_number(
        raw.get("sticker_max_per_10", 5), 5, 0, 5, int,
    )
    poke_outbound_max_per_10 = _bounded_number(
        raw.get("poke_outbound_max_per_10", 2), 2, 0, 5, int,
    )
    poke_incoming_sticker_chance = _bounded_number(
        raw.get("poke_incoming_sticker_chance", 0.70), 0.70, 0.0, 1.0,
    )
    poke_incoming_cooldown_seconds = _bounded_number(
        raw.get("poke_incoming_cooldown_seconds", 15), 15, 0.0, 3600.0,
    )
    poke_micro_temperature = _bounded_number(
        raw.get("poke_micro_temperature", 0.9), 0.9, 0.0, 2.0,
    )
    poke_idle_after_hours = _bounded_number(
        raw.get("poke_idle_after_hours", 4), 4, 0.1, 168.0,
    )
    poke_idle_chance_per_minute = _bounded_number(
        raw.get("poke_idle_chance_per_minute", 0.02), 0.02, 0.0, 1.0,
    )
    poke_idle_poke_chance = _bounded_number(
        raw.get("poke_idle_poke_chance", 0.70), 0.70, 0.0, 1.0,
    )

    return {
        "owner_qq":    str(raw.get("owner_qq") or "").strip(),
        "bot_qq":      str(raw.get("bot_qq") or "").strip(),
        "shard":       (raw.get("shard") or "Ivy").strip() or "Ivy",
        "http_url":    http_url,
        "http_token":  (raw.get("http_token") or "").strip(),
        "ws_url":      ws_url,
        "ws_token":    (raw.get("ws_token") or "").strip(),
        "group_names": tuple(str(n).strip() for n in group_names if str(n).strip()),
        # One switch quarantines the optional Fish→NapCat voice path. Text QQ
        # remains fully operational when this is false or synthesis fails.
        "voice_enabled": raw.get("voice_enabled", True) is not False,
        "voice_max_chars": voice_max_chars,
        # Native QQ reactions are contextual first, then pass this stochastic
        # gate plus rolling anti-spam limits in qq_reactions.py.
        "reaction_enabled": raw.get("reaction_enabled", True) is not False,
        "reaction_chance": reaction_chance,
        # Quotes are activity-driven: private bursts and busy groups, not every turn.
        "quote_enabled": raw.get("quote_enabled", True) is not False,
        # Curated local image bank; no-consecutive enforcement means five is
        # the natural maximum in any rolling ten QQ replies.
        "sticker_enabled": raw.get("sticker_enabled", True) is not False,
        "sticker_max_per_10": sticker_max_per_10,
        # Owner-private poke interactions. Probabilities are enforced in Python;
        # the compact LLM call chooses only the exact sticker intent/short phrase.
        "poke_enabled": raw.get("poke_enabled", True) is not False,
        "poke_outbound_max_per_10": poke_outbound_max_per_10,
        "poke_incoming_sticker_chance": poke_incoming_sticker_chance,
        "poke_incoming_cooldown_seconds": poke_incoming_cooldown_seconds,
        "poke_micro_temperature": poke_micro_temperature,
        "poke_idle_enabled": raw.get("poke_idle_enabled", True) is not False,
        "poke_idle_after_hours": poke_idle_after_hours,
        "poke_idle_chance_per_minute": poke_idle_chance_per_minute,
        "poke_idle_poke_chance": poke_idle_poke_chance,
        # Request-event handling is optional and isolated from message chat.
        "event_inbox_enabled": raw.get("event_inbox_enabled", True) is not False,
    }
