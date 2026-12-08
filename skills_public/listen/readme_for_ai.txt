================================================================================
  SKILLS / IVY_LISTEN — README FOR AI AGENTS
  Last updated: 2026-05
  Written by: development agent (Claude)
  Purpose: Full technical reference for the PULSE listen module so a new
           agent can understand, debug, or extend it without reading every
           line from scratch.
================================================================================

────────────────────────────────────────────────────────────────────────────────
WHAT THIS FOLDER DOES
────────────────────────────────────────────────────────────────────────────────
Ivy_listen gives Ivy the ability to hear voice input from the owner's
microphone. It is referred to as the PULSE module in the UI.

It is NOT a push-to-talk / record-and-stop system. It runs a continuous
Voice Activity Detection (VAD) loop that:

  1. Listens indefinitely via the microphone
  2. Detects when the user starts and stops speaking (energy threshold)
  3. After 3 seconds of silence following speech → transcribes with Whisper
  4. Calls on_transcription(text) with the result
  5. Immediately loops back to listening for the next utterance
  6. Stops only when stop_event.set() is called (i.e. user clicks LISTEN again)

Transcription uses OpenAI Whisper (open-source, local, free, no internet
after initial model download). Runs on GPU via PyTorch CUDA.


────────────────────────────────────────────────────────────────────────────────
FILES IN THIS FOLDER
────────────────────────────────────────────────────────────────────────────────
listener.py       The entire module. Contains _get_model() and listen_loop().
                  No other runtime files. No signal files. No subprocesses.

README.txt        Brief user-facing note (Chinese). Not a technical reference.

readme_for_ai.txt This file.


────────────────────────────────────────────────────────────────────────────────
DEPENDENCIES — INSTALLATION
────────────────────────────────────────────────────────────────────────────────
CRITICAL: Must be installed in the SAME Python that runs ivy_web_ui.py —
i.e. the `py` launcher's default Python (NOT the ivy_3 conda env).

  py -m pip install openai-whisper sounddevice
  py -m pip install torch torchvision torchaudio \
      --index-url https://download.pytorch.org/whl/cu128

The ivy_3 conda env (used by watcher.py / dot_watcher.py) is a completely
separate environment. Installing there has no effect on ivy_web_ui.py.

Verify GPU is visible:
  py -c "import torch; print(torch.cuda.is_available())"
  → True  : GPU will be used (fast, ~2-3s transcription)
  → False : CPU fallback (slow, ~50s for large model)

RTX 50xx Blackwell GPUs (e.g. RTX 5070 Ti) require CUDA 12.8+, hence the
cu128 index URL above. Older cu117/cu118 wheels will not detect the GPU.

Model cache location: %USERPROFILE%\.cache\whisper\
First activation downloads the model file (large ≈ 3GB). Subsequent runs
load from cache — no internet needed.


────────────────────────────────────────────────────────────────────────────────
LISTENER.PY — DETAILED BREAKDOWN
────────────────────────────────────────────────────────────────────────────────

── CONSTANTS ─────────────────────────────────────────────────────────────────

  SAMPLE_RATE      = 16000   Whisper requires 16 kHz input. Do not change.
  BLOCK_DURATION   = 0.1     100ms audio blocks (10 blocks per second)
  BLOCK_SIZE       = 1600    samples per block (SAMPLE_RATE * BLOCK_DURATION)
  ENERGY_THRESHOLD = 0.02    RMS power cutoff separating speech from silence.
                             For float32 audio the range is 0.0–1.0.
                             Raise (0.03–0.05) if triggering on background noise.
                             Lower (0.01) if quiet speech is missed.
  MIN_SPEECH_SECS  = 0.5    Ignore segments shorter than 0.5s (accidental
                             noise, mouth sounds, brief bumps).

── _get_model(model_size) ────────────────────────────────────────────────────

Thread-safe lazy loader. Called once at the start of listen_loop before
the microphone opens. Uses double-checked locking (_model_lock) so that
if two threads somehow call it simultaneously, only one download/load runs.

  import torch
  device = "cuda" if torch.cuda.is_available() else "cpu"
  _model = whisper.load_model(model_size, device=device)

Model stays resident in memory (GPU VRAM) for the entire session. Loading
takes ~10–15s on first call (from disk to GPU). Subsequent utterances are
near-instant because the model is already loaded.

Current model_size configured in ivy_web_ui.py: "large"
  "tiny"   ~40 MB   fastest, lowest accuracy
  "base"   ~140 MB  was the original default — noticeably worse for Chinese
  "small"  ~460 MB  significant step up
  "medium" ~1.5 GB  good balance
  "large"  ~3 GB    best quality — current setting, recommended for CHS/JPN/ENG

── listen_loop(on_transcription, stop_event, model_size, language,
               silence_timeout, energy_threshold) ───────────────────────────

The main blocking function. Call this inside a daemon thread. It returns
only when stop_event.is_set().

Parameters:
  on_transcription  callable(text: str) — called after each complete utterance.
                    Runs in the listen thread, not the audio callback thread.
                    Safe to do I/O inside it (e.g. push to a feed dict).
  stop_event        threading.Event — set() this to stop the loop gracefully.
  model_size        str — Whisper model to use. Default "base", currently "large".
  language          str or None — force a language ("zh", "en", "ja") or None
                    for per-utterance auto-detection. Currently None.
  silence_timeout   float — seconds of silence after speech before treating
                    accumulated audio as a complete utterance. Currently 3.0s.
  energy_threshold  float — RMS cutoff. Default ENERGY_THRESHOLD (0.02).

Internal flow:

  1. Import sounddevice (lazy, inside function — not at module level).
  2. Create audio_q = queue.Queue().
  3. Define _callback(indata, ...): just puts indata.copy() into audio_q.
     This is a non-blocking sounddevice callback — heavy work must NOT happen
     here or the audio driver will glitch.
  4. Call _get_model(model_size) — loads/returns cached Whisper model.
  5. Compute silence_blocks_needed = int(silence_timeout / BLOCK_DURATION)
     → at 3.0s timeout and 0.1s blocks = 30 blocks of silence needed.
  6. Open sd.InputStream (16kHz, mono, float32, blocksize=1600).
  7. Enter main while loop (exits when stop_event.is_set()):

     a. audio_q.get(timeout=0.3) — pull next 100ms block.
        0.3s timeout so stop_event is checked at least every ~300ms.
        On queue.Empty: continue (check stop_event, try again).

     b. Compute RMS: sqrt(mean(block.flatten() ** 2))

     c. If RMS > energy_threshold:
          speech is happening → append block, reset silence_blocks counter,
          set in_speech = True.

     d. If RMS ≤ threshold AND in_speech:
          this is a silence block after speech → append block (keep natural
          tail), increment silence_blocks.
          If silence_blocks >= silence_blocks_needed:
            → UTTERANCE COMPLETE
            → concatenate all speech_frames into one float32 array
            → compute duration = len(audio) / SAMPLE_RATE
            → reset state (speech_frames=[], silence_blocks=0, in_speech=False)
            → if duration < MIN_SPEECH_SECS: print and skip (noise burst)
            → transcribe:
                kwargs = {"fp16": torch.cuda.is_available(),
                          "initial_prompt": "以下是普通话对话，请添加标点符号。"}
                if language: kwargs["language"] = language
                result = model.transcribe(audio, **kwargs)
                text = result["text"].strip()
            → if text: call on_transcription(text)
            → loop immediately continues — no pause between utterances

     e. If RMS ≤ threshold AND NOT in_speech:
          pre-speech silence — do nothing, just wait.

  8. After loop exits: print "[PULSE] 监听已停止"

── TRANSCRIPTION PARAMETERS ──────────────────────────────────────────────────

fp16:
  True when GPU available (half-precision, ~2x faster, slightly less precise
  but indistinguishable in practice). False on CPU (full float32).

initial_prompt:
  "以下是普通话对话，请添加标点符号。"
  This hints to Whisper that it should add punctuation. Without it, Whisper
  often outputs a wall of text with no commas, periods, or question marks,
  especially for longer Chinese utterances.
  IMPORTANT: Whisper INFERS punctuation from prosody and semantics — it does
  NOT insert commas where you actually paused. The prompt just enables the
  punctuation behaviour; placement is still model-determined. For mixed
  language (EN/JPN), this Chinese prompt is mostly harmless but may bias
  punctuation style slightly toward Chinese conventions.

language:
  None → Whisper auto-detects the dominant language per utterance.
  Works reasonably well for CHS/JPN/ENG and mixed-language speech.
  Set to "zh" to force Chinese (better accuracy for pure Chinese, but will
  mangle or drop English and Japanese words).
  This is configured in ivy_web_ui.py, not in listener.py.


────────────────────────────────────────────────────────────────────────────────
HOW IVY_LISTEN CONNECTS TO IVY_WEB_UI.PY
────────────────────────────────────────────────────────────────────────────────

ivy_web_ui.py manages the full lifecycle. listener.py is a pure library —
it has no knowledge of Flask, sessions, or the feed mechanism.

State variables in ivy_web_ui.py:
  _listen_active     bool              True while listen_loop is running
  _listen_stop_event threading.Event   set() to stop the loop
  _LISTEN_FEED       list              results pushed by on_transcription()
  _LISTEN_FEED_LOCK  threading.Lock    protects _LISTEN_FEED

/api/listen/toggle (POST):
  If not active:
    1. Create stop_evt = threading.Event()
    2. Define on_transcription(text):
         Pushes {"text": text, "ts": timestamp} to _LISTEN_FEED.
         Does NOT call IvySession.get_reply() — Ivy's reply comes from
         the normal /api/chat SSE path triggered by the JS frontend.
    3. Import listen_loop from skills.Ivy_listen.listener
    4. Set _listen_active = True
    5. Launch daemon thread running listen_loop(on_transcription, stop_evt, ...)
    6. Return {"active": true}
  If active:
    1. stop_evt.set() → listen_loop exits on next iteration
    2. _listen_active = False
    3. Return {"active": false}
  Thread finally block always sets _listen_active = False on exit.

/api/listen/feed (GET):
  Drains _LISTEN_FEED, returns {"active": _listen_active, "messages": [...]}
  Polled by JS every 1500ms while listening is active.

JS side (chat_main.js — _pollListenFeed; was chat.js before the 2026-07 split):
  For each message in feed:
    appendSystemMessage('🎙 ' + text)   ← shows what Whisper captured
    sendMessage(text)                    ← routes through /api/chat SSE
  sendMessage(forcedText) bypasses the textarea — reads forcedText directly,
  does not clear input.value. Ivy's reply renders identically to typed replies.


────────────────────────────────────────────────────────────────────────────────
ARCHITECTURE DECISION — WHY JS CALLS /api/chat INSTEAD OF SERVER-SIDE GET_REPLY
────────────────────────────────────────────────────────────────────────────────
Original approach: on_transcription called _ivy_session.get_reply() server-side,
pushed (text, reply) to feed, JS rendered reply with a custom function.

Problem: The custom rendering function looked subtly different from normal
chat replies. Also, calling get_reply() inside the listen thread added
complexity and session lock contention.

Current approach: on_transcription only pushes the transcribed text. The JS
polls, picks up the text, and calls sendMessage(text) — the exact same
function used for typed messages. This means:
  - Ivy's audio replies are 100% visually identical to typed replies
  - No duplicate rendering code
  - No session lock contention in the listen thread
  - The listen module stays simple (pure audio → text)


────────────────────────────────────────────────────────────────────────────────
KNOWN ISSUES AND GOTCHAS
────────────────────────────────────────────────────────────────────────────────

1. WRONG PYTHON ENVIRONMENT
   The #1 failure mode. If "No module named 'whisper'" or torch.cuda.is_available()
   returns False unexpectedly, the wrong Python environment is being used.
   Always install with `py -m pip install ...` (same py that runs ivy_web_ui.py).
   The ivy_3 conda env is for watcher.py / dot_watcher.py only.

2. BLACKWELL GPU (RTX 50xx) REQUIRES cu128 WHEELS
   Standard `pip install torch` pulls a CPU-only or older CUDA build that
   does not support sm_120 (Blackwell compute capability). Must use:
   --index-url https://download.pytorch.org/whl/cu128

3. FIRST ACTIVATION IS SLOW
   The large model (~3GB) takes 10–15s to load from disk into GPU VRAM on
   first LISTEN click. The system log shows "[PULSE] 加载 Whisper 'large' 模型"
   while loading. After load, every utterance is ~2–3s. Model stays in VRAM
   until ivy_web_ui.py is restarted.

4. ENERGY_THRESHOLD TUNING
   0.02 works for a quiet room with a decent mic. In a noisy environment,
   raise to 0.03–0.05 to prevent triggering on background noise. If quiet
   speech is missed, lower to 0.01. Change ENERGY_THRESHOLD constant in
   listener.py or pass energy_threshold= to listen_loop().

5. SILENCE TIMEOUT IS 3 SECONDS
   Configured in ivy_web_ui.py (silence_timeout=3.0 in the listen_loop call).
   This means Ivy doesn't process your speech until you've been quiet for 3s.
   Feels slow for short commands. Reducing to 1.5s makes it snappier but may
   cut off longer sentences mid-pause. Tune in ivy_web_ui.py.

6. POLL INTERVAL ADDS UP TO 1.5s LATENCY
   JS polls /api/listen/feed every 1500ms. After on_transcription fires,
   there's up to 1.5s before JS picks up the text and calls sendMessage.
   Total perceived latency from end of speech: 3s (silence) + 2s (transcribe)
   + 1.5s (poll) + LLM API time = 6–8s minimum. Reduce setInterval value in
   chat_main.js _pollListenFeed if faster pickup is needed.

7. PUNCTUATION IS INFERRED, NOT DETECTED
   The initial_prompt enables punctuation but Whisper places it based on
   semantic understanding, not where you actually paused. Commas and periods
   may be slightly misplaced. This is a Whisper limitation, not a bug.

8. appendSystemMessage SIGNATURE HAS TWO ARGS
   appendSystemMessage(ts, text) in chat_stream.js takes two params. All internal
   PULSE calls use one arg: appendSystemMessage(text). This works because
   a one-liner at the top of the function swaps the args when text===undefined.
   Do NOT remove that overload handling — the click handler will crash with
   "Cannot read properties of undefined (reading 'replace')" in escapeHTML,
   silently preventing the setInterval from starting (listen appears to work
   on the server but JS never polls the feed).

9. ACCURACY LIMITATIONS
   Whisper large is strong but not perfect for casual conversational Chinese.
   Known weak points: names, technical terms, homophones, fast speech.
   Upgrading to faster-whisper (CTranslate2 backend) gives same accuracy
   at 4x speed. FunASR/Paraformer would give better Chinese accuracy.
   These are future upgrade paths, not currently implemented.

================================================================================
