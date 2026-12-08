"""
routes/tts.py — text-to-speech proxy (blueprint "tts").

Extracted from app.py (2026-07, refactor step 4e). POST /api/tts routes text
through Fish Audio (every language; ElevenLabs retired 2026-06) and streams back
audio/mpeg. The Fish client + per-shard voice IDs live in services/tts.py; the
key comes from secrets.json.
"""

import json

from flask import Blueprint, request, Response

import state
from secrets_util import load_secrets as _load_secrets
from services.tts import _FISH_VOICES, _stream_fish_audio

bp = Blueprint("tts", __name__)


@bp.route("/api/tts", methods=["POST"])
def tts_proxy():
    """Route all TTS through Fish Audio (every language; ElevenLabs retired 2026-06).
    Expects JSON: {"text": "...", "shard": "Ivy"}
    Returns: audio/mpeg bytes (streamed)"""
    import urllib.error

    data  = request.get_json(force=True)
    text  = (data.get("text") or "").strip()
    shard = data.get("shard") or state._ACTIVE_SHARD

    if not text:
        return json.dumps({"error": "no text"}), 400, {"Content-Type": "application/json"}

    secrets  = _load_secrets()
    api_key  = (secrets.get("fish_audio") or {}).get("api_key", "").strip()
    voice_id = _FISH_VOICES.get(shard, _FISH_VOICES["Ivy"])
    if not api_key or api_key == "PASTE_YOUR_KEY_HERE":
        return json.dumps({"error": "Fish Audio key not set"}), 503, {"Content-Type": "application/json"}

    try:
        audio_bytes = b"".join(_stream_fish_audio(text, voice_id, api_key))
        return Response(audio_bytes, mimetype="audio/mpeg")

    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        print(f"[TTS ERROR] HTTP {e.code}: {body}", flush=True)
        return json.dumps({"error": f"TTS HTTP {e.code}: {body}"}), 502, {"Content-Type": "application/json"}
    except urllib.error.URLError as e:
        return json.dumps({"error": f"TTS unreachable: {e.reason}"}), 503, {"Content-Type": "application/json"}
    except Exception as e:
        return json.dumps({"error": str(e)}), 500, {"Content-Type": "application/json"}
