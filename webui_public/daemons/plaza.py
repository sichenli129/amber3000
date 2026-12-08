"""
daemons/plaza.py — the Shard Plaza autonomous "heartbeat" (P3a).

Extracted from app.py (2026-07, refactor step 5). One long-running loop:
  plaza_scheduler_loop()  when the 自动 toggle is on, roll a random delay
                          (1min–4h), wait it out (responsive to toggle-off),
                          fire ONE plaza thread (a random shard posts + everyone
                          reacts via spark()), then re-roll. Idles in a light
                          poll while the toggle is off.

The pending timer is IN-MEMORY only: shutting down mid-wait just drops it —
next launch rolls fresh, no backlog, no catch-up. Generation holds _session_lock
so an auto-post can't race a live /api/chat stream. The toggle flag lives in
state._PLAZA_AUTO (flipped by routes/plaza.py; loaded from disk in start_runtime).
"""

import time
import random

import state
from state import _session_lock
from core import plaza_minds as _plaza_minds


def plaza_scheduler_loop():
    """Roll 1min–4h → wait (responsive to toggle-off) → spark → repeat.
    Idles in a light poll while the toggle is off."""
    while True:
        if not state._PLAZA_AUTO:
            time.sleep(20)
            continue
        delay = random.randint(state._PLAZA_AUTO_MIN_SEC, state._PLAZA_AUTO_MAX_SEC)
        print(f"[plaza-auto] next post in ~{delay // 60} min", flush=True)
        waited = 0
        while waited < delay and state._PLAZA_AUTO:
            time.sleep(min(20, delay - waited))
            waited += 20
        if not state._PLAZA_AUTO:          # toggled off during the wait → drop it
            continue
        try:
            with _session_lock:
                _plaza_minds.spark()
        except Exception as e:
            print(f"[plaza-auto] spark failed: {e}", flush=True)
