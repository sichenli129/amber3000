"""
skills_public/listen/listener.py
Continuous microphone listening with Silero VAD + faster-whisper.

Design:
  - Opens mic once and keeps it open until stop_event is set
  - Silero VAD (neural, ~1 MB) classifies each 32 ms chunk as speech or silence
    — far more accurate than the old RMS energy threshold
  - When speech → silence transition detected, accumulated audio is sent to
    faster-whisper for transcription
  - Language is auto-detected per utterance by default (handles Chinese/English
    switching naturally). Pass language="zh" or "en" to force one language.
  - on_transcription(text) callback fires after each complete utterance

Install once in the Flask base env:
  pip install faster-whisper sounddevice torch

Silero VAD (~1 MB) downloads on first use via torch.hub and is cached locally.
faster-whisper model downloads on first use and is cached at:
  %USERPROFILE%/AppData/Local/huggingface/hub/

Model size guide (faster-whisper):
  "tiny"     ~40 MB    fastest, decent accuracy
  "base"     ~140 MB   recommended — good balance
  "small"    ~460 MB   better accuracy
  "medium"   ~1.5 GB   strong accuracy
  "large-v3" ~3 GB     best quality
"""

import queue
import threading
import numpy as np

SAMPLE_RATE     = 16000              # Whisper + Silero VAD both require 16 kHz
VAD_CHUNK       = 512                # Silero VAD requires exactly 512 samples at 16 kHz
BLOCK_DURATION  = VAD_CHUNK / SAMPLE_RATE   # ~32 ms per block
MIN_SPEECH_SECS = 0.5               # ignore segments shorter than this (noise bursts)
VAD_THRESHOLD   = 0.5               # Silero speech probability cutoff (0.0 – 1.0)

_whisper_model = None
_vad_model     = None
_model_lock    = threading.Lock()


def _get_models(model_size: str = "base", need_whisper: bool = True):
    """Lazy-load and cache models. Thread-safe double-checked lock.

    Silero VAD is ALWAYS loaded (it segments speech, regardless of which engine
    transcribes). faster-whisper is loaded only when need_whisper is True — when
    an external transcribe_fn (e.g. 讯飞) is supplied, the heavy local model is
    skipped entirely."""
    global _whisper_model, _vad_model
    if (need_whisper and _whisper_model is None) or _vad_model is None:
        with _model_lock:
            if need_whisper and _whisper_model is None:
                import torch
                from faster_whisper import WhisperModel
                device       = "cuda" if torch.cuda.is_available() else "cpu"
                compute_type = "float16" if device == "cuda" else "int8"
                print(f"[PULSE] 加载 faster-whisper '{model_size}' → {device.upper()} ({compute_type})")
                _whisper_model = WhisperModel(model_size, device=device, compute_type=compute_type)
                print("[PULSE] faster-whisper 已就绪")
            if _vad_model is None:
                print("[PULSE] 加载 Silero VAD...")
                from silero_vad import load_silero_vad
                _vad_model = load_silero_vad()
                print("[PULSE] Silero VAD 已就绪")
    return _whisper_model, _vad_model


def listen_loop(
    on_transcription,
    stop_event:      threading.Event,
    model_size:      str   = "base",
    language:        str   = None,    # None = auto-detect per utterance
    silence_timeout: float = 1.5,     # seconds of VAD-silence to end an utterance
    transcribe_fn          = None,    # optional: (float32_audio) -> text; bypasses whisper
):
    """
    Blocking function — runs the full continuous listen cycle.
    Call in a daemon thread. Returns when stop_event is set.

    on_transcription(text: str) — called each time a complete utterance is
    detected. Called from this thread (not the audio callback), so network
    and IO work inside it is safe.

    language: None = auto-detect per utterance (handles zh/en switching).
              Pass "zh" or "en" to force a specific language.
    silence_timeout: seconds of VAD-silence after speech before the
                     accumulated audio is treated as a complete utterance.
                     1.5s is a good default with Silero VAD (was 3.0 with
                     the old energy threshold).
    transcribe_fn:   if provided, each complete utterance (a float32 numpy
                     array at 16 kHz mono) is passed to it and the returned
                     string is used as the transcript — this is how the 讯飞
                     cloud engine is injected. When None, the local
                     faster-whisper model transcribes (the original path).
    """
    import torch
    import sounddevice as sd

    use_external = transcribe_fn is not None
    whisper_model, vad_model = _get_models(model_size, need_whisper=not use_external)
    print(f"[PULSE] STT 引擎: {'外部(讯飞)' if use_external else '本地 whisper'}")

    audio_q = queue.Queue()

    def _callback(indata, frames, time_info, status):
        """Non-blocking — just drops 512-sample chunks into the queue."""
        audio_q.put(indata.copy())

    silence_blocks_needed = int(silence_timeout / BLOCK_DURATION)

    speech_frames  = []
    silence_blocks = 0
    in_speech      = False

    with sd.InputStream(
        samplerate = SAMPLE_RATE,
        channels   = 1,
        dtype      = "float32",
        blocksize  = VAD_CHUNK,      # exactly 512 samples — matches Silero VAD
        callback   = _callback,
    ):
        lang_label = language if language else "auto"
        print(f"[PULSE] 持续监听已开启 | VAD=Silero | 语言={lang_label} | 静音超时={silence_timeout}s")

        while not stop_event.is_set():
            try:
                block = audio_q.get(timeout=0.3)
            except queue.Empty:
                continue

            # Silero VAD: score this 32 ms chunk as speech (1.0) or silence (0.0)
            chunk       = torch.from_numpy(block.flatten())
            speech_prob = vad_model(chunk, SAMPLE_RATE).item()
            is_speech   = speech_prob >= VAD_THRESHOLD

            if is_speech:
                in_speech      = True
                silence_blocks = 0
                speech_frames.append(block)

            elif in_speech:
                speech_frames.append(block)   # keep tail silence for natural phrasing
                silence_blocks += 1

                if silence_blocks >= silence_blocks_needed:
                    audio    = np.concatenate(speech_frames).flatten().astype(np.float32)
                    duration = len(audio) / SAMPLE_RATE

                    # Reset immediately — mic stays open for next utterance
                    speech_frames  = []
                    silence_blocks = 0
                    in_speech      = False

                    if duration < MIN_SPEECH_SECS:
                        print(f"[PULSE] 忽略短片段 ({duration:.2f}s)")
                        continue

                    print(f"[PULSE] 语音片段 {duration:.1f}s，开始转录...")
                    try:
                        if use_external:
                            text = (transcribe_fn(audio) or "").strip()
                            if text:
                                print(f"[PULSE] [讯飞] {text}")
                                on_transcription(text)
                            else:
                                print("[PULSE] 转录结果为空，忽略")
                        else:
                            segments, info = whisper_model.transcribe(
                                audio,
                                beam_size = 5,
                                language  = language,   # None → faster-whisper auto-detects
                            )
                            text = " ".join(seg.text for seg in segments).strip()
                            if text:
                                detected = info.language if not language else language
                                print(f"[PULSE] [{detected}] {text}")
                                on_transcription(text)
                            else:
                                print("[PULSE] 转录结果为空，忽略")
                    except Exception as e:
                        import traceback
                        print(f"[PULSE] 转录失败: {e}")
                        traceback.print_exc()

    print("[PULSE] 监听已停止")
