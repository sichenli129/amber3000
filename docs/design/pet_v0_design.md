# AMBER PET — pendant design + roadmap

Status: **Phase 0–1b DONE** (2026-06). **Phase 2 IN PROGRESS** — owner ordered DIY
ESP32 parts + ESP-Claw 至尊版 study kit; ESP32 firmware not in repo yet. See
`assemble_pet_device.txt` for parts list and build order.

Physical goal: a small **吊坠**-sized device (or phone-back screen) that shows a
shard-agnostic pixel face, driven by the laptop running `app.py`. Inspired by
toy AI dogs (wake-word gadgets) but the brain stays amber3000 — same LLM, memory,
and emotion palette as the web UI.

Full orientation for agents: `CLAUDE.md` + `readme_for_ai.txt` + this file.

---

## 1. Principles

1. **One face set for all shards.** The 16 `EMOTION_PALETTE` names map to the same
   robot primitives on the pendant. Shard personality comes from voice/chat, not
   from different faces.
2. **Shard-agnostic renderer.** All face code lives in `webui_public/static/js/pet_faces.js`
   + `templates/pet.html`. No `shards/Ivy/` edits for pet features.
3. **Emotion source of truth:** `[EMOTION:xxx]` on chat replies (existing palette).
   Pet display follows that tag client-side on the streamed reply.
4. **`sleepy` is pet-only** — not a shard `[EMOTION]` tag. Shown when idle (~25s),
   on connection error, or before first wake.
5. **Brows don't blink.** Layers with `eye: false` (chevrons, carets used as brows)
   stay static; only `eye: true` rectangles participate in eyelid squash.
6. **Pendant shard ≠ web UI shard.** `/pet` uses `_DEVICE_SHARD` (`core/device.py`);
   sidebar `_ACTIVE_SHARD` does not control the pendant.

---

## 2. What's built

### Phase 0 — faces + idle anims

**Entry + route**
- **Sidebar card** — `AMBER PET` pinned under Shard Plaza in `index.html` (cyan style).
- **`GET /pet`** — auth-protected page (like `/call`). Route in `app.py`.
- **Files:**
  - `webui_public/static/js/pet_faces.js` — renderer + animations
  - `webui_public/templates/pet.html` — main face + collapsible TEST grid

**Renderer**
- **32×32 logical grid**, scaled up with `image-rendering: pixelated`.
- **Hard-edged shapes only** — filled pixel patterns (`#` in string arrays), no fonts
  for the face itself (text used only for `?`, `!`, `...`, `z`).
- **Colors:** cyan eyes/mouth (`#5ce5ff`), dim gray (`#8a9e8c`), pink accent
  (`#ff8eb8`), sleep blue (`#7ec8ff`), pink heart (`#ff5c7a`).
- **Primary eye shape:** `rectV2` (4×10 vertical bars). Reference pair:
  **平静** + **专注** (rectV2 + `V` or `^` mouth).

**Mouth patterns (important)**
- `P.v` — single-point **V** (`# #` top, ` # ` bottom).
- `P.w` — actual **w** (`#   #` top, ` # # ` bottom). **Not the same as `P.v`.**
- `P.W` — wide grin (3 rows).

**Per-emotion specs (in `SPECS` dict)**
All 16 shard emotions are hand-tuned. Highlights:
| Emotion | Notes |
|---------|--------|
| angry | Chevron brows (`eye: false`) + rectV2 + `^` mouth |
| comforting | Arched brows + rectV2 + `w` mouth |
| confused | rectV2 + dot mouth + floating `?` |
| flustered | rectV2 + three slash mouth |
| focus / neutral | rectV2 + `^` / `V` mouth |
| happy | `^` brows + rectV2 + `V` |
| proud | high `^` brows + rectV2 + `W` |
| sad | droopy brows + rectV2 + `w` + tear drop anim |
| shy | brows + rectV2 + `w` + blush slashes; **noBlink** |
| skeptical | asymmetric brows + rectV2 + flat bar + `?` |
| smug | asymmetric brows + rectV2 + offset `v` + corner dot |
| speechless | rectV2 + dim flat bar |
| surprised | larger `sq4` eyes + `dot2` mouth |
| thinking | rectV2 + `^` mouth + cycling `...` |
| worried | angry-style brows + rectV2 + `w` + floating `!` |
| sleepy | closed bars + `^` mouth + stair `z`; **noBlink** |

Edit faces by changing `SPECS.<emotion>` in `pet_faces.js` only.

**Animations (idle, main canvas only)**

Started via `PetFaces.startIdleAnimation(canvas, emotion, scale)` from `pet.html`.
Grid thumbnails are **static** (first frame only).

| Feature | Spec flag | Behavior |
|---------|-----------|----------|
| **Blink** | default (unless `noBlink`) | 3s open → close 90ms → open 90ms; 50% double-blink |
| **Float** | `floatDecor` | Sine bob on decor (e.g. confused `?`, worried `!`) |
| **Tear drop** | `tearDrop: true` | sad: one tear per side, steps down every 1s |
| **Dot cycle** | `dotCycle: {x,y,size,c}` | thinking: `.` → `..` → `...` → `.` every 1s |
| **Sleepy zzz** | `sleepyZzz: true` | Staircase `z` count 1→4 every 400ms on diagonal |

Constants at bottom of `pet_faces.js`: `BLINK_IDLE_MS`, `TEAR_DROP_MS`, `FLOAT_*`, etc.

### Phase 1a — live virtual device (DONE)

- Push-to-talk / text → `/api/stt` (讯飞 primary, faster-whisper fallback) →
  `/api/chat` with `source:"pet"` → `/api/tts` (Fish, shard param for voice).
- Same brevity injection as `/call` (`call_mode = source in ("call","pet")`).
- Face follows live `[EMOTION:xxx]` from streamed reply; `thinking` while generating.
- Idle ~25s (`IDLE_SLEEP_MS`) or error → `sleepy`.
- Parallel 3-slot TTS (iOS-safe AudioContext); pendant-sim bezel (`FACE_SCALE`).

### Phase 1b — device bind + verbal switch (DONE)

| Piece | Implementation |
|-------|------------------|
| **Device shard binding** | `core/device.py` + `shared_state/device.json` (gitignored). Default `Ivy`. `/api/chat` with `source:"pet"` uses bound shard, not `_ACTIVE_SHARD`. `/call` + web chat unchanged. `GET /api/device`. |
| **Verbal handoff** | Pet turns inject `_device_switch_capability()` at call-site. Bound shard emits `[DEVICE_SWITCH:Nomi]` when 十分 clearly asks (e.g. "请让糯米上线"). `_scan_device_switch_tag()` in `core/tag_parsing.py` strips tag; bind persists after `finish_turn`; SSE `done.device_switch` updates `/pet` caption, TTS shard, per-shard localStorage log. |
| **Who may switch** | Any bound shard on pet channel only (not Ivy-only). Case-insensitive folder match. Speaker finishes handoff line; **next** utterance → new shard. |

**Known gaps (not blockers):**
- Shards with custom emotion names (e.g. Yadon `dopey`/`yawn`) fall back to `neutral` on the pet face.
- Non-Ivy TTS still uses Ivy's Fish voice ID until per-shard voices are wired.

---

## 3. NOT built yet (Phase 2 — firmware + optional KWS)

| Piece | Status / notes |
|-------|----------------|
| **ESP32-S3 client firmware** | **Parts ordered 2026-06** — not in repo. Port face + Wi‑Fi APIs; see `assemble_pet_device.txt`. |
| **DIY breadboard build** | ESP32-S3 N16R8, ST7789 8-pin 1.14" IPS, INMP441, MAX98357, 8Ω spk, 5000 mAh, 2A 充放一体 4.2V. |
| **ESP-Claw 至尊版** | Study reference only (pre-flashed Espressif kit) — not amber3000 architecture. |
| **Wake word (KWS)** | Later — on-device only, not server STT |
| **Heart on comforting** | Cosmetic; optional in `pet_faces.js` |
| **`POST /api/device`** | Manual bind for TEST panel (optional software polish) |

Do **not** claim Phase 2 works until ESP32 firmware exists and is flashed.

---

## 4. Hardware notes (Phase 2 — owner procurement 2026-06)

Target form factor: **~10 cm box** with 5000 mAh flat LiPo (955465 class), not a
tiny necklace v1 — still portable. DIY breadboard first, then box.

**Canonical parts + wiring + build phases:** `assemble_pet_device.txt` (same folder).

Reference BOM (superseded by assemble file for agents): ESP32-S3 N16R8, 1.14"
ST7789 IPS, INMP441, MAX98357A, 8Ω speaker, 3.7 V LiPo with protection, 5 V
charge-discharge module (4.2 V), breadboard, dupont, solder iron, multimeter.

---

## 5. Agent editing rules

1. **Do not edit `shards/Ivy/`** for pet work unless 十分 explicitly approves.
2. Face changes = `pet_faces.js` `SPECS` + patterns in `P` only.
3. Bind/switch logic = `core/device.py`, `core/tag_parsing.py`, `app.py` call-site.
4. New route changes = `app.py` — verify last line is `app.run(...)` (truncation bug).
5. After `app.py` edits, hard-refresh `/pet` or restart `run.bat`.
6. `P.w` and `P.v` must stay **different** patterns (common bug source).

---

## 6. Test checklist

**Phase 0 — faces**
1. `run.bat` → login → sidebar **AMBER PET** or `http://localhost:5000/pet`
2. Tap each emotion in the TEST grid; main face updates
3. **平静 / 专注** — rectV2 + mouth; blink on eyes only
4. **生气 / 安慰** — brows static, rectangles blink
5. **难过** — tears step down every second
6. **思考** — dots cycle `.` `..` `...`
7. **睡眠** — stair `z`, no blink
8. **害羞** — no blink at all

**Phase 1a — voice**
9. Tap mic → speak → STT → reply streams → face + TTS; ~25s idle → sleepy
10. Phone via Cloudflare tunnel `/pet` — readability at arm's length

**Phase 1b — bind + switch**
11. With sidebar on a different shard, `/pet` caption still shows bound shard (default IVY)
12. Say "请让糯米上线" (or similar) → bound shard handoff → caption → NOMI; next turn Nomi replies
13. Say "换回小叶" → back to Ivy; web sidebar unchanged throughout
