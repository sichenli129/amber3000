# AMBER PET — handoff brief (for the next agent)

> **AMBER PET** module. Owner = **十分**. Prefers: discuss → design → small
> Phase 0–1b are **DONE**; Phase 2 hardware **parts ordered** — see
> `assemble_pet_device.txt`.

## Read first (in order)
1. `CLAUDE.md` (project root) — orientation, gotchas, hard rules
2. `readme_for_ai.txt` (project root) — architecture + what's wired
   (see the **AMBER PET** and **STT PIPELINE** sections)
3. `pet_v0_design.md` — pendant design + Phase roadmap
4. **`assemble_pet_device.txt`** — physical parts inventory + build order (hardware)

## Hard rules (non-negotiable)
- Ask before editing anything under `shards/Ivy/`.
- Agent confirm-gate fails CLOSED — never lower a tool's risk to bypass it.
- After editing `app.py`, verify the last line is
  `app.run(host="0.0.0.0", port=PORT, debug=True, use_reloader=False)` with no stray
  line after it (app.py has a known truncation bug — check in Notepad if routes 404).
- Edit pet faces ONLY in `webui_public/static/js/pet_faces.js`
  (`SPECS` + `P` patterns; keep `P.w` ≠ `P.v`).
- Run/test with conda base python `C:\CSstuff\Minicoda3\python.exe`
  (default `C:\Python314` lacks `openai`/`requests`).

## What's DONE (don't rebuild)

**Phase 0 — faces:** `/pet` page + 16 vector faces + pet-only `sleepy`; idle anims
(blink, tear, thinking dots, zzz).

**Phase 1a — live virtual device:** `/pet` voice loop —
mic → `/api/stt` (讯飞) → `/api/chat` with `source:"pet"` → `/api/tts`. Face follows
live `[EMOTION]`; idle/error → `sleepy`; parallel 3-slot TTS; collapsible TEST grid.

**Phase 1b — device bind + verbal switch:**
- `/pet` → `_DEVICE_SHARD` via `core/device.py` + `shared_state/device.json`
  (independent of sidebar `_ACTIVE_SHARD`; default Ivy; `GET /api/device`)
- Verbal handoff: bound shard emits `[DEVICE_SWITCH:ShardName]` on pet turns;
  `_scan_device_switch_tag()` in `core/tag_parsing.py`; SSE `done.device_switch`
  updates caption/TTS/log on `/pet`

## Next up — Phase 2 (parts ordered 2026-06; firmware not in repo)

Read **`assemble_pet_device.txt`** first — full DIY BOM, ESP-Claw 至尊版 study kit,
USB-first build order, wiring notes.

1. Flash ESP32 → ST7789 hello face → Wi‑Fi → mirror `/pet` APIs on device.
2. Optional: run stock ESP-Claw 1–2 weeks for study, then reflash custom firmware.
3. Battery last (5000 mAh + 2A 充放一体 4.2V module).
4. **Not v1:** KWS wake word, PC USB file-sync, ESP-Claw MCP stack merge.

Optional software polish: `POST /api/device`, per-shard Fish TTS, Yadon face mapping.

## Key files
- `core/device.py` — bind storage
- `core/tag_parsing.py` — `_scan_device_switch_tag`
- `webui_public/templates/pet.html` — device UI + client logic
- `webui_public/static/js/pet_faces.js` — faces
- `webui_public/app.py` — `/pet`, `/api/device`, pet routing, capability inject
- `core/iflytek_stt.py` — shared 讯飞 STT client
- **`assemble_pet_device.txt`** — owner parts list + assembly guide for agents
- `pet_v0_design.md` — roadmap + software test checklist
