================================================================================
  webui_public/ — README FOR AI AGENTS
  The Flask web UI for amber3000 (multi-shard chat, voice/call, pet, plaza).
  Last updated: 2026-07 (blueprint refactor COMPLETE — step 5 done: daemons/ package.
                + authenticated QQ normal/super access controls and request console.
                app.py is a thin ~180-line entry: create_app() + start_runtime() only.)
================================================================================

PURPOSE
  Everything the browser talks to. Serves the multi-shard chat UI, the mobile
  /call voice page, the /pet pendant page, the /plaza feed, and all /api/* routes.
  Shard-agnostic: routes go through core/registry.get_session(); the active
  shard's own client/model/temperature drive each LLM call.

  Run: python webui_public/app.py   (from project root)   — or via run.bat.

────────────────────────────────────────────────────────────────────────────────
REFACTOR COMPLETE (2026-07)
────────────────────────────────────────────────────────────────────────────────
app.py grew to ~2,000 lines (a "god file"). It was split into small,
single-purpose modules WITHOUT changing behavior. Final layout:

  app.py            thin entry: create_app() factory (builds app + registers
                    blueprints, side-effect-free) + start_runtime() (daemons/MCP/
                    warm) + __main__ app.run. Import-safe since 4i.               [4i DONE]
  state.py          shared runtime state: _ACTIVE_SHARD, locks, COMPANION_STATE,
                    log queue, call/waiting/vision/listen/MCP/plaza state      [DONE, step 3]
  config.py         static paths + auth/server constants (BASE_DIR, EMOTIONS_DIR,
                    WeChat skill paths, PASSCODE, SECRET_KEY, PORT)             [DONE, step 4a]
  shard_web.py      shard read layer: emotion parsing, active-session accessor,
                    shard roster, theme/tagline reads, amber/memory gauge math  [DONE, step 4b]
  call_system.py    [CALL] orchestration: waiting-for-pickup retries + timed
                    opener (used by chat/agent routes + schedule daemon)        [DONE, step 4d]
  chat_context.py   turn-context injectors (relationships/schedule/plaza/pet)   [DONE, step 4d]
  turn_effects.py   post-reply tag side-effects (CALL/POST/SCHEDULE/DEVICE_SWITCH)
                    extracted from routes/chat.py                          [DONE, 2026-07 cleanup]
  secrets_util.py   load_secrets() — reads project-root secrets.json               [DONE, step 1]
  auth.py           _require_auth() — the /login session gate for protected pages   [DONE, step 4e]
  system_control.py vision/listen/mcp start-stop ENGINES (shared by routes+daemon)  [DONE, step 4h]
  services/         external-integration adapters (called BY routes)               [DONE, step 2]
  routes/           Flask blueprints, one file per concern (13: assets/companion/
                    chat/agent/tts/stt/call/pet/plaza/system/schedule/qq/pages).
                    app.py holds ZERO @app.route.                              [DONE, step 4c–4h]
  daemons/          background loops (vision poller + nav checker, plaza heartbeat,
                    schedule firing, QQ listener). start_all() spins them up.   [DONE, step 5]
  templates/        Jinja HTML pages
  static/           css / js assets

  Discipline: update THIS file at the end of every refactor step. Each subfolder
  gets a section below listing its files (one line each) as it is created.

────────────────────────────────────────────────────────────────────────────────
CURRENT FILES
────────────────────────────────────────────────────────────────────────────────

TOP LEVEL
  app.py            The thin (~180-line) entry point. Holds NO routes and NO daemon
                    bodies — just the _StdoutTee log capture and TWO functions:
                      • create_app()   → builds the Flask app + registers all 13
                                         blueprints. Pure/side-effect-free: NO daemons,
                                         NO MCP, NO network. Safe to call in a test.
                      • start_runtime()→ the boot side-effects (ensure_* files, warm
                                         Ivy, fill COMPANION_STATE, load plaza-auto flag,
                                         daemons.start_all(), load MCP). Call ONCE.
                    __main__ = start_runtime() then create_app().run(). Plain `import
                    app` boots NOTHING (import-safe). Routes live in routes/*.py; the
                    background loops in daemons/; control engines in system_control.py;
                    external adapters in services/; shared state in state.py; the shard
                    read layer in shard_web.py.
  state.py          The ONE home for shared mutable state (globals + locks) so
                    future route/daemon modules can touch it WITHOUT importing
                    app.py (which would be circular). Two access rules:
                    (1) import-only objects — locks, Events, queues, and dicts/
                        lists only mutated in place (COMPANION_STATE, the pending
                        dicts, feeds) — used by name: `from state import X`.
                    (2) REASSIGNED scalars — flags/counters that get rebound
                        (_ACTIVE_SHARD, the vision/listen flags, waiting counters,
                        _PLAZA_AUTO) — MUST go through the module: `state._X`,
                        else a plain import freezes a stale copy. app.py fills the
                        startup-computed values (COMPANION_STATE, _PLAZA_AUTO) at
                        boot so state.py imports nothing from app/core.
  config.py         Static paths + constants (BASE_DIR, PROJECT_ROOT, EMOTIONS_DIR,
                    the WeChat skill paths, PASSCODE, SECRET_KEY, PORT). PASSCODE +
                    SECRET_KEY read from secrets.json "web" section (2026-07 secrets
                    hardening; bootable fallbacks: passcode "amber" + random session
                    key, both with printed warnings). Imports only os + secrets_util —
                    no app/core/state — so blueprints can import paths without a
                    circular dependency. First foundation stone of the routes/ move.
  shard_web.py      The shard read layer routes lean on. Emotion tag parsing
                    (_parse_reply / _emotion_to_file + _EMOTION_RE / _VALID_EMOTIONS),
                    the active-session accessor (_get_active_session), per-shard
                    memory paths, agent-identity config (_agent_config_for), the
                    amber/memory gauge math (_calc_amber_pct / _memory_count_for …),
                    per-shard theme/tagline reads, and the sidebar shard roster
                    (_build_shard_roster). All read-only/pure; imports foundations
                    (state/config/ivy_core/core.registry) only — never app.py. Rebound
                    state (active shard) is reached as state._ACTIVE_SHARD. app.py keeps
                    the startup side-effects (session warmup, COMPANION_STATE fill).
  call_system.py    [CALL] waiting + timer orchestration. _start_waiting_state /
                    _clear_waiting_state / _waiting_retry_thread (the 5× nag loop) +
                    _call_timer_thread ([CALL_IN:N] delayed opener) +
                    _pick_waiting_script. Imports foundations only (state/config/
                    shard_web/core.tag_parsing/services.bark). Used by the chat +
                    agent blueprints AND the schedule daemon (_fire_schedule_reminder).
  chat_context.py   Ambient system-message builders spliced into a chat turn
                    (writes no memory): _shard_relationships_msg, _schedule_view_msg,
                    _schedule_write_capability (Ivy only), _plaza_chat_context (POST
                    capability + recent feed), _device_switch_capability (pet),
                    _CALL_MODE_BREVITY. Used by the chat blueprint.
                    PLAZA deterministic read (anti-confabulation): the exact magic
                    word PLAZA in a user message short-circuits the LLM entirely —
                    the chat route streams _plaza_read_render() (server-formatted
                    feed, verbatim, newest-first) and logs _plaza_read_memory_note()
                    (one compact line/post) so the shard REMEMBERS the read without
                    dumping the whole feed into memory_logs. The route also emits a
                    no_tts flag on this reply (leading SSE event + done) so the UI
                    stays silent — a 10-post dump would burst Fish TTS past its
                    concurrency cap (429) and reading a feed aloud is awkward.
  memory_context.py Memory v2 recall injector (Stage 6) — the ONLY chat-side file that
                    may touch Memory v2 (guard test: tests/test_memory_v2_amber.py).
                    _memory_recall_msg(shard, message, source) → a system message with
                    the few stored memories relevant to this message, or None; spliced
                    in by routes/chat.py with the other injectors. Web TEXT chat only
                    (source ""): /call, /pet, QQ, WeChat get nothing. Read-only, never
                    blocks (background model load + 2 s deadline), never raises. Off by
                    default: `python -m core.memory_v2 enable` + `chat-recall shadow|on`.
                    warm_up_memory() is called once from app.start_runtime(). All rules
                    live in core/memory_v2/chat_recall.py.
  turn_effects.py   Post-reply tag SIDE-EFFECTS (extracted from routes/chat.py,
                    2026-07 cleanup). apply_call_tags ([CALL]/[CALL_IN] → Bark +
                    waiting state / timer thread), apply_post_tag ([POST] → plaza,
                    inherits the reply's emotion), apply_schedule_tags (Ivy-only
                    [SCHEDULE]/[SCHEDULE_DEL] writes), apply_device_switch (pet-only
                    pendant re-bind, called AFTER finish_turn). Each scans with the
                    pure parsers in core/tag_parsing, fires the effect, and returns
                    reply_text with the tag stripped. The chat route calls them in
                    the same order the monolith always used.
  secrets_util.py   load_secrets() → dict from ../secrets.json (or {} on error).
  auth.py           _require_auth() → a redirect to /login (preserving ?next=) when
                    the session isn't authenticated, else None. Shared by every
                    page blueprint (/, /call, /pet, /plaza). Redirects to
                    url_for("pages.login") — the login endpoint lives in routes/pages.py.
  system_control.py Vision / Listen (PULSE) / MCP start-stop ENGINES — the "control"
                    layer mirroring call_system.py. _push_vision_feed, _start/_stop_
                    vision_web (spawns the OCR + red-dot nav subprocesses),
                    _start/_stop_listen_web (mic → STT thread), _init_mcp (loads
                    mcp_servers.json into the agent_tools registry). Foundations only
                    (state/config/shard_web/services.stt/core) — never app.py. Driven
                    by BOTH routes/system.py (button presses) AND the vision file-poller
                    daemon in daemons/vision.py.
  README.txt        Owner's one-line creative note (not technical).
  readme_for_ai.txt THIS FILE — the living map of webui_public/.

templates/          (Jinja HTML, served by routes in app.py)
  index.html        Main multi-shard chat UI: big portrait, mood bars (AMB/MEM/CNF),
                    shard roster (WeChat-style cards), quick-access buttons
                    (CODE/LISTEN/VISION/SKILLS/QQ), plaza + pet entry cards; QQ
                    console (access editor + request inbox include).
  partials/qq_events.html  Isolated pending-request card container in the QQ modal.
  call.html         Mobile voice-call UI (/call): MediaRecorder→STT, TTS playback,
                    chat log (localStorage), incoming-call 接听 button.
  pet.html          AMBER PET pendant UI (/pet): pixel faces + voice loop + device
                    bind ([DEVICE_SWITCH] handoff).
  plaza.html        Shard Plaza (碎片广场): amber Moments-style shard feed.
  login.html        Passcode login page (protects / and /call).

static/
  css/style.css     Global styles + CSS-variable theme system (per-shard palettes).
  css/qq_events.css Quarantined QQ request badge/card/action styles.
  js/                The old monolithic chat.js was split into 5 core files (2026-07
                    cleanup), plus isolated qq_events.js. Plain <script> tags — ORDER MATTERS
                    (globals + the window.Amber namespace shared across files;
                    full map at the top of chat_main.js):
    theme.js        1st — DOM refs (input/send/messages), identity getters,
                    helpers (nowTime/escapeHTML/renderText), applyShardTheme().
    tts_player.js   2nd — Amber.createTTSSession(): per-reply sentence-boundary
                    TTS queue (max 3 parallel, strictly ordered playback) +
                    Amber.speakOnce() one-shots.
    chat_stream.js  3rd — message bubbles (user/agent/system), sendMessage()
                    (the /api/chat SSE stream), farewell surfacing.
    task_mode.js    4th — Amber.runAgentTask() (/api/task SSE progress feed) +
                    the confirm-gate UI (允许/拒绝), Amber.agentMode flag.
    chat_main.js    5th — wiring + init: input events, clock, companion-state
                    polling, log/vision/LISTEN feeds, the quick-access buttons
                    (VISION/LISTEN/CODE/SKILLS/QQ), shard switching. QQ button
                    loads/saves authenticated /api/qq/access (normal + super lists);
                    account metadata is never returned to the browser.
    qq_events.js    QQ request-inbox polling, unread badge, safe DOM cards, and
                    owner Accept/Reject calls. Independent of chat_main.js.
  js/pet_faces.js   Pendant face renderer: 32×32 vector faces + idle animations.

────────────────────────────────────────────────────────────────────────────────
SUBFOLDER DETAIL (filled in as the refactor creates each folder)
────────────────────────────────────────────────────────────────────────────────

services/   External-integration adapters — each wraps ONE third-party capability
            that routes call into. Pure helpers (no Flask, no app globals); they
            read keys via secrets_util.load_secrets(). Extracted from app.py in
            step 2; app.py imports the same private names it used before, so
            behavior is unchanged.
  __init__.py     Package marker + folder overview.
  tts.py          Fish Audio text-to-speech. _FISH_VOICES (per-shard voice IDs) +
                  _stream_fish_audio() (MP3 chunk generator). Used by /api/tts and
                  lazily reused by core/im/qq_voice.py for LLM-selected QQ voice.
  stt.py          Speech-to-text. _iflytek_config() (reads 讯飞 keys),
                  _transcode_to_pcm16k() (ffmpeg → PCM s16le/16k/mono),
                  _iflytek_transcribe() (→ core/iflytek_stt.py), and the lazy
                  faster-whisper fallback _get_stt_model(). Used by /api/stt AND
                  the LISTEN wiring in system_control.py.
  bark.py         Bark push notifications. _bark_call() → owner's iPhone; tap opens
                  /call (TUNNEL_URL if set, else localhost). Used by [CALL] tags,
                  the waiting-for-pickup retries, and the scheduler.

routes/     Flask blueprints, one file per concern. Each defines `bp = Blueprint(...)`
            and imports its deps from config/state/shard_web/services (never app.py).
            app.py imports each `bp` at module level; create_app() (step 4i) does the
            app.register_blueprint() calls. Same URL paths as before — only endpoint
            names gain a "<bp>." prefix (e.g. pages.login), which _require_auth + any
            url_for callers already account for.
  __init__.py     Package marker + blueprint index.
  assets.py       Blueprint "assets" — static-ish serving, no business logic:
                  GET /ping, /ivy/emotion/<f>, /shard-portrait/<shard>/<f>,
                  /api/logs, /api/farewell.
  companion.py    Blueprint "companion" — small JSON endpoints the sidebar/chat
                  panel poll: GET/POST /api/companion/state, GET/POST /api/sessions,
                  GET /api/chat-history, POST /api/switch-shard (activate a shard +
                  refresh the amber/memory gauges; added step 4h).
  chat.py         Blueprint "chat" — POST /api/chat, the token-by-token SSE reply:
                  lock → prepare_turn → stream → gauges → finish_turn → done event.
                  The heart of the system; pulls injectors from chat_context, tag
                  side-effects (CALL/POST/SCHEDULE/DEVICE_SWITCH) from turn_effects,
                  and gauge math (_bump_confusion/_link_from_latency) from shard_web.
                  Also mirrors each reply's [EMOTION] tag onto the physical pet
                  body via core/pet_body.mirror_reply (fire-and-forget, one line).
  agent.py        Blueprint "agent" — POST /api/task (agent-loop SSE events + the
                  confirm gate) and POST /api/task/approve (owner's 允许/拒绝 verdict).
  tts.py          Blueprint "tts" — POST /api/tts, routes text through Fish Audio
                  (services/tts.py) and streams audio/mpeg back.
  stt.py          Blueprint "stt" — POST /api/stt, saves the upload to a temp file
                  then hands off to services/stt.py (讯飞 primary, whisper fallback).
  call.py         Blueprint "call" — the mobile voice page + its glue:
                  GET /call (auth-gated), GET /api/call-reason (fetch+clear the
                  pending opener on load), GET/POST /api/call-notify (manual Bark test).
  pet.py          Blueprint "pet" — the AMBER PET pendant: GET /pet (auth-gated,
                  bound to _DEVICE_SHARD via core/device.py, NOT the sidebar shard)
                  and GET /api/device (the persisted bind). The live voice loop
                  reuses the stt/chat/tts blueprints (source:"pet").
  plaza.py        Blueprint "plaza" — the Shard Plaza feed: GET /plaza (auth-gated),
                  GET /api/plaza/feed, POST /api/plaza/spark, POST /api/plaza/post,
                  GET/POST /api/plaza/auto. Storage=core/plaza.py, generation=
                  core/plaza_minds.py. Holds _plaza_set_auto (flips state._PLAZA_AUTO);
                  the heartbeat DAEMON that WATCHES that flag is daemons/plaza.py.
  system.py       Blueprint "system" — the skill toggles/feeds: GET /api/vision/feed,
                  POST /api/vision/toggle, POST /api/listen/toggle, GET /api/listen/feed,
                  GET /api/mcp/status, POST /api/mcp/reload. Thin — the actual start/stop
                  engines live in system_control.py (shared with the vision poller daemon).
  schedule.py     Blueprint "schedule" — GET /api/schedule, POST /api/schedule/add,
                  POST /api/schedule/remove. Thin wrappers over core/schedule.py; the
                  FIRING daemon (schedule_loop + _fire_schedule_reminder, which CALLs
                  十分 in Ivy's voice) lives in daemons/schedule.py.
  qq.py           Blueprint "qq" — authenticated GET/POST /api/qq/access (normal
                  whitelist/blacklist + super users/groups; owner immutable and
                  account metadata never returned). Driven by QUICK ACCESS → QQ.
                  Unauthenticated calls return JSON 401 (not a login redirect).
                  GET fields: enabled, whitelist, blacklist, super_users,
                  super_groups. POST accepts those four lists, rejects owner/list
                  overlaps, and delegates atomic persistence to core/im/qq_config.py.
  qq_events.py    Blueprint "qq_events" — authenticated GET /api/qq/events +
                  POST /api/qq/events/<id>/decision. Never exposes NapCat request flags.
  pages.py        Blueprint "pages" — the human-facing HTML entry pages: GET/POST /login
                  (PASSCODE gate), GET /logout, GET / (the auth-gated main chat UI with
                  the shard roster/theme/gauges). Endpoint names: pages.login etc.

daemons/    Background threads — one module per concern, all started by start_all()
            (called once by app.start_runtime()). Each imports its deps from the
            foundations (state/config/shard_web/system_control/call_system/core/
            services) — NEVER from app.py, so the dependency arrow is one-way
            (app → daemons → foundations). Nothing runs on import; start_all() is
            the only thing that spins up threads.
  __init__.py     Package marker + start_all() — launches all 5 daemon threads
                  (daemon=True). The single place threads are created.
  vision.py       vision_file_poller() (polls latest_message.json, routes each WeChat
                  message to the active shard via get_reply / prepare_turn, replies
                  over RPA, persists non-owner contact memory) + nav_bg_checker()
                  (every 3s, jumps to a red-dot contact). Drives system_control's
                  vision engines; lazy-imports the WeChat skill modules.
  plaza.py        plaza_scheduler_loop() — the autonomous heartbeat (P3a): when
                  state._PLAZA_AUTO is on, roll 1min–4h, wait it out (responsive to
                  toggle-off), spark() one plaza thread, re-roll. IN-MEMORY timer.
  schedule.py     schedule_loop() (wake every 30s, fire due items) + _fire_schedule_
                  reminder() (Ivy's voice → Bark CALL + the 5× waiting-for-pickup nag).
                  Ivy is the caller even when another shard is active.
  qq.py           run_qq_listener() — NapCat WebSocket → core/im/qq_handler (Ivy QQ
                  message/notice bridge) plus optional core/im/qq_event_service request
                  inbox. The listener starts qq_pokes' internal once-per-idle-episode
                  owner initiative thread; the policy/action code remains in core/im/.
                  Message arrivals are observed before worker dispatch so core/im/
                  qq_activity.py can detect private bursts and busy-group ambiguity
                  for situational quotes; native reactions remain in the core adapter.
                  A broken/disabled inbox does not stop message chat. Started at boot;
                  run.bat also auto-starts NapCat before Flask.

QQ PRIVACY UI CONTRACT
  The QQ modal is owner administration, not public metadata. chat_main.js loads/saves
  the four editable access lists only after the main page's login session exists.
  It displays enabled/disabled status but never receives owner_qq, bot_qq, transport
  URLs, tokens, or shard-private configuration. "超级用户" grants privileged private
  memory; "超级群" is only one half of group authorization — the sender must also be
  a super user (the immutable owner counts as trusted sender). Missing either half
  uses the public group prompt.
  Prompt construction itself is core-layer code, not a Flask concern:
  core/im/qq_external_prompt.py. Full threat model:
  docs/design/qq_privacy_boundary.md.

────────────────────────────────────────────────────────────────────────────────
GOTCHAS (see root CLAUDE.md for the full list)
────────────────────────────────────────────────────────────────────────────────
  • app.py is IMPORT-SAFE: plain `import app` starts NO daemons and loads NO MCP
    (that all lives in start_runtime(), called only under __main__). Tests can
    `from app import create_app; c = create_app().test_client()` freely. Only the
    real launch (python webui_public/app.py) runs start_runtime() → daemons.start_all().
  • daemons/ NEVER imports app.py (would be circular). If you add a daemon, put its
    loop in a daemons/*.py module, import its foundations, and add it to start_all().
  • state.py access rule: rebound scalars (_ACTIVE_SHARD, vision/listen flags,
    waiting counters, _PLAZA_AUTO) MUST be read/written as state._X. A bare
    `from state import _ACTIVE_SHARD` captures a stale value after a rebind.
  • Zombie Flask on port 5000 → mysterious 404s. Kill the old PID before a fresh
    run.bat (or just close the CMD window instead of Ctrl+C).
  • Always verify app.py's LAST line is the real app.run(...) after editing — the
    file has a history of tool-truncation at the tail.
================================================================================
