"""
webui_public/services/ — external-integration adapters for the web UI.

Each module here wraps a third-party capability that Flask routes call into:
  tts.py   Fish Audio text-to-speech
  stt.py   iFlytek (讯飞) speech-to-text + faster-whisper fallback
  bark.py  Bark push notifications to the owner's iPhone

Extracted from app.py during the 2026-07 blueprint refactor (step 2).
"""
