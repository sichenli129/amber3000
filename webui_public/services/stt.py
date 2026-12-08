"""
services/stt.py — speech-to-text: iFlytek (讯飞) primary, faster-whisper fallback.

Extracted from app.py (2026-07, refactor step 2). The /api/stt route AND the
LISTEN module wiring call these helpers. Primary path streams PCM to 讯飞 over
WebSocket (shared client in core/iflytek_stt.py); the local faster-whisper model
loads lazily and is used ONLY when the 讯飞 keys are absent.
"""

import subprocess
import threading

from secrets_util import load_secrets
from core import iflytek_stt as _iflytek_stt

# 讯飞 endpoint. If your console shows a different host/path, change it here.
# The WebSocket client itself lives in core/iflytek_stt.py (shared with LISTEN).
_IFLYTEK_HOST           = "iat-api.xfyun.cn"
_IFLYTEK_PATH           = "/v2/iat"
# Recorded clips can burst far faster than real time. 0.005s sends a ~20s clip
# in ~2-3s (was 0.04s ≈ real-time = ~20s). Lower toward 0 if 讯飞 tolerates it;
# raise it if you ever see a "发送过快" rejection.
_IFLYTEK_FRAME_INTERVAL = 0.005

_STT_MODEL      = None
_STT_MODEL_LOCK = threading.Lock()


def _get_stt_model():
    global _STT_MODEL
    if _STT_MODEL is None:
        with _STT_MODEL_LOCK:
            if _STT_MODEL is None:
                from faster_whisper import WhisperModel
                import torch
                device       = "cuda" if torch.cuda.is_available() else "cpu"
                compute_type = "float16" if device == "cuda" else "int8"
                print(f"[STT] 加载 faster-whisper large-v3 -> {device.upper()} ({compute_type})", flush=True)
                _STT_MODEL = WhisperModel("large-v3", device=device, compute_type=compute_type)
                print("[STT] 模型已就绪", flush=True)
    return _STT_MODEL


def _iflytek_config():
    """Return (app_id, api_key, api_secret) if all present in secrets.json, else None."""
    sec        = (load_secrets().get("iflytek") or {})
    app_id     = (sec.get("app_id") or "").strip()
    api_key    = (sec.get("api_key") or "").strip()
    api_secret = (sec.get("api_secret") or "").strip()
    if app_id and api_key and api_secret and "PASTE" not in (app_id + api_key + api_secret).upper():
        return app_id, api_key, api_secret
    return None


def _transcode_to_pcm16k(src_path):
    """Decode any browser audio (webm/opus, mp4/aac) → raw PCM s16le 16k mono via ffmpeg."""
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error",
           "-i", src_path, "-ar", "16000", "-ac", "1",
           "-f", "s16le", "-acodec", "pcm_s16le", "pipe:1"]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if proc.returncode != 0:
        raise RuntimeError("ffmpeg failed: " + proc.stderr.decode(errors="ignore")[:300])
    return proc.stdout


def _iflytek_transcribe(pcm, app_id, api_key, api_secret):
    """Thin wrapper → shared 讯飞 client (core/iflytek_stt.py)."""
    return _iflytek_stt.transcribe_pcm(
        pcm, app_id, api_key, api_secret,
        host=_IFLYTEK_HOST, path=_IFLYTEK_PATH, frame_interval=_IFLYTEK_FRAME_INTERVAL,
    )
