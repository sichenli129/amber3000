"""
services/tts.py — Fish Audio text-to-speech.

Extracted from app.py (2026-07, refactor step 2). All languages route through
Fish Audio (ElevenLabs retired 2026-06). The /api/tts route in app.py calls
_stream_fish_audio(); per-shard voice IDs live in _FISH_VOICES.
"""

# Fish Audio voice IDs per shard.
_FISH_VOICES = {
    "Ivy":  "YOUR_FISH_AUDIO_VOICE_ID",   # Ivy's Chinese voice on Fish Audio
    "Nomi": "YOUR_FISH_AUDIO_VOICE_ID",   # placeholder until Nomi gets her own
}


def _stream_fish_audio(text: str, voice_id: str, api_key: str):
    """Generator: streams MP3 chunks from Fish Audio."""
    import urllib.request, urllib.error
    import msgpack
    url     = "https://api.fish.audio/v1/tts"
    payload = msgpack.packb({
        "text":         text,
        "reference_id": voice_id,
        "format":       "mp3",
        "streaming":    True,
        "normalize":    True,
        "mp3_bitrate":  128,
    })
    req  = urllib.request.Request(url, data=payload,
                                  headers={"Authorization":  f"Bearer {api_key}",
                                           "Content-Type":   "application/msgpack"},
                                  method="POST")
    resp = urllib.request.urlopen(req, timeout=30)
    try:
        while True:
            chunk = resp.read(4096)
            if not chunk:
                break
            yield chunk
    finally:
        resp.close()
