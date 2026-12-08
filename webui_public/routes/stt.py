"""
routes/stt.py — speech-to-text proxy (blueprint "stt").

Extracted from app.py (2026-07, refactor step 4e). POST /api/stt accepts an audio
blob (webm/mp4) and returns {"text","language"}. Primary path is iFlytek (讯飞)
over WebSocket; falls back to local faster-whisper ONLY when the 讯飞 keys are
absent. All the engine logic lives in services/stt.py — this is just the HTTP glue
(save temp file → transcode/transcribe → clean up).
"""

import os

from flask import Blueprint, request, jsonify

from services.stt import (
    _get_stt_model, _iflytek_config, _transcode_to_pcm16k, _iflytek_transcribe,
)

bp = Blueprint("stt", __name__)


@bp.route("/api/stt", methods=["POST"])
def stt_proxy():
    import tempfile
    audio_file = request.files.get("audio")
    if not audio_file:
        return jsonify({"error": "no audio"}), 400
    fname = (audio_file.filename or "audio.webm")
    suffix = ".mp4" if "mp4" in fname else ".webm"
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
        audio_file.save(tmp.name)
        tmp_path = tmp.name
    try:
        fsize = os.path.getsize(tmp_path)
        print(f"[STT] file={tmp_path} size={fsize} bytes", flush=True)

        cfg = _iflytek_config()
        if cfg:
            app_id, api_key, api_secret = cfg
            pcm  = _transcode_to_pcm16k(tmp_path)
            print(f"[STT] 讯飞 pcm={len(pcm)} bytes", flush=True)
            text = _iflytek_transcribe(pcm, app_id, api_key, api_secret)
            print(f"[STT] 讯飞 final: '{text}'", flush=True)
            return jsonify({"text": text, "language": "zh"})

        # Fallback: local faster-whisper (only when 讯飞 keys are absent)
        model = _get_stt_model()
        segments, info = model.transcribe(tmp_path, beam_size=5, language=None)
        segments = list(segments)
        print(f"[STT] whisper segments={len(segments)} lang={info.language}", flush=True)
        text = " ".join(s.text for s in segments).strip()
        print(f"[STT] whisper final: '{text}'", flush=True)
        return jsonify({"text": text, "language": info.language})
    except Exception as e:
        print(f"[STT ERROR] {e}", flush=True)
        return jsonify({"error": str(e)}), 500
    finally:
        try:
            os.remove(tmp_path)
        except Exception:
            pass
