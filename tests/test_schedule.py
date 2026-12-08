"""tests/test_schedule.py — scheduler due-logic (the #1 Tier-1 target).

Pure, deterministic, and the guard against the recurrence/timezone bug class
that once fired reminders ~12h off. due_items() takes an explicit `now`, so
every assertion here is clock-independent.

SAFETY: setUp redirects schedule.SCHEDULE_PATH to a throwaway temp file, so this
NEVER touches the real shared_state/schedule.json.

Run: python -m unittest discover -s tests -t . -v
"""

import os
import tempfile
import unittest
from datetime import datetime

from core import schedule

# A fixed reference moment used across tests (2026-06-17 14:30 local).
NOW = datetime(2026, 6, 17, 14, 30)
HHMM = NOW.strftime("%H:%M")
TODAY = NOW.strftime("%Y-%m-%d")
WD = NOW.isoweekday()            # this day's ISO weekday (1=Mon..7=Sun)
OTHER_WD = (WD % 7) + 1          # some other weekday


class ScheduleDueLogicTest(unittest.TestCase):
    def setUp(self):
        fd, self.tmp = tempfile.mkstemp(suffix=".json")
        os.close(fd)
        with open(self.tmp, "w", encoding="utf-8") as f:
            f.write("[]")
        self._orig_path = schedule.SCHEDULE_PATH
        schedule.SCHEDULE_PATH = self.tmp     # redirect away from real data

    def tearDown(self):
        schedule.SCHEDULE_PATH = self._orig_path
        try:
            os.unlink(self.tmp)
        except OSError:
            pass

    # ── recurrence matching ──────────────────────────────────────────────────
    def test_daily_matches_any_day(self):
        self.assertTrue(schedule._recurrence_matches({"type": "daily"}, NOW))

    def test_weekly_matches_only_listed_days(self):
        self.assertTrue(schedule._recurrence_matches({"type": "weekly", "days": [WD]}, NOW))
        self.assertFalse(schedule._recurrence_matches({"type": "weekly", "days": [OTHER_WD]}, NOW))

    def test_once_matches_only_its_date(self):
        self.assertTrue(schedule._recurrence_matches({"type": "once", "date": TODAY}, NOW))
        self.assertFalse(schedule._recurrence_matches({"type": "once", "date": "2026-06-18"}, NOW))

    def test_unknown_recurrence_never_matches(self):
        self.assertFalse(schedule._recurrence_matches({"type": "monthly"}, NOW))
        self.assertFalse(schedule._recurrence_matches({}, NOW))

    # ── due_items gating ─────────────────────────────────────────────────────
    def test_due_when_time_and_recurrence_match(self):
        schedule.add_item("练腿", HHMM, {"type": "daily"})
        self.assertIn("练腿", [it["title"] for it in schedule.due_items(NOW)])

    def test_not_due_when_time_differs(self):
        schedule.add_item("早起", "07:00", {"type": "daily"})
        self.assertEqual(schedule.due_items(NOW), [])

    def test_not_due_when_disabled(self):
        it = schedule.add_item("x", HHMM, {"type": "daily"})
        schedule.update_item(it["id"], enabled=False)
        self.assertEqual(schedule.due_items(NOW), [])

    def test_not_due_on_wrong_weekday(self):
        schedule.add_item("x", HHMM, {"type": "weekly", "days": [OTHER_WD]})
        self.assertEqual(schedule.due_items(NOW), [])

    # ── mark_fired behavior ──────────────────────────────────────────────────
    def test_last_fired_guard_blocks_refire_same_day(self):
        it = schedule.add_item("x", HHMM, {"type": "daily"})
        self.assertEqual(len(schedule.due_items(NOW)), 1)
        schedule.mark_fired(it["id"], TODAY)
        self.assertEqual(schedule.due_items(NOW), [])    # same-day guard

    def test_once_is_deleted_after_fire(self):
        it = schedule.add_item("一次性", HHMM, {"type": "once", "date": TODAY})
        schedule.mark_fired(it["id"], TODAY)
        self.assertIsNone(schedule.get_item(it["id"]))   # spent → gone

    def test_recurring_is_kept_and_stamped_after_fire(self):
        it = schedule.add_item("每日", HHMM, {"type": "daily"})
        schedule.mark_fired(it["id"], TODAY)
        kept = schedule.get_item(it["id"])
        self.assertIsNotNone(kept)
        self.assertEqual(kept["last_fired"], TODAY)


if __name__ == "__main__":
    unittest.main()
