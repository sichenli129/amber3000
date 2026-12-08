"""Optional Fish Audio → NapCat voice delivery for QQ.

This module is deliberately quarantined:

* callers receive only True (voice sent) or False (use normal text);
* no exception is allowed to escape into QQ message handling;
* ``qq.voice_enabled = false`` disables the entire path;
* the module owns and removes every temporary audio file it creates.

NapCat accepts a local MP3 in a OneBot ``record`` segment and performs the
QQ/Silk conversion itself.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
_SECRETS_PATH = _PROJECT_ROOT / "secrets.json"


def _load_fish_key() -> str:
    try:
        with open(_SECRETS_PATH, "r", encoding="utf-8") as f:
            secrets = json.load(f)
        key = str((secrets.get("fish_audio") or {}).get("api_key") or "").strip()
        return "" if "PASTE" in key.upper() else key
    except Exception:
        return ""


def _synthesize_to_mp3(text: str, shard: str) -> str:
    """Return a temporary MP3 path. The caller owns cleanup."""
    # Import lazily: a broken/removed web TTS adapter disables QQ voice only.
    from webui_public.services.tts import _FISH_VOICES, _stream_fish_audio

    api_key = _load_fish_key()
    if not api_key:
        raise RuntimeError("Fish Audio key is not configured")
    voice_id = _FISH_VOICES.get(shard, _FISH_VOICES["Ivy"])

    fd, temp_path = tempfile.mkstemp(prefix="amber_qq_voice_", suffix=".mp3")
    try:
        with os.fdopen(fd, "wb") as f:
            wrote = 0
            for chunk in _stream_fish_audio(text, voice_id, api_key):
                if chunk:
                    f.write(chunk)
                    wrote += len(chunk)
        if wrote == 0:
            raise RuntimeError("Fish Audio returned empty audio")
        return temp_path
    except Exception:
        try:
            os.unlink(temp_path)
        except OSError:
            pass
        raise


def try_send_voice(client, target_id, text: str, *, is_group: bool,
                   config: dict) -> bool:
    """Attempt one QQ voice bubble; return False so caller falls back to text."""
    if not config.get("voice_enabled", False):
        return False

    clean = (text or "").strip()
    max_chars = int(config.get("voice_max_chars", 350))
    if not clean or len(clean) > max_chars:
        if clean and len(clean) > max_chars:
            print(
                f"[QQ voice] skipped: reply length {len(clean)} > {max_chars}",
                flush=True,
            )
        return False

    temp_path = ""
    try:
        temp_path = _synthesize_to_mp3(clean, config.get("shard") or "Ivy")
        file_uri = Path(temp_path).resolve().as_uri()
        if is_group:
            client.send_group_record(target_id, file_uri)
        else:
            client.send_private_record(target_id, file_uri)
        return True
    except Exception as e:
        print(
            f"[QQ voice] unavailable, falling back to text: "
            f"{type(e).__name__}: {e}",
            flush=True,
        )
        return False
    finally:
        if temp_path:
            try:
                os.unlink(temp_path)
            except OSError:
                pass
