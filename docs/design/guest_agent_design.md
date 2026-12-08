# Guest Agent — consent-governed remote limbs

Status: **DESIGNED, not built** (2026-06). Owner vision approved in chat; no
`guest_agent/` code or routes in repo yet.

**One-line pitch:** Home laptop runs amber3000 (brain + memory + shards). A **guest
executor** on someone else's PC is temporary hands — CMD/PowerShell, file I/O — while
a session is active. Chat and agent turns still happen on the **server**; results and
files land in a **`{guest_name}_work/`** folder on the home machine. Unplug USB or end
session → guest UI and executor vanish; nothing stays installed on the guest PC.

Full orientation: `CLAUDE.md` + `readme_for_ai.txt` + this file. Related hardware
story: `pet_v0_design.md`, `assemble_pet_device.txt` (pet body is separate but may
later share USB bootstrap).

---

## 1. Principles (non-negotiable)

1. **Brain stays home.** LLM, shard memory, crystallization, plaza injection, confirm
   policy — all on the always-on amber3000 server (`app.py`). Guest machine runs a
   **thin executor only** (no local LLM, no copied `shards/` tree).
2. **Consent is the product.** 十分 must inform the **guest PC owner** before any
   session. Guest side shows an explicit **Allow / Deny** screen + a visible
   **“amber session active”** indicator (tray icon or title bar). No covert USB
   autorun, no hidden persistence after session end.
3. **Outbound-only networking.** Guest agent connects **out** to the home server
   (WebSocket over TLS, same culture as Cloudflare tunnel for `/call` and `/pet`).
   Guest PC does **not** open an inbound port on café/hotel Wi‑Fi.
4. **Ephemeral by default.** Session ends → disconnect executor, clear local temp
   files, optional “remove work folder copies on server?” prompt for 十分. No
   “install amber3000 on this computer.”
5. **Reuse the confirm gate.** Dangerous guest operations (`del`, `format`, registry,
   broad `rm`) go through the **same owner-approval path** as `run_command` in
   `core/agent_loop.py` — fail closed if no approver is connected.
6. **Work folder on server.** Every file pulled from guest or staged for guest write
   lands under a session-scoped directory on the **home** machine so shards can read
   it with normal jailed/server tools and 十分 can audit or delete later.
7. **Shard-agnostic orchestration.** Like plaza and schedule: logic in `core/`, routes
   in `app.py`, **no edits inside `shards/Ivy/`** unless 十分 explicitly approves.
8. **Windows first.** v1 targets PowerShell on Windows 10/11 (owner's daily world).
   macOS/Linux guests are Phase 2+ unless 十分 prioritizes otherwise.

---

## 2. Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│  HOME (always-on) — amber3000 server                            │
│  app.py · shards · memory · agent loop · confirm gate           │
│  shared_state/guest_sessions/ · {guest}_work/                   │
└───────────────────────────┬─────────────────────────────────────┘
                            │  WSS / HTTPS (outbound from guest)
                            │  chat · agent tools · file xfer
┌───────────────────────────▼─────────────────────────────────────┐
│  GUEST PC (library, lab, friend's laptop — WITH PERMISSION)     │
│  ┌──────────────┐  ┌─────────────────┐  ┌──────────────────┐  │
│  │ Consent UI   │  │ Guest executor  │  │ Chat UI (browser │  │
│  │ Allow / Deny │  │ PowerShell I/O  │  │ or thin shell)   │  │
│  │ tray badge   │  │ file read/write │  │ → home server    │  │
│  └──────────────┘  └─────────────────┘  └──────────────────┘  │
│  Optional bootstrap: USB stick OR manual `guest_agent.exe` run  │
└─────────────────────────────────────────────────────────────────┘
```

**Not this:** copying amber3000 onto the guest, ESP-Claw-style edge LLM, or “plug USB
and silently own the box.” **Is this:** authorized remote tool execution with audit
trail — personal companion agent + distributed limbs.

**Relationship to AMBER PET:** Pet ESP32 = **body** (face, mic, speaker, Wi‑Fi to
home APIs). Guest agent = **foreign limbs** on a full PC. Future optional merge: pet
USB port powers the pendant **and** carries a read-only volume with the guest launcher
— still requires one explicit user click on the guest OS.

---

## 3. User stories (what 十分 asked for)

| Say to shard (on guest UI or pet) | Server | Guest executor |
|-----------------------------------|--------|----------------|
| “在这台电脑的 C 盘建个 `workspace` 文件夹” | Plan + maybe confirm | `New-Item` / `mkdir` locally |
| “在这个目录跑 `ls` / `dir`” | Shard reads stdout in reply | Run command, stream stdout/stderr home |
| “读这个目录下的 xxx.txt” | Shard summarizes | Read file → upload bytes/text to `{guest}_work/` |
| “在这里写个 txt” | Shard drafts content on server | Server sends file → guest writes to path |
| Unplug USB / End session | Mark session dead | Executor exits; guest UI closes |

After session: 十分 reviews `{guest_name}_work/` on the laptop and decides what to
keep or delete.

---

## 4. Session model

### 4a. Lifecycle

```
pairing → active → ending → ended
           ↑ suspend (optional, lid close)
```

- **pairing:** guest opens launcher, enters one-time code or scans QR from home UI;
  guest owner clicks **Allow**.
- **active:** executor polls/WSS for tool jobs; chat UI works against home `/api/chat`
  with `source:"guest"` (name TBD).
- **ending:** 十分 or guest owner clicks End; flush uploads, write audit tail.
- **ended:** token revoked; executor must not reconnect without new pairing.

### 4b. Storage — `shared_state/guest_sessions/` (gitignored runtime)

```
shared_state/guest_sessions/
  sessions.json          ← active + recent metadata (no secrets in git)
  audit/
    {session_id}.jsonl   ← command/file events for portfolio + debugging
  work/
    {guest_slug}_work/   ← files pulled from guest or staged for guest write
```

**Session record (sketch):**

```json
{
  "id": "gs_20260627_143022",
  "guest_slug": "library_pc",
  "guest_label": "学校图书馆 Win11",
  "created_at": "2026-06-27 14:30:22",
  "ended_at": null,
  "status": "active",
  "paired_by": "十分",
  "guest_owner_ack": true,
  "capabilities": ["run", "read_file", "write_file", "list_dir"],
  "scope_roots": ["C:\\Users\\Public", "D:\\"],
  "last_heartbeat": "2026-06-27 14:35:01"
}
```

- **`guest_slug`:** filesystem-safe name for work folder (`library_pc_work` → use
  `work/library_pc/` or `work/library_pc_work/` — pick one at implement time).
- **`scope_roots`:** optional v1 jail on guest paths (guest owner picks allowed drives
  at Allow time). Default conservative: user profile + one extra folder.

### 4c. Pairing secrets

- Short-lived pairing token on server (e.g. 10 min TTL), shown as QR + alphanumeric
  on home UI (`GET /guest` or settings panel — route TBD).
- Guest executor exchanges token for **session token** (rotating, bound to session id).
- Store secrets only in gitignored files or env — never commit.

---

## 5. Server-side pieces (amber3000)

| Module | Responsibility |
|--------|----------------|
| **`core/guest_session.py`** (new) | CRUD sessions, work paths, audit append, heartbeat |
| **`core/guest_tools.py`** (new) | Tool funcs + OpenAI schemas: `guest_run`, `guest_read_file`, … |
| **`app.py` routes** | `GET /guest` pairing page · `WS /api/guest/ws` or long-poll job queue · `POST /api/guest/pair` · chat with `source:"guest"` |
| **Agent loop integration** | When a guest session is bound to the CODE task or chat turn, register guest tools on the tool shelf (same pattern as MCP merge in `core/agent_tools.py`) |
| **Confirm gate** | `guest_run` with `risk != "safe"` → SSE confirm on **home** UI and/or **guest** Allow UI (decide dual vs guest-only at build) |

**Chat path:** Guest UI is a thin client — same streaming `/api/chat` as web, plus
session id header/cookie so server knows which executor handles tool calls.

**Agent path:** CODE mode task “organize this PC's Downloads” binds guest tools for
that task only; tool transcript still does **not** flood `memory_logs.json` (same
rule as local agent tasks — one clean `finish_turn` summary).

**Brevity:** Optional inject like `_CALL_MODE_BREVITY` if guest UI is voice-heavy later.

---

## 6. Guest executor (new package)

Suggested layout (names flexible):

```
guest_agent/
  README.txt
  run_guest.bat          ← dev launcher
  guest_client.py        ← WSS client, job loop, heartbeat
  guest_shell.py         ← PowerShell subprocess, cwd, timeout, encoding
  guest_files.py         ← read / write / list with scope_roots check
  consent_ui/            ← Phase G3 — tray + Allow window (PyWebView or Electron-lite)
```

**Job types (server → guest):**

| Job | Guest action | Result to server |
|-----|--------------|------------------|
| `run` | `powershell -NoProfile -Command …` | stdout, stderr, exit code (cap size e.g. 256 KB) |
| `read_file` | Read bytes/text under scope | Upload to `work/{slug}/incoming/…` + optional inline preview |
| `write_file` | Write bytes to path under scope | OK / error |
| `list_dir` | `Get-ChildItem` | JSON listing |

**Encoding:** UTF-8 with GBK fallback on Chinese Windows paths (same pain as WeChat skill).

**Timeouts:** default 60s per command; agent loop can request extension via confirm.

**USB bootstrap (Phase G4):** USB volume contains portable Python embed + `guest_client`
+ `START_AMBER_GUEST.bat`. User double-clicks → consent UI → pair. **No** reliance on
Windows Autorun (disabled since Vista+).

---

## 7. File sync semantics

**Read from guest (“读这个 txt”):**

1. Executor reads local file (scope check).
2. Upload to server `work/{slug}/incoming/{relative_path_or_hash}.txt`.
3. Shard reads via server-side tool (`read_file` on that work path) or inline snippet
   if small (<32 KB).

**Write to guest (“在这里写个 txt”):**

1. Shard drafts on server; file saved to `work/{slug}/outgoing/filename.txt`.
2. Job to guest: write to `{guest_path}`.
3. Optional: guest runs move/rename if staging path differs.

**List / run:** no persistent copy unless output saved to work folder intentionally.

**After session:** Home UI offers “Delete `library_pc_work`?” — default keep for audit
until 十分 clears.

---

## 8. Security & ethics (portfolio-facing)

Document these in the thesis/demo, not as afterthoughts:

| Control | Behavior |
|---------|----------|
| **Human gate** | 十分 agrees with guest owner out-of-band before pairing |
| **On-screen Allow** | Guest owner sees who (十分), until when, which drives |
| **Visible session** | Tray icon / banner: “amber3000 remote session” |
| **Audit log** | Append-only JSONL: timestamp, tool, args hash, outcome |
| **Confirm gate** | Destructive patterns blocked until approved |
| **Scope roots** | Executor refuses paths outside allowed list |
| **No persistence** | Uninstaller = delete USB folder; no registry Run keys |
| **Transport** | WSS + session token; pin server cert or use tunnel URL |
| **Rate limits** | Max jobs/min, max upload MB/session |

**Explicit non-goals:** unauthorized access, bypassing MDM, keylogging, hiding presence.

---

## 9. Build slices (recommended order)

| Slice | Deliverable | Proves |
|-------|-------------|--------|
| **G0** | This doc + owner OK | Scope locked |
| **G1** | `guest_client.py` + `core/guest_session.py` + WSS echo | Second PC connects home |
| **G2** | `guest_run` + stdout round-trip | “Run dir on guest” works |
| **G3** | `guest_read_file` / `guest_write_file` + work folder | File stories |
| **G4** | Agent loop registers guest tools + confirm gate | CODE mode on guest |
| **G5** | Guest chat UI (`source:"guest"`) | Talk to shards from guest browser |
| **G6** | Pairing QR + consent screen | Ethics demo |
| **G7** | USB portable bundle | Physical story |
| **G8** | Audit viewer + session end cleanup | Portfolio polish |

**Do G1–G3 before USB romance.** USB only packages what already works.

**Dependency:** Home server reachable from guest network (home broadband + Cloudflare
tunnel, or phone hotspot + tunnel URL — same as `/call` / `/pet` outdoors).

---

## 10. Integration with existing amber3000

| Existing | Guest agent |
|----------|-------------|
| `run_command` in `agent_tools.py` | Runs on **server** cwd `agent_workspace/` only — unchanged |
| MCP tools (`fetch`, `fs`) | Server-side; guest tools are a **parallel shelf** prefixed e.g. `guest__run` |
| Confirm gate (`agent_loop.py`) | Reuse `confirm_request` SSE; extend UI to show guest context |
| `/api/chat` streaming | Add `source:"guest"` + session binding |
| Cloudflare tunnel | Guest UI and WSS can use same tunnel host as `/call` |
| AMBER PET `/pet` | Independent channel; same server; optional “open guest session” voice command later |
| `agent_workspace/` jail | Separate from `guest_sessions/work/` — do not merge |

**Verbal triggers (future):** Like `[DEVICE_SWITCH]`, optional tag e.g.
`[GUEST:library_pc]` — only after server-side session exists; not v1.

---

## 11. NOT built (do not claim)

- Any `guest_agent/` code, routes, or tests
- USB portable image
- Guest UI page
- macOS / Linux executor
- Integration with ESP32 firmware
- Automatic pairing when USB inserted without user click
- Ivy-only or shard-specific guest personas (all shards may use guest tools when session active)

---

## 12. Agent editing rules

1. **Discuss before coding** — 十分 prefers slice-by-slice review (G1 → G2 → …).
2. **No `shards/Ivy/` edits** for guest infrastructure unless explicitly approved.
3. New logic → `core/guest_*.py` + optional top-level `guest_agent/` client package.
4. Routes → `app.py`; verify file ends with `app.run(...)` (truncation bug).
5. Runtime state → `shared_state/guest_sessions/` (gitignore); add pattern to `.gitignore`.
6. Tests → pure session/path logic in `tests/` without importing Flask where possible
   (same pattern as `core/tag_parsing.py`).
7. Never weaken confirm gate for guest tools “to make demo easier.”

---

## 13. Test checklist (when built)

**G1 — connect**
1. Home `run.bat` up; tunnel or LAN reachable
2. Run guest client on second machine with pairing token
3. Heartbeat visible in `sessions.json`

**G2 — command**
4. From home agent task: `guest_run` → `dir` on guest Desktop → stdout in reply
5. Command outside `scope_roots` → refused on guest, error string to shard

**G3 — files**
6. Read small txt on guest → appears under `work/{slug}/incoming/`
7. Write outgoing file → file appears on guest path
8. Session end → executor exits; reconnect fails without new pair

**G4 — ethics demo**
9. Guest owner Deny → no session
10. Active session shows tray/banner; End → audit JSONL complete

---

## 14. Portfolio framing (NTU Apply AI / industry demo)

**Title angle:** *Consent-governed distributed companion agent: home cognitive server,
wearable interface, and ephemeral cross-machine tool execution.*

**90-second demo script:**
1. Pet on desk; home server running; plaza/schedule visible in background.
2. Library PC: 十分 asks friend; friend clicks **Allow**.
3. 十分 tells Ivy: “在这台电脑 D 盘建 workspace，列出目录。”
4. Live stdout in chat; folder exists on guest; audit log on laptop.
5. End session; guest UI gone; work folder on laptop for review.

**Evaluation metrics (optional research):** task success rate on N scripted guest ops,
latency p50/p95, consent flow comprehension (1–2 user study friends).

---

## 15. Open questions (for 十分 — mark decisions inline)

- [ ] **Guest chat UI:** reuse full `index.html` in iframe vs minimal `/guest/chat` page?
- [ ] **Confirm clicks:** approve on home laptop only, guest screen only, or both?
- [ ] **Default scope_roots:** whole user profile vs picker at Allow time?
- [ ] **Session naming:** 十分 names guest at pair time vs auto hostname?
- [ ] **Memory:** do guest-assisted turns log to `memory_logs.json` as normal chat, or
  tagged `[guest:library_pc]` in the user line?
- [ ] **Priority vs ESP32 pet Phase 2:** firmware first, or G1–G3 on two laptops first?

---

## 16. Reference links inside repo

| File | Relevance |
|------|-----------|
| `core/agent_tools.py` | Local tool shelf pattern |
| `core/agent_loop.py` | Confirm gate, task memory rule |
| `core/mcp_client.py` | Dynamic tool registration pattern |
| `webui_public/app.py` | Routes, tunnel, `source:"call"` / `"pet"` brevity |
| `pet_v0_design.md` | Embodied device; shared “home server brain” story |
| `assemble_pet_device.txt` | Hardware; future USB composite optional |

---

*Last updated: 2026-06-27 — initial design from owner spec.*
