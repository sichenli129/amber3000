================================================================================
  AMBER3000 / core/ — README FOR AI AGENTS
  Last updated: 2026-07 (agent/plaza/scheduler + quarantined im/ QQ privacy,
                pet_body.py, and mcp_sse.py adapters)
  Purpose: Explain what each file in this folder does and how they fit together.
================================================================================

────────────────────────────────────────────────────────────────────────────────
WHAT IS core/ ?
────────────────────────────────────────────────────────────────────────────────
core/ is the GENERIC SHARD INFRASTRUCTURE for amber3000.

It holds the code that:
  • Routes a chat request to the correct shard (the "receptionist")
  • Powers any shard that isn't Ivy (Ivy has her own custom stack)
  • Implements crystallization (memory compression) for any shard
  • Provides the emotion palette canonical definition

Ivy's stack (shards/Ivy/ivy_core.py + utils.py + speaker.py) DOES NOT import
from this folder. Generic shards (Nomi, and any future shard #2+) get all
their behavior from here.

The web UI (webui_public/app.py) imports from core.registry to route to
whichever shard is currently active.


────────────────────────────────────────────────────────────────────────────────
FILES IN THIS FOLDER
────────────────────────────────────────────────────────────────────────────────

__init__.py
  Empty. Makes core/ importable as a Python package
  (so you can write `from core.registry import get_session`).

registry.py                   ── THE DISPATCHER ──
  Public API:
    get_session(shard_name, owner_name="") -> SessionLike
        Returns a cached Session for the named shard.
        - "Ivy"  → instantiates shards/Ivy/speaker.py's Session class
                   (sys.path.insert side-effect for Ivy's bare imports)
        - other  → instantiates GenericShardSession(shard_name)
        First call builds, subsequent calls return same cached instance.
        Raises FileNotFoundError if shards/<name>/ doesn't exist.

    list_shards() -> list[str]
        Returns sorted names of all shard folders under shards/
        (excluding folders starting with "_").

    clear_cache() -> None
        Drop all cached sessions. Mainly for tests / hot reloads.

  Internal:
    _SESSIONS: dict — module-level cache, lives for process lifetime.
    _build_ivy_session(owner_name) — adds shards/Ivy/ to sys.path (Ivy's
      bare imports require this), then lazy-imports Session from speaker.
    Lazy imports throughout — Ivy's heavy startup doesn't happen unless
    someone actually asks for Ivy, same for the generic engine.


shard_session.py              ── THE GENERIC SHARD ENGINE ──
  Defines the GenericShardSession class that powers Nomi and any future
  non-Ivy shard. The bulk of the generic infrastructure.

  Constants at the top:
    (API key: core/llm_keys.load_deepseek_key() — env → secrets.json, no
     hardcoded fallback since the 2026-07 secrets hardening)
    _DEEPSEEK_BASE_URL           "https://api.deepseek.com"
    _DEEPSEEK_DEFAULT_MODEL      "deepseek-v4-flash"  (generic shards only; Ivy's own
                                 stack defaults to deepseek-v4-pro — see ivy_core.py)
    MANUAL_TRIGGER_KEYWORDS      ["存入琥珀"]  ← add more here as needed
    CHAT_HISTORY_WINDOW          20  (turns of context sent to LLM)
    WARMSTART_TURNS              10  (turns pre-loaded from log on init)
    AMBER_ESSENTIALS_TAIL        5   (recent diary lines injected)
    TIMEZONE_NAME                "Asia/Shanghai" (cosmetic, log schema field)
    EMOTION_PALETTE              16-tuple of valid emotion names. Single
                                 source of truth — every generic shard
                                 emits one of these. Matches Ivy's set.
    _EMOTION_PALETTE_SET         frozenset for O(1) validation.

  GenericShardSession constructor responsibilities:
    1. Validates shards/<name>/ exists
    2. Reads persona.txt, core_rules.txt, diary_prompt.txt (all optional)
    3. Builds an INDEPENDENT DeepSeek client (not shared with Ivy)
    4. Sets up memory paths under shards/<name>/memories/
    5. Calls _ensure_memories_layout() — creates missing files / folders
    6. Initializes turn_count from log file (persists across restarts)
    7. Initializes watermark from crystal_state.json (persists too)
    8. Pre-loads last WARMSTART_TURNS turns into self._history

  Key methods:
    get_reply(user_input)              CLI path. Non-streaming. Returns
                                       (clean_text, emotion, diary_triggered).

    prepare_turn(user_input, **kwargs) Web UI path. Returns a dict containing:
                                         messages       — full LLM messages list
                                         client         — self.client (DeepSeek)
                                         model          — self.model
                                         temperature    — 0.9
                                         user_sent_at   — datetime stamp
                                         is_owner       — True
                                         matched_kw     — manual trigger keyword
                                                          if user_input had one
                                       Web UI uses turn['client'] / ['model'] /
                                       ['temperature'] for the streaming call.

    finish_turn(user_message, full_text, *,
                user_sent_at, reply_done_at, is_owner=True, matched_kw="",
                **_ignored)            Called after stream completes. Persists
                                       turn to history + memory_logs, fires
                                       crystallization if needed. The **_ignored
                                       swallows any extra kwargs the web UI
                                       might pass for shard-specific extensions.

    crystallize_diary()                Public: force diary crystallization.
                                       Advances watermark.

    crystallize_structured()           Public: force structured crystallization.
                                       Does NOT advance watermark (paired with
                                       diary in the auto cycle).

    _build_system_prompt(system_note)  Assembles the system message content.
                                       Layers: persona + core_rules + amber
                                       essentials + amber rules + emotion
                                       instruction (full palette listed) +
                                       optional system note.

    _log_turn(...)                     Append to memory_logs.json (with safe
                                       locking). Auto-archives at 1000 rounds.

    _spawn_crystallization(label)      Snapshots unsealed turns, advances
                                       watermark IMMEDIATELY, fires two daemon
                                       threads (diary + structured), and ROLLS
                                       BACK the watermark if either thread
                                       fails (so turns retry next time).

    _load_warmstart_history(n)         Reads last n entries from memory_logs.json
                                       and converts to [{role, content}, ...].

    _detect_manual_trigger(text)       Returns matched keyword or "".

    _build_turn_messages(user_input)   Helper shared by get_reply and prepare_turn
                                       so manual-trigger detection + system-note
                                       injection lives in one place.

    _persist_and_maybe_crystallize(...) Shared post-turn bookkeeping. Called from
                                       both get_reply and finish_turn.

  Module-level helpers:
    _build_deepseek_client()           Reads env vars, builds OpenAI() pointed
                                       at api.deepseek.com.
    _strip_emotion(text)               Returns (clean_text, emotion_name).
                                       Validates against EMOTION_PALETTE,
                                       falls back to "neutral" on miss.
    _build_emotion_instruction()       Builds the per-turn instruction string
                                       listing ALL 16 palette names.

  Contract exposed to outside callers (registry, cli.py, app.py):
    session.get_reply(user_input) -> (clean_text, emotion, diary_triggered)
    session.prepare_turn(user_input, **kwargs) -> dict
    session.finish_turn(user_message, full_text, **kwargs) -> bool
    session.crystallize_diary() -> bool
    session.crystallize_structured() -> bool


crystallization.py            ── PURE FUNCTIONS, NO SHARD STATE ──
  All actual memory-compression LLM calls live here. Functions take every
  dependency as a parameter (client, model, file_lock, paths, etc.) so they
  have NO knowledge of which shard is calling them. Same code serves Nomi
  today and any future shard tomorrow.

  Constants:
    CRYSTALLIZE_INTERVAL = 50    (turns between auto crystallization)
    MEMORY_MAX_ROUNDS    = 1000  (memory_logs.json archive threshold)
    AMBER_MAX_LINES      = 500   (amber.txt archive threshold)
    RECENT_TURNS_WINDOW  = 100   (max turns sent in one LLM call)

  Public functions:
    build_default_diary_prompt(shard_name, persona, core_rules) -> str
        Fallback template when shards/<name>/diary_prompt.txt is missing
        or empty. Builds a generic "you are <name>, write a diary in your
        voice" instruction using the shard's persona + rules.

    crystallize_diary(*, shard_name, diary_prompt_text, recent_turns,
                      output_path, file_lock, client, model, resin_dir="")
                      -> bool
        LLM call → diary paragraph → append to output_path (amber_memory.txt).
        Loads style samples from resin_dir if it exists.
        temperature = 0.85.

    crystallize_structured(*, shard_name, recent_turns, output_path,
                           file_lock, client, model) -> bool
        LLM call → bullet-point facts → append to output_path (amber.txt)
        with a "# 更新批次：<timestamp>" header.
        Mostly persona-agnostic. temperature = 0.3.

    archive_memory_logs(*, shard_name, memory_log_path, stories_dir,
                        file_lock) -> bool
        Move memory_logs.json → memory_stories/memory_story_<ts>.json,
        reset active log to []. Called when count hits MEMORY_MAX_ROUNDS.

    archive_amber_overflow(*, shard_name, amber_path, archive_dir, file_lock,
                           client, model, max_lines=500) -> bool
        When amber.txt exceeds max_lines:
          1. LLM picks the SINGLE most precious line (temperature 0.4)
          2. Full file moved to archive_dir/amber_<ts>.txt
          3. amber.txt reset to just that one precious line

  Internal helpers:
    _format_recent_turns_block(turns) — JSON-stringify turns for prompt.
    _load_style_samples_text(resin_dir) — reads resin/*.txt or returns "".


agent_tools.py / agent_loop.py / mcp_client.py   ── AGENT LAYER (added 2026-06) ──
  The LLM-in-a-loop agent: tool registry + agent_workspace jail + confirm-gate
  (agent_tools), run_task() the loop (agent_loop), and the MCP client (mcp_client).
  Shard-agnostic — borrows any shard's brain via prepare_turn, writes ONE clean turn.
  Full detail: root readme_for_ai.txt + CLAUDE.md (AGENT LAYER section).

plaza.py / plaza_minds.py            ── SHARD PLAZA (added 2026-06) ──
  plaza.py = STORAGE (shared_state/plaza/feed.json ledger — posts/comments/likes;
  NO LLM). plaza_minds.py = GENERATION (make_post / make_comment / spark; borrows
  each shard's brain via prepare_turn, writes NO memory; injects the shard's
  relationships.txt + recent feed). Roster = persona.txt shards minus
  PLAZA_SKIP={"Yadon"}. Full detail: root readme_for_ai.txt (SHARD PLAZA) +
  docs/design/plaza_v1_design.md.

schedule.py                          ── IVY'S SCHEDULER (added 2026-06) ──
  Storage + due-logic for shared_state/schedule.json (daily / weekly / once). Uses
  the machine's LOCAL wall clock (never pin a timezone). One-time items deleted after
  firing; recurring persist with a same-day re-fire guard. NO LLM / CALL here — the
  daemon + reminder CALL live in app.py. Full detail: root readme_for_ai.txt
  (IVY'S SCHEDULER) + docs/design/scheduler_v1_design.md.

tag_parsing.py                       ── PURE TAG PARSERS (extracted 2026-06) ──
  _scan_call_tags / _scan_post_tag / _scan_qq_voice_tag / _scan_qq_sticker_tag / _norm_time /
  _scan_schedule_tags — moved OUT of webui_public/app.py so they're unit-testable.
  Callers strip action tags before display; tests live in tests/test_tag_parsing.py.
  (Tests + the agent eval harness: tests/ and agent_eval/ — run with the conda base
  python; full detail in root readme_for_ai.txt → TESTING & EVALUATION.)

im/ (package)                        ── QQ BRIDGE (added 2026-07-12) ──
  Quarantined NapCat/OneBot adapter (like mcp_sse.py / pet_body.py). Ivy-only today.
  NOT imported by generic shard_session — wired from webui_public/daemons/qq.py only.
  Privacy dependency direction (do not reverse it):
    OneBot event → qq_policy authorization → qq_handler route →
    owner Session.prepare_turn/deliver/finish_turn OR qq_external_prompt isolated
    messages → OneBot send.
  A non-owner QQ path MUST NEVER call a shard's prepare_turn(), because Ivy's normal
  implementation contains Amber, recent owner chat, and private dynamic state.

  Module boundaries:
    qq_config.py       load secrets-backed transport config; atomically load/save
                       shared_state/qq_access.json (white/black/super users/groups);
                       storage-layer owner immutability
    qq_policy.py       pure id normalization, admission precedence, group mention
                       detection, and context_tier(); privileged group requires both
                       trusted sender and super group
    qq_external_prompt.py
                       the only non-owner prompt builder; reads public persona/facts,
                       isolated history, and (only when authorized) the current Amber
                       seam. It knows nothing about IvySession private prompt state.
    qq_contacts.py     per-user/per-group 10-round FIFO. New writes use
                       conversation_public_v1.json; legacy conversation.json is
                       deliberately ignored to prevent pre-boundary leak replay.
    qq_handler.py      orchestration only: authorize, select owner/public/privileged
                       route, call the runtime, persist isolated history, send.
    qq_activity.py     bounded process-local arrivals used for situational quotes;
                       stores no message text and writes no runtime memory
    qq_reactions.py    group-only native emoji candidates + stochastic/rolling gate
    qq_stickers.py     live curated JPG/GIF bank, filename-intent prompt, bounded
                       no-consecutive/max-5-in-10 selection; rescans every turn
    qq_pokes.py        owner-private poke directives/notices, compact micro-selection,
                       anti-spam policy, and once-per-idle-episode initiative
    onebot_client.py   localhost OneBot HTTP + reply/emoji/image/poke actions
    qq_listener.py     WebSocket receive/reconnect + message/notice dispatch and
                       pre-worker activity observation
    qq_voice.py        optional Fish MP3 → NapCat record adapter

  Public prompt assets live under shards/Ivy/:
    qq_public_persona.txt (public identity/style; never substitute persona.txt)
    qq_public_facts.txt   (owner-approved fact allowlist; comments ignored)
  Ivy speaker.py exposes get_llm_runtime() so the external path can reuse the same
  client/model/temperature without constructing Ivy's private prompt.

  qq_voice.py is an optional, fail-soft Fish→MP3→NapCat record adapter. Ivy selects
  emotionally strong replies with [QQ_VOICE]; disabled/errors/long replies fall back
  to text. Remove the module or set qq.voice_enabled=false to offline voice only.
  End-to-end Fish→MP3→NapCat→QQ voice is field-proven (2026-07-23). Remaining voice
  work is LLM threshold calibration: Ivy used voice for a reply the owner considered
  insufficiently emotional.
  Native reactions are GROUP-ONLY and fail-soft: private DMs never call NapCat's
  emoji-like action. In groups, only explicit heart/laughter/shock/crying signals
  become candidates, then a random gate and rolling limits avoid streaks. Quotes are
  automatic only for private bursts/reply segments or active-group ambiguity; quiet
  DMs and quiet direct @ replies stay unquoted. Quote v1 is text-only. Automated tests
  cover policy/payload decisions. The listener observes activity synchronously once
  and marks the worker event as already observed, preventing duplicate quote counts.
  Real group reaction and quote rendering are NOT yet field-proven (manual checklist:
  docs/testing/tier4_manual_test_plan.md).
  qq_stickers.py scans assets/qq_stickers/Ivy/inbox each turn. Names use
  <intent>_<number>.<ext>; additions need no manifest/restart. Ivy may nominate one
  [QQ_STICKER:intent], but the server strips it before owner memory/external history,
  rejects unknown/unsafe files, suppresses sticker+voice, sends text first, and
  enforces no consecutive stickers + max 5 in rolling 10 replies. For simple reactions,
  [QQ_STICKER_ONLY:intent] sends only the image; the model's required short fallback
  sentence is sent if selection or delivery fails. The owner-private path receives the
  intent list only for source="qq" through Ivy's narrow prompt arg. qq_handler uses the
  normal prepare_turn/finish_turn contract and finalizes after delivery so memory records
  the actual image-only action or fallback text. External prompts receive intent names
  but no local paths and finalize their isolated history the same way.
  Unit tests are green; normal and sticker-only private delivery are field-proven
  (2026-07-25), while disabled/error fallback remains automated-only. The initial
  field test showed under-use, so the prompt now actively considers stickers for
  casual/emotional turns (irregularly, up to about half); hard server caps did not
  change. Explicit JPG-vs-animated-GIF rendering and live fallback checks remain in
  Tier 4.
  qq_pokes.py keeps all poke-specific behavior outside the main handler. On normal
  owner-private QQ turns Ivy may nominate text+poke or poke-only with a short fallback;
  the server supplies the immutable owner target and enforces no consecutive pokes +
  max 2 in 10. Owner-private incoming poke notices receive a Python-controlled 70%
  sticker / 30% <=10-character text response; a compact public-persona micro-call
  selects only the exact intent/wording and writes no permanent memory. The idle loop
  begins after 4 hours, rolls 2% per minute once per idle episode, then chooses 70%
  native poke / 30% selected sticker with poke fallback. No quiet hours. Ivy exposes
  a read-only immediate owner-activity anchor; only explicit owner-facing entry points
  update it, so background agent/plaza/schedule work cannot postpone initiative.
  Automated tests cover policy/action/fallback behavior. Owner-private poke-only
  delivery is field-proven (2026-07-26); text+poke, incoming responses, frequency,
  and idle initiative remain pending Tier 4 field verification.
  Request handling is a second quarantine inside im/: qq_event_parser.py (pure three-
  kind normalizer), qq_event_store.py (atomic bounded ledger), qq_event_actions.py
  (approved NapCat calls), and qq_event_service.py (orchestration). qq_listener.py has
  one optional post_type=request dispatch; import/runtime failure leaves message chat
  intact. Owner decisions arrive only through authenticated routes/qq_events.py.
  Runtime ledger: shared_state/qq_events.json (gitignored). Disable independently with
  secrets qq.event_inbox_enabled=false. The request inbox passes automated tests but
  still awaits its first live friend/group request test.
  Privacy tests: tests/test_qq_privacy.py, test_qq_policy.py,
  test_qq_access_routes.py. Native interaction tests: test_qq_interactions.py,
  test_qq_stickers.py, and test_qq_pokes.py.
  Full policy, boot, and status: root readme_for_ai.txt →
  QQ IM. Threat model and future RAG contract: docs/design/qq_privacy_boundary.md.

pet_body.py                          ── PET FACE MIRROR (added 2026-07-11) ──
  Fire-and-forget [EMOTION] → ESP-Claw display via amber_pet MCP. Entry: routes/chat.py
  mirror_reply + agent tool pet_face. Detail: root readme → AGENT LAYER → PET BODY.

mcp_sse.py                           ── NETWORK MCP TRANSPORT (added 2026-07) ──
  Streamable HTTP / SSE bridge for LAN MCP servers (amber_pet device). Quarantined;
  mcp_client.py dispatches through two marked points only. Tests: tests/test_mcp_sse.py.


────────────────────────────────────────────────────────────────────────────────
EMOTION PALETTE — ENGINE-LEVEL ENFORCEMENT
────────────────────────────────────────────────────────────────────────────────

shard_session.py defines the single canonical 16-emotion palette:
  angry, comforting, confused, flustered, focus, happy, neutral, proud,
  sad, shy, skeptical, smug, speechless, surprised, thinking, worried

Two enforcement layers:
  1. _build_emotion_instruction() — invoked inside _build_system_prompt() every
     turn. Lists ALL 16 names in the system prompt and instructs the model to
     pick exactly one. No examples-only "etc." wording — the full list IS the
     instruction.
  2. _strip_emotion() — validates the model's output against EMOTION_PALETTE
     (using the _EMOTION_PALETTE_SET frozenset for O(1) lookup). If the model
     emits anything off-palette (or no tag at all), result falls back to
     "neutral".

Every shard powered by GenericShardSession is GUARANTEED to emit a valid
palette emotion, regardless of what core_rules.txt says. Core_rules.txt can
omit any emotion rule entirely — the engine handles it.

To change palette emotions: edit EMOTION_PALETTE in shard_session.py. Every
generic shard must then have a matching shards/<name>/emotions/<emotion>.png
for the new entry (else /shard-portrait route 404s when that emotion is
selected).


────────────────────────────────────────────────────────────────────────────────
TYPICAL CALL FLOW (web UI chat with active shard)
────────────────────────────────────────────────────────────────────────────────

  Browser POSTs /api/chat with {"message": "你好"}
    ↓
  app.py:
    1. session = _get_active_session()   # registry.get_session(_ACTIVE_SHARD)
    2. turn = session.prepare_turn(user_message, source="web")
    3. response = turn['client'].chat.completions.create(
         model       = turn['model'],
         messages    = turn['messages'],
         temperature = turn['temperature'],
         stream      = True,
       )
    4. for chunk in response: stream tokens to browser via SSE
    5. session.finish_turn(user_message, full_text,
                            user_sent_at=turn['user_sent_at'],
                            reply_done_at=now,
                            is_owner=turn['is_owner'],
                            matched_kw=turn.get('matched_kw', ''))
    ↓
  finish_turn → _persist_and_maybe_crystallize:
    - Append turn to self._history
    - Write entry to shards/<name>/memories/memory_logs.json
    - If turn_count % 50 == 0 → spawn crystallization daemon threads
    - If turn_count >= 1000 → archive_memory_logs + reset
    ↓
  Return done event to browser


────────────────────────────────────────────────────────────────────────────────
HOW TO ADD A NEW GENERIC SHARD
────────────────────────────────────────────────────────────────────────────────

1. Create folder shards/<NewName>/
2. Add at minimum: persona.txt
3. Optionally add: core_rules.txt, diary_prompt.txt, tagline.txt, theme.json,
   resin/*.txt
4. Create shards/<NewName>/emotions/ with all 16 PNGs (one per palette name)
5. Run: python cli.py <NewName>
6. Done. Engine auto-creates memories/ folder + empty state files on first run.

No code changes needed. The registry auto-discovers via list_shards().
The web UI's _build_shard_roster() auto-discovers too.


────────────────────────────────────────────────────────────────────────────────
HOW TO ADD A NEW MANUAL CRYSTALLIZATION KEYWORD
────────────────────────────────────────────────────────────────────────────────

Edit shard_session.py, find:
    MANUAL_TRIGGER_KEYWORDS = ["存入琥珀"]
Add to the list:
    MANUAL_TRIGGER_KEYWORDS = ["存入琥珀", "记一下", "存档"]

All generic shards pick up the change. Substring match, case-insensitive.


────────────────────────────────────────────────────────────────────────────────
THINGS TO KNOW
────────────────────────────────────────────────────────────────────────────────

• Each GenericShardSession has its OWN OpenAI client object, OWN file_lock,
  OWN history. Nothing shared across shards. Designed for isolation.

• Crystallization runs in DAEMON THREADS. If the program exits mid-thread,
  partial work is lost (no corruption — appends are atomic, but the LLM call
  is dropped). Watermark rollback handles this on retry.

• The file_lock is INSTANCE-LEVEL. Two different shards can crystallize at
  the same time without blocking each other. But ONE shard cannot have two
  concurrent crystallizations (the lock serializes its own writes).

• Watermark advance happens IMMEDIATELY when crystallization is spawned (not
  after threads finish). This prevents duplicate work from concurrent triggers.
  Failure handling (rollback) makes this safe.

• prepare_turn / finish_turn share the post-turn bookkeeping with get_reply
  via _persist_and_maybe_crystallize. If you change how a turn is logged,
  change it in that one helper — both code paths inherit the fix.

• The active shard concept (_ACTIVE_SHARD) lives in app.py, NOT in core/.
  The registry is shard-agnostic — it doesn't know about "active." The web UI
  decides which shard's session to call.

================================================================================
