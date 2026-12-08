"""
core/schedule.py — Ivy's 日程 (schedule) storage + due-logic.  [Scheduler S1]

Persistent, shared schedule. Ivy is the sole writer (wired in S2); all shards may
read. This module is STORAGE + DUE-LOGIC only — NO LLM and NO CALL. The daemon in
app.py checks due_items() each tick and fires the reminder CALL.

Unlike the plaza's ephemeral timer, the schedule PERSISTS to disk (a weekly plan
must survive restarts). Reminders only fire while the program runs; a reminder
whose time passed while the PC was off is simply missed — no catch-up, by design.

Recurrence shapes:
    {"type": "daily"}
    {"type": "weekly", "days": [1, 3, 5]}   # ISO weekday: 1=Mon … 7=Sun
    {"type": "once",   "date": "2026-06-20"}

Schema (one item):
    {id, title, time:"HH:MM", recurrence, note, enabled, last_fired, created_at}
"""

import json
import os
import threading
import uuid
from datetime import datetime

# A scheduler must run on the MACHINE'S LOCAL wall clock — "4pm" means the
# owner's local 4pm, wherever he physically is (it follows him to China /
# Singapore automatically). Do NOT pin a timezone here: pinning Asia/Shanghai
# made the daemon evaluate times ~12h off from the owner's local clock when he
# was abroad, so reminders never fired. Local naive time matches both the
# owner's intuition and what the UI/PowerShell sets.


# ── Paths ───────────────────────────────────────────────────────────────────
_HERE         = os.path.dirname(os.path.abspath(__file__))
_PROJECT_ROOT = os.path.dirname(_HERE)
SCHEDULE_PATH = os.path.join(_PROJECT_ROOT, "shared_state", "schedule.json")

_LOCK = threading.RLock()


# ── Helpers ─────────────────────────────────────────────────────────────────
def _now() -> datetime:
    return datetime.now()   # local wall clock — see note at top of file


def _new_id() -> str:
    return "s_" + _now().strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:4]


def _load_json(path: str, default):
    if not os.path.exists(path):
        return default
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        print(f"[schedule] WARN: failed to read {os.path.basename(path)}: {e}")
        return default


def _save_json(path: str, data) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)  # atomic


def ensure_schedule() -> None:
    if not os.path.exists(SCHEDULE_PATH):
        _save_json(SCHEDULE_PATH, [])


# ── Access ──────────────────────────────────────────────────────────────────
def load_schedule() -> list:
    with _LOCK:
        return _load_json(SCHEDULE_PATH, [])


def _save_schedule(items: list) -> None:
    with _LOCK:
        _save_json(SCHEDULE_PATH, items)


def list_items() -> list:
    return load_schedule()


def get_item(item_id: str):
    with _LOCK:
        for it in load_schedule():
            if it.get("id") == item_id:
                return it
    return None


# ── Mutations (Ivy is the sole writer; routes call these) ─────────────────────
def add_item(title: str, time: str, recurrence: dict, note: str = "") -> dict:
    item = {
        "id":         _new_id(),
        "title":      (title or "").strip(),
        "time":       (time or "").strip(),          # "HH:MM" — when Ivy calls
        "recurrence": recurrence or {"type": "daily"},
        "note":       (note or "").strip(),
        "enabled":    True,
        "last_fired": None,
        "created_at": _now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    with _LOCK:
        items = load_schedule()
        items.append(item)
        _save_schedule(items)
    return item


def remove_item(item_id: str) -> bool:
    with _LOCK:
        items = load_schedule()
        kept = [it for it in items if it.get("id") != item_id]
        if len(kept) != len(items):
            _save_schedule(kept)
            return True
    return False


def update_item(item_id: str, **changes) -> bool:
    with _LOCK:
        items = load_schedule()
        for it in items:
            if it.get("id") == item_id:
                it.update(changes)
                _save_schedule(items)
                return True
    return False


# ── Due-logic ───────────────────────────────────────────────────────────────
def _recurrence_matches(rec: dict, now: datetime) -> bool:
    t = (rec or {}).get("type")
    if t == "daily":
        return True
    if t == "weekly":
        return now.isoweekday() in (rec.get("days") or [])
    if t == "once":
        return rec.get("date") == now.strftime("%Y-%m-%d")
    return False


def due_items(now: datetime | None = None) -> list:
    """Items that should fire right now: enabled, time == now (HH:MM), recurrence
    matches today, and not already fired today (the last_fired date-guard)."""
    now = now or _now()
    hhmm  = now.strftime("%H:%M")
    today = now.strftime("%Y-%m-%d")
    out = []
    with _LOCK:
        for it in load_schedule():
            if not it.get("enabled", True):
                continue
            if it.get("time") != hhmm:
                continue
            if it.get("last_fired") == today:
                continue
            if not _recurrence_matches(it.get("recurrence"), now):
                continue
            out.append(it)
    return out


def mark_fired(item_id: str, date_str: str | None = None) -> bool:
    """Record that an item just fired. A one-time ('once') item is spent, so it's
    DELETED outright; a recurring (daily/weekly) item is kept and gets its
    last_fired date stamped (the same-day re-fire guard)."""
    date_str = date_str or _now().strftime("%Y-%m-%d")
    with _LOCK:
        items = load_schedule()
        for i, it in enumerate(items):
            if it.get("id") == item_id:
                if (it.get("recurrence") or {}).get("type") == "once":
                    items.pop(i)                  # one-time → spent → remove
                else:
                    it["last_fired"] = date_str    # recurring → keep + date-guard
                _save_schedule(items)
                return True
    return False


# ── Self-test (deterministic; no LLM, no CALL) ────────────────────────────────
if __name__ == "__main__":
    print("[schedule] self-test starting…")
    ensure_schedule()
    _save_schedule([])                       # clean slate for the test

    now  = _now()
    hhmm = now.strftime("%H:%M")
    wd   = now.isoweekday()
    other_wd = (wd % 7) + 1                   # a different weekday

    a = add_item("健身-daily",        hhmm, {"type": "daily"}, "练腿")
    b = add_item("健身-weekly-today", hhmm, {"type": "weekly", "days": [wd]}, "today")
    c = add_item("健身-weekly-other", hhmm, {"type": "weekly", "days": [other_wd]}, "other")
    d = add_item("健身-once-today",   hhmm, {"type": "once", "date": now.strftime("%Y-%m-%d")}, "once")

    due = sorted(it["title"] for it in due_items(now))
    print("  due now:", due)                 # expect daily, once-today, weekly-today (NOT weekly-other)

    mark_fired(a["id"]); mark_fired(b["id"]); mark_fired(d["id"])
    due2 = sorted(it["title"] for it in due_items(now))
    print("  due after mark_fired:", due2)    # expect [] (a,b,d fired; c wrong weekday)

    print("  once removed after fire:", get_item(d["id"]) is None)

    _save_schedule([])                        # cleanup — leave no test items
    print("[schedule] self-test done.")
