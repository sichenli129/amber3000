================================================================================
  AMBER3000 / shards/ — README FOR AI AGENTS
  Last updated: 2026-07 (QQ boundary + sticker/poke interaction hooks)
  Purpose: Explain what's inside each shard folder, how Ivy differs from
           every other shard, and what each file does.
================================================================================

────────────────────────────────────────────────────────────────────────────────
WHAT IS shards/ ?
────────────────────────────────────────────────────────────────────────────────
shards/ holds one subfolder per AI persona. Each is fully self-contained —
its own personality files, its own memory, its own crystallized diary, its
own visual theme, its own emotion portraits.

Currently two shards live here:
  • Ivy/   — the original, custom Python stack (special)
  • Nomi/  — generic stack (the template for all future shards)

Plus two non-code files at this level:
  • README.txt          — the owner's poetic creative notes (read for vibe)
  • readme_for_ai.txt   — THIS FILE (read for code work)


────────────────────────────────────────────────────────────────────────────────
TWO KINDS OF SHARDS
────────────────────────────────────────────────────────────────────────────────

┌──────────────────────────────────────────────────────────────────────────────┐
│ TYPE 1: CUSTOM SHARD (Ivy and Ivy only)                                      │
├──────────────────────────────────────────────────────────────────────────────┤
│ Has her own Python files (ivy_core.py, utils.py, speaker.py) in her folder.  │
│ Heavyweight, opinionated, full of bespoke systems:                           │
│   - IvyBrain keyword/meme matching engine                                    │
│   - Icecream debt counter (mood/affection tracking)                          │
│   - Diary sentinel (atime check — catches owner reading her diary)           │
│   - Being-ignored detection (4-hour gap → sulking mode)                      │
│   - Custom resin-style sampling for voice anchoring                          │
│   - Custom crystallization prompts hardcoded in her code                     │
│   - Time-aware dynamic prompt additions                                      │
│ ~700+ lines of bespoke logic that doesn't fit generic abstraction.           │
│                                                                              │
│ If Ivy has a bug, you fix it in HER folder only — won't affect anyone.       │
│ If you want to change her behavior, edit her files directly (ask user first).│
│                                                                              │
│ Routed by registry.py via shards/Ivy/speaker.py's Session class.             │
└──────────────────────────────────────────────────────────────────────────────┘

┌──────────────────────────────────────────────────────────────────────────────┐
│ TYPE 2: GENERIC SHARD (Nomi and all future shards #2+)                       │
├──────────────────────────────────────────────────────────────────────────────┤
│ Has NO Python code in their folder. Just data files.                         │
│ All behavior comes from core/shard_session.py (the generic engine).          │
│                                                                              │
│ A generic shard's folder contains:                                           │
│   - persona.txt       (REQUIRED, who they are)                               │
│   - core_rules.txt    (RECOMMENDED, how they act)                            │
│   - diary_prompt.txt  (OPTIONAL, custom diary-writing instructions)          │
│   - tagline.txt       (OPTIONAL, short blurb for contact card)               │
│   - theme.json        (OPTIONAL, CSS variable palette for their UI world)    │
│   - resin/            (OPTIONAL folder, *.txt voice anchor samples)          │
│   - emotions/         (REQUIRED for web UI — 16 PNGs, one per palette name)  │
│   - memories/         (auto-created on first run)                            │
│                                                                              │
│ If a generic shard has a bug, fixing core/shard_session.py fixes it for      │
│ ALL generic shards at once. Same for crystallization changes.                │
│                                                                              │
│ Routed by registry.py via GenericShardSession(shard_name).                   │
└──────────────────────────────────────────────────────────────────────────────┘

The registry hides the difference — callers just use get_session("Ivy") or
get_session("Nomi") and don't need to know which type they got.


────────────────────────────────────────────────────────────────────────────────
shards/Ivy/ — FILE BY FILE
────────────────────────────────────────────────────────────────────────────────

  ivy_core.py              ⭐ Ivy's brain. Defines IvySession class with all
                           her chat logic, system prompt assembly, memory
                           handling, crystallization functions, and her DeepSeek
                           client setup.
                           QQ-only targeted hooks (owner-approved 2026-07-25/26):
                           prepare_turn accepts qq_interaction_instruction only when
                           source="qq". qq_handler then uses standard finish_turn only
                           after delivery, so sticker/poke-only success or fallback is
                           recorded truthfully. get_last_activity_at exposes a read-only
                           immediate owner-activity anchor for initiative daemons.
                           Web/CLI/non-QQ prompts are unchanged. Sticker/poke policy and
                           transport remain outside the shard in core/im/.
                           NOTE: this file was named core.py originally but
                           was renamed to ivy_core.py in 2026-05 because the
                           bare name `core` shadowed the top-level core/
                           package (Python import collision). See readme_for_ai
                           at project root for the "core name collision" gotcha.

  utils.py                 IvyBrain class (keyword/meme trigger engine) and
                           icecream debt counter functions. Reads rules.json
                           and Icecream.json. Used only by Ivy.

  speaker.py               ⭐ The CONTRACT layer. The ONLY file that
                           core.registry imports from Ivy's folder. Exposes:
                             Session(owner_name)
                             session.get_reply(user_input)
                                  → (clean_text, emotion, diary_triggered)
                             session.prepare_turn(user_input, **kwargs)
                                  → dict for streaming (web UI)
                             session.get_llm_runtime()
                                  → client/model/temperature WITHOUT prompt assembly
                             session.finish_turn(...) → bool
                           prepare_turn AUGMENTS IvySession.prepare_turn's
                           dict with client/model/temperature so the web UI's
                           streaming call uses Ivy's own client object.
                           finish_turn accepts **_ignored to swallow generic-
                           shard-specific kwargs (e.g. matched_kw).
                           Strips [EMOTION:xxx] tags from raw replies.
                           Manages sys.path.insert for Ivy's bare imports.
                           QQ's quarantined external path uses only
                           get_llm_runtime(); it must never call prepare_turn().

  persona.txt              Ivy's character description (loaded into system prompt)

  core_rules.txt           Ivy's personality rules 1-11 as plain text.
                           Loaded by _build_base_identity() each session start.
                           Single source of truth for her behavioral rules.

  qq_public_persona.txt    Ivy's explicitly PUBLIC QQ identity and voice. Used
                           only by core/im/qq_external_prompt.py for non-owner
                           QQ. It must not contain private owner history, account
                           ids, secrets, schedules, or configuration. Do NOT
                           replace it with persona.txt + core_rules.txt: those
                           belong to normal private Ivy.

  qq_public_facts.txt      Owner-approved facts safe for every allowed normal QQ
                           contact. One fact per line; blank lines and lines
                           beginning with # are ignored. Empty means no extra
                           public facts. Never auto-copy facts from Amber.

  rules.json               IvyBrain keyword/meme trigger rules.
                           Schema: [{"trigger": "keyword", "rule": "instruction"}]
                           Must contain a group with "group_id": "being_ignored"
                           for the 4-hour ignored detection to work.

  Icecream.json            Ivy's icecream debt counter: {"unpaid_count": N}.

  tagline.txt              Short blurb shown on Ivy's contact card in the web
                           UI's right pane. One short line.

  theme.json               CSS variable palette for Ivy's UI world.
                           Currently "Void Reactor": deeper cyberpunk void,
                           hotter neon magenta, signature acid green.
                           See readme_for_ai at project root for theme schema.

  emotions/                Folder of portrait PNGs. Files named
                           Ivy_<emotion>.png (Ivy_neutral.png, Ivy_happy.png, …).
                           Plus variants: Ivy_confused1.png + Ivy_confused2.png,
                           Ivy_smug1.png + Ivy_smug2.png (randomly picked).
                           Served by Flask at /shard-portrait/Ivy/<file>.
                           The route handler falls back to Ivy_<file>.png if
                           the bare <file>.png isn't found, preserving the
                           legacy naming.

  resin/                   Style sample .txt files. get_style_samples() picks
                           5 random paragraphs from these and injects them
                           into Ivy's system prompt as voice anchor.

  memories/                Ivy's per-shard memory store. Same schema as Nomi's.
    amber.txt              Structured factual memory (bullet points)
                           Crystallized every 50 turns by
                           crystallize_structured_memory() in her ivy_core.py.
                           Auto-archives to memory_ambers/ when > 500 lines.
                           Hot-reloaded every turn (mtime check).
    amber_memory.txt       Ivy's personal diary (her own voice).
                           Crystallized every 50 turns by
                           crystallize_amber_memory() in her ivy_core.py.
                           Last 5 lines injected into every system prompt.
                           Diary sentinel: atime checked every turn — if owner
                           opens this file in a text editor, Ivy catches them.
    memory_logs.json       Per-turn structured log (same schema as Nomi's).
                           Auto-archives to memory_stories/ at 1000 rounds.
    memory_stories/        Archive of completed memory_logs.json eras.
    memory_ambers/         Archive of overflowed amber.txt files.

  relationships/           Currently empty. Reserved for future user-authored
                           relationship notes between shards.

  __pycache__/             Python bytecode cache (auto-generated, ignore).

  ⚠️ Ivy does NOT have:
    crystal_state.json     (generic-shard concept; her crystallization always
                            uses last 50 / last 100 turns, not watermark-based)
    diary_prompt.txt       (her crystallization prompt is hardcoded in her
                            ivy_core.py)


────────────────────────────────────────────────────────────────────────────────
shards/Nomi/ — FILE BY FILE (template for any generic shard)
────────────────────────────────────────────────────────────────────────────────

  persona.txt              REQUIRED. Who she is. Loaded into system prompt
                           verbatim. Foundational identity text.

  core_rules.txt           RECOMMENDED. Behavioral rules in plain text format
                           (like Ivy's). Numbered list, "what to do / what not
                           to do / forbidden words." Loaded under
                           "【核心人格守则】" in the system prompt.

  diary_prompt.txt         OPTIONAL but present. The LITERAL INSTRUCTION text
                           sent to the LLM when writing diary entries. Treat
                           as a system prompt for her crystallization mode.
                           Engine appends the recent-turns block + resin
                           samples automatically. If missing, engine builds a
                           fallback from persona + core_rules.

  tagline.txt              Short blurb shown on Nomi's contact card in the
                           web UI's right pane. One short line.

  theme.json               CSS variable palette for Nomi's UI world.
                           Currently "白金红 国风赛博": ivory rice-paper bg,
                           鎏金 gold accents, 中国红 highlights, 墨色 ink text.
                           A deliberate light-mode flip from Ivy's dark cyberpunk.

  emotions/                Nomi's portrait PNGs, one per emotion in the canonical
                           16-emotion palette (see core/readme_for_ai.txt).
                           Naming: <emotion>.png — no shard prefix, no variants.
                             angry.png, comforting.png, confused.png, flustered.png,
                             focus.png, happy.png, neutral.png, proud.png,
                             sad.png, shy.png, skeptical.png, smug.png,
                             speechless.png, surprised.png, thinking.png, worried.png
                           Served by Flask at /shard-portrait/Nomi/<file>.

  memories/                Auto-created by GenericShardSession on first run.
    README.txt             Owner's personal notes (mentions an old name "晓泪"
                           — leftover from a prior concept, not used by code).
    memory_logs.json       Per-turn structured log. Same schema as Ivy's:
                             {turn_index, timezone, timestamp, weekday,
                              user_sent_at, user, assistant}
    amber.txt              Structured factual memory (bullets).
                           Written by core/crystallization.py at turn %50.
    amber_memory.txt       Diary in Nomi's voice.
                           Written by core/crystallization.py at turn %50.
    crystal_state.json     ⭐ Generic-shard specific. Watermark:
                             {"last_crystallized_turn": N,
                              "last_crystallized_at": "YYYY-MM-DD HH:MM:SS"}
                           Tracks "first unsealed turn = N+1" so crystallization
                           knows what to compress. Ivy does NOT have this.
    memory_stories/        Archive of completed memory_logs.json eras (every
                           1000 rounds).
    memory_ambers/         Archive of overflowed amber.txt files (every >500
                           line overflow).

  ⚠️ Nomi does NOT have (and never will, by design):
    ivy_core.py / utils.py / speaker.py (all behavior comes from
                                         core/shard_session.py)
    rules.json / Icecream.json          (IvyBrain & icecream are Ivy-only)
    resin/                              (could add — engine would pick it up
                                         automatically if folder appears)


────────────────────────────────────────────────────────────────────────────────
HOW TO ADD A NEW GENERIC SHARD (e.g. shards/Mochi/)
────────────────────────────────────────────────────────────────────────────────

Step 1. mkdir shards/Mochi/

Step 2. Create shards/Mochi/persona.txt
        (who Mochi is — a few sentences to a few paragraphs)

Step 3. (Recommended) Create shards/Mochi/core_rules.txt
        Reference Nomi's or Ivy's as templates. Plain text, numbered rules.

Step 4. (Optional) Create shards/Mochi/diary_prompt.txt
        Custom instructions for her diary-writing voice. If skipped, the
        engine builds a generic template from persona + core_rules.

Step 5. (Recommended) Create shards/Mochi/tagline.txt
        One short line for her contact card in the web UI.

Step 6. (Recommended for web UI) Create shards/Mochi/theme.json
        Her color palette. Copy Ivy's or Nomi's theme.json and customize.

Step 7. (Optional) Create shards/Mochi/resin/ folder with *.txt files
        These get sampled into the diary prompt as voice anchors.

Step 8. Create shards/Mochi/emotions/ with all 16 PNG portraits
        (REQUIRED for web UI use, optional for CMD-only).
        File names must match EMOTION_PALETTE in core/shard_session.py:
          angry.png, comforting.png, confused.png, flustered.png,
          focus.png, happy.png, neutral.png, proud.png,
          sad.png, shy.png, skeptical.png, smug.png,
          speechless.png, surprised.png, thinking.png, worried.png
        Naming convention is <emotion>.png — NOT Mochi_<emotion>.png.

Step 9. (Optional — app.py side) Add to _SHARD_DISPLAY dict in app.py:
          "Mochi": {"display_name": "...", "codename": "MOCHI", "role": "..."}
        If skipped, the codename defaults to the shard folder name uppercased
        and the role defaults to "SHARD".

Step 10. python cli.py Mochi  → engine auto-creates memories/ + first chat.
         Refresh web UI → Mochi appears as a contact card on the right pane.

No code changes to core/, registry.py, or shard_session.py required.
The registry auto-discovers via list_shards(). The web UI's
_build_shard_roster() auto-discovers too.


────────────────────────────────────────────────────────────────────────────────
THE CONTRACT EVERY SHARD MUST HONOR
────────────────────────────────────────────────────────────────────────────────

Whether custom (Ivy) or generic (Nomi+), every shard exposes through registry:

    session.get_reply(user_input: str)
        -> (clean_text: str, emotion: str, diary_triggered: bool)

    session.prepare_turn(user_input: str, **kwargs)
        -> dict containing:
             messages       — full LLM messages list to send
             client         — the OpenAI() client object to use
             model          — the model name to send
             temperature    — temperature for the API call
             user_sent_at   — datetime stamp
             is_owner       — True (for web UI; vision path uses False)
             matched_kw     — manual trigger keyword if any (generic shards;
                              ignored by Ivy)

    session.finish_turn(user_message, full_text, *,
                        user_sent_at, reply_done_at, is_owner=True,
                        **kwargs) -> bool
        Accepts and ignores **kwargs the shard doesn't recognize.
        Returns True iff the 1000-round memory_logs archive fired on this turn
        (semantically an "era boundary").

The web UI is fully shard-agnostic. It does:
    turn = session.prepare_turn(user_input)
    response = turn['client'].chat.completions.create(
        model=turn['model'], messages=turn['messages'],
        temperature=turn['temperature'], stream=True,
    )
    ...stream...
    session.finish_turn(user_message, full_text, **turn-derived-kwargs)


────────────────────────────────────────────────────────────────────────────────
DIFFERENCES BETWEEN IVY AND GENERIC SHARDS — CHEAT SHEET
────────────────────────────────────────────────────────────────────────────────

                          │  Ivy                  │  Nomi / generic
──────────────────────────┼───────────────────────┼───────────────────────────
 Has own Python files     │  Yes (ivy_core,       │  No (uses
                          │  utils, speaker)      │  core/shard_session.py)
 Bug fix scope            │  Affects only Ivy     │  Affects all generic shards
 IvyBrain rules engine    │  Yes (rules.json)     │  No
 Icecream system          │  Yes (Icecream.json)  │  No
 Diary sentinel (atime)   │  Yes                  │  No
 Being-ignored alert      │  Yes (4h+ gap)        │  No
 Custom resin/ usage      │  Yes (always loaded)  │  Optional (loaded if exists)
 Crystallization trigger  │  Auto at %50 only     │  Auto at %50 + manual keyword
 Watermark file           │  No                   │  Yes (crystal_state.json)
 Crystallization prompts  │  Hardcoded in code    │  Per-shard diary_prompt.txt
                          │                       │  (with fallback to template)
 Watermark rollback on    │  N/A                  │  Yes (on failure)
 crystallization failure  │                       │
 Emotion portraits        │  Yes (Ivy_<x>.png,    │  Yes (<x>.png,
                          │  16 + 2 variants)     │  16 files, clean naming)
 Emotion palette enforce  │  app.py _VALID_EMOTIONS│ engine EMOTION_PALETTE
                          │  + rule 11 in rules   │ + rule 11 (defense in depth)
 Theme support            │  Yes (theme.json)     │  Yes (theme.json)
 Tagline support          │  Yes (tagline.txt)    │  Yes (tagline.txt)
 In web UI today          │  Yes (default active) │  Yes (clickable on right)
 In CMD today             │  Yes                  │  Yes
 Warmstart from log       │  Yes (last 10 turns)  │  Yes (last 10 turns)
 LLM history window       │  Last 20 turns        │  Last 20 turns
 LLM backend              │  DeepSeek (own client)│  DeepSeek (own client)
 Streaming methods        │  prepare/finish_turn  │  prepare/finish_turn
                          │  in speaker.py        │  in GenericShardSession


────────────────────────────────────────────────────────────────────────────────
GOTCHAS FOR NEW AGENTS
────────────────────────────────────────────────────────────────────────────────

1. Ivy is special. Don't "generalize" her by removing her custom files. Many
   of her systems (IvyBrain, icecream, diary sentinel) are deeply tied to her
   code. Removing them would break her even if Nomi works fine without them.

2. When adding a new generic shard, do NOT create ivy_core.py / utils.py /
   speaker.py in their folder. That would either be ignored (if the registry
   doesn't find speaker.py) or duplicate-route them as a custom shard.
   Keep generic shards to data files only.

3. memories/ folder is auto-managed by the engine. Don't preemptively create
   files inside it — the engine initializes gracefully. Manual creation works
   but adds nothing.

4. diary_prompt.txt is INSTRUCTIONS to the LLM, not an example of a diary.
   Write "you are <name>, write a diary..." style content, not "here is an
   example diary entry: ..."

5. Each shard's memory is isolated. Shared system ledgers now exist under
   shared_state/ (plaza, schedule, QQ access/events, device binding), but they
   do not merge shard memory files.

6. shards/README.txt (the owner's poetic creative notes — "dorm room, everyone
   lives here") is pretty but informational only. Read this file
   (readme_for_ai.txt) for code-relevant info.

7. Ivy's brain file was renamed in 2026-05 from core.py to ivy_core.py. If you
   see `from core import` in Ivy's speaker.py, that's a bug — it should be
   `from ivy_core import`. The rename was done to fix a name collision with
   the top-level core/ package (Python's import system would resolve `core`
   to whichever appeared first on sys.path).

8. Emotion portrait file naming differs by shard type:
     Ivy:  Ivy_<emotion>.png (legacy)
     Nomi+: <emotion>.png    (clean)
   _emotion_to_file() in webui_public/shard_web.py is shard-aware.
   The /shard-portrait route also handles Ivy's prefix fallback.

9. QQ uses context profiles, not separate characters:
     owner private → normal persona/core/resin/Amber/recent owner history
     normal external → qq_public_persona + public facts + that contact history
     super external → public persona + authorized Amber + that contact history
   Public and super external calls never receive raw owner chat_history. The
   exact security contract is docs/design/qq_privacy_boundary.md.

================================================================================
