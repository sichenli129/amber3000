================================================================================
  SKILLS / WECHAT / NAV — README FOR AI AGENTS
  Last updated: 2026-05 (migrated to skills_public/wechat/nav/; now shard-public)
  Written by: development agent (Claude)
  Purpose: Full technical reference for this folder so a new agent can
           understand, debug, or extend the navigation pipeline without
           reading every line from scratch.
================================================================================

────────────────────────────────────────────────────────────────────────────────
WHAT THIS FOLDER DOES
────────────────────────────────────────────────────────────────────────────────
The nav skill gives the active shard the ability to autonomously switch WeChat conversations.
When a contact sends a message and a red notification dot appears on the
WeChat contact list sidebar, this system detects it and navigates to that
contact so watcher.py (Ivy_chat) can read the new message.

NO machine learning is used here. Everything is classical computer vision —
OpenCV HSV colour thresholding and connected component analysis.

The folder has two runtime scripts and one memory module:

  dot_watcher.py     Continuously monitors the contact panel for red dots.
                     Writes nav_signal.json when a stable dot is detected.

  nav_controller.py  Reads nav_signal.json and physically clicks the contact
                     row in WeChat to switch to it.

  contact_memory.py  Manages per-contact conversation history — SHARD-AWARE.
                     Stores history under shards/{shard_name}/contacts/{name}/.
                     Called after each non-owner WeChat reply to save the round.
                     All functions accept shard_name (default "Ivy").

And two debug/calibration tools (not part of the live pipeline):

  debug_overlay.py        Shows a blue box over contact_panel_region.
  debug_dot_location.py   Captures panel, draws green circles on detected dots,
                          saves debug_dot_location.png (gitignored output).


────────────────────────────────────────────────────────────────────────────────
DOT_WATCHER.PY — DETAILED BREAKDOWN
────────────────────────────────────────────────────────────────────────────────
Entry point: start_watching()
Launched as: subprocess by app.py _start_vision_web()
Python env:  C:\CSstuff\Minicoda3\envs\ivy_3\python.exe (has mss, cv2, numpy)

── WHAT IT WATCHES ───────────────────────────────────────────────────────────

The WeChat contact list sidebar — a narrow vertical strip on the left side
of the WeChat window. Configured in config.json:

  nav_skills.dot_watcher.contact_panel_region
  Current value: {top:100, left:45, width:160, height:530}

This region covers the full height of the visible contact list. Every
contact row that has an unread message will show a red notification badge
(either a muted silent dot or a numbered badge).

── MAIN LOOP ─────────────────────────────────────────────────────────────────

Every scan_interval seconds (default 2.0s):

  1. Grab screenshot of contact_panel_region with mss.
  2. Convert BGRA → BGR (drop alpha channel).
  3. Run _find_red_dots(bgr, cfg) — see below.
  4. If dots found:
       a. Convert panel-relative centroids to absolute screen coordinates:
            abs_x = region["left"] + cx
            abs_y = region["top"]  + cy
       b. TWO-FRAME STABILITY CHECK:
            Compare current topmost dot position to prev_top_dot (last cycle).
            Only write nav_signal.json if SAME position seen twice in a row.
            This filters one-frame flickers caused by RPA send animations
            (when rpa_sender.py types a reply, the chat briefly flashes
            and can produce a false red dot for one frame).
       c. If stable: print detection log + write nav_signal.json (consumed=false)
       d. If not stable yet: print "候选红点" (candidate), store position,
            wait for next cycle to confirm.
  5. If no dots found:
       Reset prev_top_dot = None.
       Write nav_signal.json with {detected: false, consumed: true}.
       This clears stale signals so nav_controller doesn't act on old data.

── _find_red_dots() — THE DETECTION ALGORITHM ────────────────────────────────

Input: BGR image of contact panel, config dict
Output: list of (cx, cy, area) sorted by y ascending (topmost first)

Step 1 — HSV conversion:
  cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)

Step 2 — Red mask (two ranges):
  Red wraps around 0° in HSV (hue 0 = red, hue 180 = also red).
  Two separate inRange calls are needed:
    mask1: hsv_lower  [0,   150, 150] → hsv_upper  [10,  255, 255]  (0°-10°)
    mask2: hsv_lower2 [170, 150, 150] → hsv_upper2 [180, 255, 255]  (170°-180°)
  Combined: mask = bitwise_or(mask1, mask2)
  These values are read from config.json, not hardcoded.

Step 3 — Dilation:
  3x3 kernel, 1 iteration. Connects nearby red pixels that belong to the
  same badge but may have small gaps due to anti-aliasing or JPEG artifacts.
  Deliberately light dilation (not over-dilate) to preserve size differences
  between muted dots and numbered badges.

Step 4 — Connected components:
  cv2.connectedComponentsWithStats(mask, connectivity=8)
  Component 0 is always background — skip it.
  For each component i (1..n):
    area = stats[i, CC_STAT_AREA]
    if area < min_dot_pixels: skip   ← filters noise
    cx, cy = centroids[i]

Step 5 — Size filter:
  min_dot_pixels = 300 (from config, tuned empirically)
  Muted silent dot ≈ 183px   → FILTERED OUT (below threshold)
  Numbered badge  ≈ 517px   → DETECTED    (above threshold)
  300 is the safe midpoint.
  WHY filter muted dots? Muted contacts still float to the top of the list
  when they receive messages, which can cause the navigator to jump to them
  even though the user doesn't want Ivy responding there. Only numbered
  badges indicate unread messages that need a response.

Step 6 — Sort by y ascending (topmost contact first).

── nav_signal.json SCHEMA ────────────────────────────────────────────────────

Written by dot_watcher.py, read by _nav_bg_checker in webui_public/app.py.

When dot detected (stable, two consecutive frames):
{
  "detected":  true,
  "count":     2,                        ← number of dots found
  "top_dot":   {"x": 112, "y": 243},    ← absolute screen coords of topmost
  "all_dots":  [{"x":112,"y":243,"area":517}, ...],
  "timestamp": "2026-05-15 01:38:00",
  "consumed":  false
}

When no dots found:
{
  "detected": false,
  "consumed": true
}

consumed=true means the signal has been acted on (or is stale).
_nav_bg_checker will not jump if consumed=true.

── CONFIG VALUES ─────────────────────────────────────────────────────────────

All from config.json → nav_skills.dot_watcher:

  contact_panel_region    {top, left, width, height} of the contact sidebar
  scan_interval           Seconds between captures. Default: 2.0
  red_hsv_lower           [0,   150, 150]  first red range lower bound
  red_hsv_upper           [10,  255, 255]  first red range upper bound
  red_hsv_lower2          [170, 150, 150]  second red range lower bound
  red_hsv_upper2          [180, 255, 255]  second red range upper bound
  min_dot_pixels          300  blob area threshold (muted ~183, badge ~517)


────────────────────────────────────────────────────────────────────────────────
NAV_CONTROLLER.PY — DETAILED BREAKDOWN
────────────────────────────────────────────────────────────────────────────────
Not a subprocess — imported directly by webui_public/app.py:
  from nav_controller import run_once_from_signal

Called by _nav_bg_checker every 3 seconds when vision is active.

── run_once_from_signal() ────────────────────────────────────────────────────

The main entry point called by app.py._nav_bg_checker().

1. Check if NAV_SIGNAL (nav_signal.json) exists. If not → return False.
2. Load signal. If detected=false or consumed=true → return False.
3. FRESH SCAN — _fresh_top_dot():
     Takes a live screenshot of the contact panel RIGHT NOW and re-detects
     the topmost red dot. Returns current absolute screen coordinates, or
     None if no dot found.
     WHY: The contact list may have re-ordered between when dot_watcher
     wrote the signal and now. If a muted group chat received a message in
     that window, it may have floated to the top, shifting all other
     contacts down. The stored coordinates would then point at the wrong row.
   If fresh scan returns coordinates → use them (live is always preferred)
   If fresh scan returns None       → fall back to stored top_dot coordinates
     (scan may have failed due to environment differences — see GOTCHAS)
   If stored coordinates are also (0,0) → mark consumed, return False.
4. Call jump_to_contact(x, y).
5. Mark signal consumed=true and save.
6. Return True.

── _fresh_top_dot() ──────────────────────────────────────────────────────────

Performs a one-shot live scan of the contact panel.

IMPORTANT: mss, cv2, numpy are imported LAZILY inside this function (not
at module level). nav_controller.py is imported into app.py.py, which
may run in a Python environment that does NOT have mss/cv2/numpy installed.
Lazy imports mean the module loads cleanly regardless of environment.
If the imports fail, full traceback is printed and None is returned,
triggering the fallback to stored coordinates.

Steps:
  1. Add nav directory to sys.path so dot_watcher can be imported.
  2. Import _find_red_dots and _load_config from dot_watcher.
  3. Grab live screenshot of contact_panel_region.
  4. Run _find_red_dots with same config as dot_watcher uses.
  5. Return absolute screen coords of topmost dot, or None.

── jump_to_contact(dot_x, dot_y) ─────────────────────────────────────────────

Physically navigates WeChat to the contact at the given screen coordinates.

dot_x, dot_y = absolute screen position of the red dot (not the contact row
centre — that's computed here from panel config).

Steps:
  1. Load contact_panel_region from config.json.
  2. Compute click target:
       click_x = panel_left + panel_width // 2   (horizontal centre of panel)
       click_y = dot_y                            (same row as the red dot)
  3. _bring_wechat_to_front() — same win32 technique as rpa_sender:
       SW_RESTORE → AllowSetForegroundWindow(-1) → Alt key simulation →
       SetForegroundWindow → sleep 0.4s
  4. pyautogui.click(click_x, click_y) — clicks the contact row
     sleep 0.6s — wait for chat area to switch
  5. KEYBOARD FOCUS TRANSFER:
       Load monitor_region (chat area) from config.json.
       Click the centre of the chat area.
       sleep 0.3s
       WHY: After clicking the contact row, keyboard focus stays on the
       contact list sidebar. Ctrl+End would then scroll the CONTACT LIST
       to the bottom, not the chat messages. Clicking the chat area first
       moves focus there.
  6. pyautogui.hotkey("ctrl", "End") — scroll to newest message
     sleep 0.3s

── _bring_wechat_to_front() ──────────────────────────────────────────────────

Finds the largest visible WeChat window by process enumeration (psutil +
win32gui.EnumWindows), then:
  - ShowWindow(SW_RESTORE) to unminimize
  - AllowSetForegroundWindow(-1) to relax Windows' foreground restrictions
  - Simulate Alt keydown+keyup to "borrow" foreground rights
  - SetForegroundWindow(hwnd)
  - sleep 0.4s

This is the same approach used in rpa_sender.py. Required because Windows
blocks SetForegroundWindow for processes without existing foreground rights.


────────────────────────────────────────────────────────────────────────────────
CONTACT_MEMORY.PY — DETAILED BREAKDOWN
────────────────────────────────────────────────────────────────────────────────
Per-contact conversation memory — SHARD-AWARE.
Called by _vision_file_poller in webui_public/app.py after each non-owner reply.

Storage location: shards/{shard_name}/contacts/{contact_name}/conversation.json
  Where shard_name is the currently active shard at the time of the message.
  Switching active shards means each shard builds its own contact histories.
  (e.g. shards/Ivy/contacts/WuSanGui/ and shards/Nomi/contacts/WuSanGui/ are
   separate files — Ivy and Nomi remember the same person independently.)

Contact name is sanitised (/ \ : replaced with _) before use as folder name.

── Functions ─────────────────────────────────────────────────────────────────

load_contact_history(contact_name, shard_name="Ivy") → list
  Returns the last MAX_ROUNDS (10) rounds from conversation.json for the
  given shard. Returns [] for a new contact with no history yet.
  Called by app.py _vision_file_poller before building the enriched message.

save_contact_round(contact_name, user_msg, assistant_msg, shard_name="Ivy")
  Appends a new round dict to conversation.json:
    {"turn": N, "timestamp": "...", "user": "...", "assistant": "..."}
  Trims to last MAX_ROUNDS (10) after appending — FIFO sliding window.
  Creates the shards/{shard_name}/contacts/{name}/ directory if needed.
  Called by app.py after each successful non-owner RPA send.

format_history_for_prompt(history) → str
  Formats a history list as plain text for prompt injection:
    用户: <message>
    小叶: <reply>
    用户: <message>
    ...
  Called by app.py when building the enriched user message that goes into
  prepare_turn() for non-owner contacts.

── Data flow ─────────────────────────────────────────────────────────────────

  WeChat message detected (non-owner contact)
    → app.py _vision_file_poller
      → load_contact_history(contact, shard_name=_ACTIVE_SHARD)
      → format_history_for_prompt(history)  → enriched user message
      → _get_active_session().prepare_turn(enriched, source="vision")
      → direct LLM call (no streaming, no finish_turn)
      → parse reply text + emotion tag
      → rpa_sender sends reply to WeChat
      → save_contact_round(contact, msg, reply, shard_name=_ACTIVE_SHARD)

  NOTE: memory_logs.json is NEVER written for non-owner contacts. Only
  their conversation.json (max 10 rounds) is updated. This is enforced by
  calling prepare_turn + direct LLM instead of get_reply + finish_turn.

MAX_ROUNDS = 10 (hardcoded in contact_memory.py, not in config.json).
The file persists on disk permanently until manually deleted.


────────────────────────────────────────────────────────────────────────────────
DEBUG / CALIBRATION TOOLS
────────────────────────────────────────────────────────────────────────────────
These are standalone scripts. They do NOT run as part of the live pipeline.
Run them when you need to verify or recalibrate the contact panel region.

debug_overlay.py
  Shows a BLUE semi-transparent box at the hardcoded REGION coordinates.
  Note: coordinates are HARDCODED in the file, NOT read from config.json.
  If you change contact_panel_region in config.json, update this file too
  if you want it to reflect the new region.
  Click or press ESC to close.
  Use this to visually confirm the panel region covers the contact list.

debug_dot_location.py
  Takes a live snapshot of contact_panel_region, runs the full HSV + blob
  detection pipeline (same logic as dot_watcher.py), draws green circles
  on each detected dot with its area label, saves to debug_dot_location.png.
  Prints blob details to console.
  Use this to:
    - Verify red dot detection is working
    - Check what area values real dots produce (to tune min_dot_pixels)
    - Debug why a dot is or isn't being detected
  Requires: mss, cv2, numpy (run in ivy_3 env)
  Output image is gitignored (regenerated on each run).


────────────────────────────────────────────────────────────────────────────────
RACE CONDITION HANDLING (important design context)
────────────────────────────────────────────────────────────────────────────────
Two race conditions are defended against. Understanding them helps when
debugging unexpected navigation behaviour.

RACE 1 — List re-ordering between detection and click:
  Timeline: dot_watcher writes signal at T (coords stored).
            New message arrives from muted group at T+2s.
            Muted group floats to top of list, pushing target contact down.
            _nav_bg_checker fires at T+3s, reads stored coords.
            Stored coords now point at the muted group row → WRONG CONTACT.
  Fix: _fresh_top_dot() re-scans live just before clicking. Muted groups
       have no qualifying red dot (below min_dot_pixels threshold), so the
       fresh scan correctly finds the target contact at its new y position.

RACE 2 — Navigator jumping while a shard is mid-response:
  Timeline: Contact sends message → watcher detects → active shard generates reply.
            While rpa_sender is typing, another contact's red dot fires.
            Navigator clicks new contact → chat window switches.
            rpa_sender finishes typing → Enter → reply goes to wrong contact.
  Fix: _vision_responding flag in webui_public/app.py. Set True when message
       processing starts, cleared in a finally block after RPA send.
       _nav_bg_checker skips the jump entirely if _vision_responding is True.
       The finally block guarantees the flag always clears even if an
       exception occurs mid-response.

TIMING MATH (for debugging):
  dot_watcher scan interval:    2.0s
  Two-frame stability check:    requires 2 consecutive scans = minimum ~2s
                                after dot appears before signal is written
  _nav_bg_checker poll:         every 3.0s
  Total minimum latency:        ~5s from dot appearance to nav jump
  _ivy_responding window:       from "message consumed" to "RPA send done"
                                typically 3-8s depending on LLM response time


────────────────────────────────────────────────────────────────────────────────
KNOWN ISSUES AND GOTCHAS
────────────────────────────────────────────────────────────────────────────────

1. LAZY IMPORTS IN nav_controller.py
   mss, cv2, numpy are imported inside _fresh_top_dot() only. pyautogui is
   imported inside jump_to_contact() only.
   This is intentional — app.py (Flask, base conda env) imports this module
   directly, and the base env may not have these packages installed.
   Module-level imports would crash on import and break all navigation.
   If you add new cv2/mss/numpy/pyautogui code to this file, keep it
   inside the function scope or guard with try/except.

2. FRESH SCAN FALLS BACK TO STORED COORDINATES
   If _fresh_top_dot() fails (import error in base env, mss not available,
   etc.) it returns None and run_once_from_signal() falls back to stored
   coordinates. Navigation still works but WITHOUT race-condition protection.
   Check logs for "[Nav] 实时红点扫描失败" to detect this situation.
   Installing mss/cv2/numpy in the base env eliminates this fallback.

3. debug_overlay.py HAS HARDCODED COORDINATES
   Unlike all other nav files, debug_overlay.py does NOT read from config.json.
   The REGION dict is hardcoded at the top of the file. If contact_panel_region
   changes in config.json, update debug_overlay.py manually.

4. TWO-FRAME STABILITY VS RESPONSIVENESS
   The two-frame stability check adds a ~2s delay before nav fires.
   This is intentional (filters RPA flash artifacts) but means there's always
   at least one full scan_interval delay after a new dot appears.
   If nav feels slow to respond, do NOT remove the stability check — it will
   cause false triggers on every RPA send.

5. min_dot_pixels TUNING
   300px is calibrated for the current screen resolution and WeChat version.
   If running on a different monitor (different DPI/scaling) the dot sizes
   will be different. Run debug_dot_location.py to see actual pixel areas
   and adjust min_dot_pixels in config.json accordingly.
   Rule of thumb: set it halfway between the muted dot size and badge size.

6. CONTACT NAME SANITISATION
   contact_memory.py sanitises the name by replacing / \ : with _.
   If two contacts have names that differ only by these characters, they
   will share the same conversation.json file. Unlikely in practice but
   worth knowing.

7. MAX_ROUNDS = 10 IS HARDCODED
   The contact history sliding window size is hardcoded in contact_memory.py
   (not in config.json). Change it there if needed.

8. MUTED GROUP CHAT SCENARIO
   A muted group chat receiving a message has no numbered red dot (area < 300)
   but DOES float to the top of the contact list. This caused the original
   race condition bug (nav clicked the muted group instead of the real target).
   The fresh scan fix handles this correctly because muted dots are below
   min_dot_pixels and won't be returned by _find_red_dots.
   If you lower min_dot_pixels below ~183, muted dots will be detected and
   this protection breaks.

================================================================================
