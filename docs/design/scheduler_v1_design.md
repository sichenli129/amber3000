# Ivy's Scheduler v1 — design

Status: building 2026-06-12. Ivy's 日程 system — a persistent schedule that
CALLs 十分 to keep him punctual. Ivy is the sole writer; all shards may read.

## Decisions (locked)
- **Recurrence:** daily / weekly (ISO days 1=Mon…7=Sun) / once. (One-time is the
  simplest case and included.)
- **No catch-up:** if the PC was off at the reminder time, it's missed — no stale
  late reminders.
- **Reminder time = call time:** the item's `time` is when Ivy calls; 十分 bakes
  any lead in himself ("提醒我15:55，16点的事").
- **Firing = CALL + the existing 5× nag.** Reuses `_bark_call` +
  `_start_waiting_state` (the waiting-for-pickup retry: up to 5×, 5min apart,
  cancels when 十分 responds). The accountability "did you actually go?" comes free.
- **Ivy is the caller** even if another shard is active (she owns the schedule).

## Storage — `shared_state/schedule.json` (persistent; survives restart)
```
{
  "id": "s_...",
  "title": "健身",
  "time": "15:55",                                   // HH:MM, when Ivy calls
  "recurrence": {"type":"weekly","days":[1,3,5]},     // or daily / once+date
  "note": "16点练腿，别迟到",
  "enabled": true,
  "last_fired": "2026-06-14"                          // date-guard: fire once/day
}
```

## Pieces
- **`core/schedule.py`** — storage + due-logic ONLY (no LLM, no CALL). CRUD +
  `due_items(now)` (enabled, time==now HH:MM, recurrence matches today,
  last_fired≠today) + `mark_fired` (recurring → stamp date; one-time → DELETE).
- **app.py daemon** `_schedule_loop` — wakes every 30s, fires `due_items`, marks
  them. Always on (only fires items 十分 created → safe; no toggle).
- **app.py `_fire_schedule_reminder`** — builds a trigger, runs it through Ivy's
  session for an in-voice opener, strips tags, sets the call opener, `_bark_call`,
  `_start_waiting_state` (the nag).
- **Management routes:** `GET /api/schedule`, `POST /api/schedule/add`,
  `POST /api/schedule/remove`.

## Build slices
- **S1 — the engine.** schedule.py + daemon + CALL firing + routes. Test: add an
  item 2 min out → watch the phone ring + nag. Deterministic, no NL parsing.
- **S2 — Ivy's write path.** ✅ DONE 2026-06-12. The current schedule is injected
  into chat so ALL shards can VIEW it; only **Ivy** gets the WRITE capability +
  tag-processing (sole writer). Ivy adds via `[SCHEDULE]<json array>[/SCHEDULE]`
  and removes via `[SCHEDULE_DEL:id]`, after 十分 approves in chat. Times are
  normalized to zero-padded HH:MM (so they match the daemon's compare); invalid
  items are dropped, not mis-scheduled. Tags are stripped from the shown reply.
- **S3 — viewing + polish.** Other shards see the schedule (context injection);
  a schedule view; cleanup.

## Phase 2 (documented, not built) — cross-shard handoff
A future Code Shard contributes to the schedule NOT by messaging Ivy live, but by
dropping a **proposal** into a pending area (shared-state coordination) and/or a
**handoff tool** (`tell_shard("Ivy", …)` that invokes Ivy's session and returns
her confirmation). Broadcast/POST stays the *awareness* channel, not the command
channel. Build when the Code Shard + a stronger executor model exist.
