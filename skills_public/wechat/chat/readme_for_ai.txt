================================================================================
  SKILLS / WECHAT / CHAT — README FOR AI AGENTS
  Last updated: 2026-05 (migrated to skills_public/wechat/chat/)
  Written by: development agent (Claude)
  Purpose: Full technical reference for this folder so a new agent can
           understand, debug, or extend the WeChat chat pipeline without
           reading every line from scratch.
================================================================================

────────────────────────────────────────────────────────────────────────────────
WHAT THIS FOLDER DOES
────────────────────────────────────────────────────────────────────────────────
This folder is the WeChat eyes and hands for ALL shards:

  EYES  → watcher.py monitors the WeChat chat window via OCR and writes
           incoming messages to latest_message.json

  HANDS → rpa_sender.py reads the active shard's reply text and physically
           types/pastes it into the WeChat input box and hits Enter via RPA

Together they form the full WeChat I/O loop:

  WeChat screen → [watcher.py OCR] → latest_message.json
                                           ↓
                               webui_public/app.py _vision_file_poller
                                           ↓
                           active shard (get_reply or prepare_turn+LLM)
                                           ↓
                             [rpa_sender.py RPA] → WeChat input box


────────────────────────────────────────────────────────────────────────────────
FILES IN THIS FOLDER
────────────────────────────────────────────────────────────────────────────────
watcher.py          Main OCR monitoring loop. Run as a subprocess by
                    webui_public/app.py. Never import directly into the main process.

rpa_sender.py       Send function. Called directly from app.py's
                    _vision_file_poller via import.

rpa_send_worker.py  Thin subprocess wrapper around rpa_sender.py. Dead code
                    in amber3000 (the old terminal entry main.py was not
                    migrated here). NOT used by app.py (which imports
                    rpa_sender directly). Kept for completeness.

region_overlay.py   Standalone calibration tool. Shows a semi-transparent
                    green box matching monitor_region from config.json.
                    Run it to visually align WeChat over the monitored area.
                    Press T to toggle always-on-top, ESC to close.
                    Has nothing to do with the live pipeline.

latest_message.json Runtime signal file. Written by watcher.py, read by
                    webui_public/app.py poller. (Schema detailed below.)

last_rpa_sent.json  Runtime signal file. Written by rpa_sender.py after
                    each send. Read by watcher.py for echo suppression.

watcher_ready.json  Runtime gate file. Written by watcher.py AFTER the
                    startup overlay is dismissed. The webui_public/app.py poller
                    will not process any messages until this file exists.
                    Deleted by _stop_vision_web() on shutdown.

jpn1.png            Previous frame snapshot. Used for frame-diff comparison.
jpn2.png            Current frame snapshot. Compared against jpn1.


────────────────────────────────────────────────────────────────────────────────
WATCHER.PY — DETAILED BREAKDOWN
────────────────────────────────────────────────────────────────────────────────
Entry point: start_watching()
Launched as: subprocess by app.py _start_vision_web()
Python env:  C:\CSstuff\Minicoda3\envs\ivy_3\python.exe  (has mss, cv2,
             easyocr, numpy, PIL — NOT the same env as webui_public/app.py)

── STARTUP SEQUENCE ──────────────────────────────────────────────────────────

1. Deletes any stale watcher_ready.json from a previous run.
2. Shows OverlayGuide — a red semi-transparent tkinter window positioned
   exactly over monitor_region. This is a visual confirmation step so the
   user can verify WeChat is aligned before monitoring begins.
   Blocks on tkinter mainloop until user clicks or presses ESC.
3. Writes watcher_ready.json  ← THIS is the gate signal for the poller.
4. Begins the main monitoring loop.

── MAIN LOOP ─────────────────────────────────────────────────────────────────

Every SCAN_INTERVAL seconds (default 2.0s from config):

  a. Grab screenshot of monitor_region using mss.
  b. Convert BGRA → BGR, save as jpn2.png.
  c. Load jpn1.png (previous frame). If it doesn't exist yet, copy jpn2
     to jpn1 and skip this cycle (need a baseline before diffing).
  d. FRAME DIFF: compute mean absolute pixel difference between jpn1 and
     jpn2 (all three BGR channels, mean over all pixels).
     If diff ≤ frame_diff_threshold (1.0 by default):
       → screen hasn't changed enough, skip OCR, save GPU cycles.
     If diff > threshold:
       → something changed, run OCR.
  e. OCR: preprocess (2x upscale BGR→RGB via PIL LANCZOS), then
     easyocr.Reader.readtext() on the scaled image.
  f. Parse result with _bottom_text_from_result() (see below).
  g. If new non-empty text differs from last_msg AND it's not Ivy's own sent bubble:
       - Check RPA cooldown (last_rpa_sent.json, 6-second window)
       - If NOT in cooldown:
           - OCR the header region to get contact name
           - Write latest_message.json with consumed=false
           - Update last_msg
  h. Copy jpn2 → jpn1 (current frame becomes next baseline).

── _bottom_text_from_result() — TEXT RECONSTRUCTION ─────────────────────────

This is the most complex function in the folder. EasyOCR does NOT return
blocks in reading order — it returns them in neural-net detection order,
which is effectively random. This function reconstructs correct reading order.

Input: list of (bbox, text, confidence) from EasyOCR
       bbox = [[x1,y1],[x2,y2],[x3,y3],[x4,y4]] (four corners)

Step 1 — Helper functions:
  _xmin(item)  → leftmost x coordinate of the bounding box
  _ymid(item)  → vertical midpoint of the bounding box
  _ysnap(item) → round(ymid / LINE_SNAP) * LINE_SNAP
                 LINE_SNAP = 50px (at 2x scale)
                 This "snaps" fragments on the same visual line to the same
                 bucket, grouping them for correct left-to-right ordering.

Step 2 — Sent/received classification:
  _is_sent(item) → True if the text block has a GREEN background
  Detection method: _is_green_bubble(bbox, rgb_img, min_ratio=0.20)
    - Crops the bounding box area (+ 6px padding) from the image
    - Converts BGR patch to HSV
    - Checks if ≥ 20% of pixels fall in WeChat sent-bubble green range:
        HSV lower: [38,  70, 140]
        HSV upper: [68, 255, 255]
        (corresponds to WeChat's #95EC69 green, OpenCV HSV scale)
  IMPORTANT: x-position heuristic (x > 45% of width = sent) was REMOVED.
  It caused rightmost fragments of long received messages to be dropped.
  Color detection alone is the rule now.

Step 3 — Collection:
  Sort all blocks bottom-to-top by ymid (reverse=True).
  Check if the BOTTOMMOST block is sent (green):
    → if yes: Ivy just replied, no new input from contact → return ""
  Collect blocks from bottom upward, stop when hitting a green block.
  This collects everything the contact sent since Ivy's last reply,
  including multi-message sequences like "yo." + "how's ur day?"

Step 4 — Reading order reconstruction:
  Sort collected blocks by (ysnap, xmin):
    - ysnap: groups fragments on the same visual line together
    - xmin: within each line, sort left to right
  This fixes the scrambled detection order for wrapped messages.

Step 5 — Join with newlines and return.

Example of why this matters:
  A message "那么1，小叶，函数检测2：当前..." wrapping across multiple lines
  gets detected as ~10 fragments in random order. Without the (ysnap, xmin)
  sort the numbers come out as 2→1→4→3→5. With it they come out 1→2→3→4→5.

── _read_contact_name() ──────────────────────────────────────────────────────

OCRs the chat_header_region (title bar above the chat area) to identify
the current contact. Takes the largest-area text block as the name.
Result is passed into latest_message.json as contact_name.

── ECHO SUPPRESSION ──────────────────────────────────────────────────────────

Problem: after rpa_sender.py types Ivy's reply into WeChat, the reply
text appears in the chat window. On the next watcher cycle, OCR sees it
and could mistake Ivy's own message for new input from the contact.

Defence layer 1 — COLOR: _is_green_bubble detects Ivy's sent bubbles
  (green background) and the collection loop stops at them. This handles
  the structural case (Ivy's message is the bottommost block).

Defence layer 2 — COOLDOWN: rpa_sender.py writes last_rpa_sent.json with
  {"sent_at": unix_timestamp} after every send. watcher.py checks: if
  time.time() - sent_at < 6 seconds, skip this detected message entirely.
  This handles edge cases where the green bubble detection might fail
  (e.g., if the screen didn't fully repaint between the send and next scan).

Both layers are active simultaneously.

── CONFIG VALUES USED BY WATCHER.PY ─────────────────────────────────────────

All read from config.json at the amber3000 project root (C:\amber3000_v0.0.1\config.json):
Resolved at runtime as Path(__file__).resolve().parents[3] / "config.json".

  vision_skills.chat_watcher.monitor_region
    {top, left, width, height} — screen region to capture and OCR
    Current value: {top:100, left:396, width:866, height:800}
    width=866 was widened (from 600) to cover both received and sent bubbles.

  vision_skills.chat_watcher.chat_header_region
    {top, left, width, height} — title bar region for contact name OCR
    Current value: {top:125, left:396, width:600, height:45}

  vision_skills.chat_watcher.scan_interval
    Seconds between scans. Default: 2.0

  vision_skills.chat_watcher.frame_diff_threshold
    Mean pixel diff (0-255) required to trigger OCR. Default: 1.0
    Too low: triggers OCR on cursor blink / animations (wasted GPU)
    Too high: misses subtle message appearances

  vision_skills.chat_watcher.ocr_config
    lang: "ch" → uses ["ch_sim", "en"] language pack
    use_gpu: true
    ocr_version: "PP-OCRv4" (note: this key is in config but watcher.py
      uses EasyOCR, not PaddleOCR — the note refers to a previous attempt)


────────────────────────────────────────────────────────────────────────────────
RPA_SENDER.PY — DETAILED BREAKDOWN
────────────────────────────────────────────────────────────────────────────────
Main function: send_to_wechat(text: str) -> bool
Called from: webui_public/app.py _vision_file_poller (direct import)
             rpa_send_worker.py (subprocess wrapper, dead code in amber3000)

── WINDOW FINDING STRATEGY (three-tier fallback) ────────────────────────────

Tier 1 — Process enumeration (most reliable):
  Uses psutil to find PIDs of wechat.exe / wechatapp.exe / wechatappex.exe /
  weixin.exe. Then win32gui.EnumWindows scans all top-level windows and
  finds the largest visible window belonging to those PIDs.
  This works regardless of the window title (which changes to the contact
  name when a chat is open).

Tier 2 — Title list matching:
  Falls back to pygetwindow.getWindowsWithTitle() with ["微信", "WeChat"]
  plus any extras from config wechat_window_titles.

Tier 3 — Partial title match:
  Scans all windows for any visible window whose title contains a keyword.

── SEND SEQUENCE ─────────────────────────────────────────────────────────────

1. Find WeChat window (three-tier above).
2. Bring to foreground:
   - win32gui.ShowWindow(hwnd, SW_RESTORE) — unminimizes if needed
   - AllowSetForegroundWindow(-1) — tells Windows to allow the switch
   - Simulate Alt key press/release — "borrows" foreground rights
   - win32gui.SetForegroundWindow(hwnd)
   - Falls back to win.activate() if win32 calls fail
   - sleep 0.5s for window to fully appear
3. Click input box at (window_center_x, window_top + 90% of height).
   Input box is anchored to the bottom, 90% is more stable than 88%.
4. pyperclip.copy(text) + Ctrl+V — clipboard paste (more reliable than
   typing for Chinese characters)
5. sleep 0.15s + pyautogui.press("enter")
6. Write last_rpa_sent.json {"sent_at": time.time()} for echo suppression.

── WHY CLIPBOARD INSTEAD OF TYPING ──────────────────────────────────────────

pyautogui.typewrite() only handles ASCII reliably. Chinese characters and
mixed-language text fail or produce garbage. Clipboard paste (pyperclip +
Ctrl+V) works for any Unicode content.


────────────────────────────────────────────────────────────────────────────────
RPA_SEND_WORKER.PY
────────────────────────────────────────────────────────────────────────────────
Thin wrapper around rpa_sender. In amber3000 this is dead code — app.py
imports rpa_sender directly and the old terminal entry (main.py) was not
migrated. Kept for reference.

Usage: python rpa_send_worker.py "text to send"
Exit code 0 = success, 1 = failure.


────────────────────────────────────────────────────────────────────────────────
REGION_OVERLAY.PY
────────────────────────────────────────────────────────────────────────────────
Standalone calibration utility. Does NOT participate in the live pipeline.
Run it when you need to visually verify or re-align the monitor_region.

  python skills/Ivy_chat/region_overlay.py

Shows a semi-transparent green box at exactly monitor_region coordinates.
  T     toggle always-on-top (turn off to drag WeChat on top of it)
  ESC   close

After you're happy with the alignment, update monitor_region in
config.json (project root) if needed.


────────────────────────────────────────────────────────────────────────────────
SIGNAL FILE SCHEMAS
────────────────────────────────────────────────────────────────────────────────

latest_message.json
  Written by: watcher.py when new message detected
  Read/consumed by: _vision_file_poller in webui_public/app.py
  {
    "text":         "full detected message text (multi-line joined with \\n)",
    "contact_name": "OCR'd contact name from title bar (may be empty string)",
    "timestamp":    "YYYY-MM-DD HH:MM:SS",
    "consumed":     false   ← set to true immediately on read to prevent
  }                           double-processing
  SINGLE SLOT: new message overwrites previous. If two messages arrive
  within one scan interval, only the latest survives.
  The poller marks consumed=true before processing so a crash mid-response
  doesn't re-process the same message.

last_rpa_sent.json
  Written by: rpa_sender.py after each successful send
  Read by: watcher.py echo suppression check
  {"sent_at": 1747123456.789}   ← Unix float timestamp
  If time.time() - sent_at < 6.0: suppress current detection.

watcher_ready.json
  Written by: watcher.py after OverlayGuide mainloop exits
  Read by: _vision_file_poller (existence check only)
  {"ready": true, "ts": "YYYY-MM-DD HH:MM:SS"}
  Deleted by: _stop_vision_web() in webui_public/app.py on vision shutdown.
  Also deleted at start of start_watching() to clear any stale file.

jpn1.png / jpn2.png
  BGR PNG snapshots of monitor_region.
  jpn2 = current capture, jpn1 = previous capture.
  Frame diff is computed between them before deciding to OCR.
  If jpn1 doesn't exist, jpn2 is copied to jpn1 and OCR is skipped for
  that cycle (need a before/after pair to diff).
  Both are overwritten every scan cycle.


────────────────────────────────────────────────────────────────────────────────
IMAGE PREPROCESSING PIPELINE
────────────────────────────────────────────────────────────────────────────────
mss captures BGRA. This goes through two paths:

Path A — frame diff:
  BGRA → drop alpha channel → BGR (numpy slice [:,:,:3])
  Saved as jpn2.png. Diff computed in BGR space (uint8 → float32).

Path B — OCR:
  BGR → reverse channels → RGB (numpy [...,::-1])
  RGB → PIL Image → 2x upscale with LANCZOS
  2x upscale → numpy array → passed to easyocr.readtext()
  Why 2x? WeChat chat text is ~14px. EasyOCR accuracy degrades below ~20px.
  At 2x the text is ~28px, significantly improving recognition quality.
  Side effect: all bounding box coordinates from OCR are in 2x space.
  LINE_SNAP=50 and x-position comparisons are calibrated for 2x scale.

Path C — contact name OCR (header region):
  Same as Path B but on chat_header_region instead of full monitor_region.
  Takes the largest-area OCR block as the name.


────────────────────────────────────────────────────────────────────────────────
KNOWN ISSUES AND GOTCHAS
────────────────────────────────────────────────────────────────────────────────

1. SINGLE-SLOT MESSAGE BUFFER
   latest_message.json holds one message at a time. If a contact sends two
   messages before watcher.py fires (within 2s), only the second is seen.
   Mitigation: scan_interval 2s means this window is small in practice.

2. LINE_SNAP TUNING
   LINE_SNAP=50 (pixels at 2x scale) groups same-line OCR fragments.
   If the user's DPI scaling or WeChat font size differs, lines may be
   shorter/taller and fragments may be mis-grouped. If OCR ordering looks
   wrong again, this value is the first thing to tune.

3. GREEN BUBBLE DETECTION SENSITIVITY
   min_ratio=0.20 means ≥20% of the padded patch must be green.
   If WeChat changes its sent-bubble color or the user uses a theme, the
   HSV range [38,70,140]-[68,255,255] may need updating.
   Test: send a message and check if watcher.py correctly identifies it
   as "sent" by returning "" (empty string) from _bottom_text_from_result.

4. RPA CLICK POSITION
   Input box is clicked at 90% of window height. If WeChat layout changes
   (e.g., sticker panel open, emoji toolbar visible), this may land in
   the wrong place. The value 0.90 can be tuned in rpa_sender.py.

5. WIN32 FOREGROUND RIGHTS
   Windows throttles SetForegroundWindow for processes that don't have
   foreground rights. The Alt key simulation is a workaround. If WeChat
   fails to come to front, the click lands on whatever window was active
   and the message goes nowhere. The fallback win.activate() is less
   reliable but avoids a hard crash.

6. WATCHER RUNS IN ivy_3 ENV, POLLER RUNS IN BASE (Flask) ENV
   watcher.py is launched as a subprocess with the ivy_3 Python, which has
   mss, cv2, easyocr, and pyautogui. app.py runs in the base conda env.
   Never import watcher.py directly into the main process — it will fail
   if mss/easyocr are absent. rpa_sender.py IS imported directly so the
   base env needs pyautogui, pyperclip, pygetwindow, psutil, pywin32.

7. OCR MODEL LOAD TIME
   easyocr.Reader is initialized at module level (line: ocr = _build_ocr(OCR_CFG)).
   This means when watcher.py starts, there's a ~5-15 second delay while the
   EasyOCR model loads into GPU memory. The overlay appears immediately but
   monitoring doesn't start until after the model is loaded AND the overlay
   is dismissed. This is intentional — model loads during overlay display time.

8. FRAME DIFF THRESHOLD
   Default 1.0 (mean pixel diff 0-255). Animations, blinking cursor, or
   video thumbnails in WeChat can cause constant low-level diff noise.
   If watcher is triggering OCR every cycle even with no new messages,
   raise this value in config.json (try 2.0 or 3.0).
   If messages are being missed, lower it (try 0.5).

================================================================================
