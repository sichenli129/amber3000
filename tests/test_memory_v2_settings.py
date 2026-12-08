"""Memory v2 settings added in Stage 6: chat recall mode and owner timezone.

(The on/off switch itself is covered in test_memory_v2_cli.py.)
Temporary home only; never shared_state/.
"""

import json
import os
import unittest
from datetime import datetime, timedelta, timezone

from core.memory_v2 import owner_time, settings
from tests.memory_v2_clikit import CliTestBase


class RecallModeTests(CliTestBase):
    def test_default_is_off_and_garbage_reads_as_off(self):
        self.assertEqual(settings.recall_mode(self.paths), "off")
        os.makedirs(self.home)
        for garbage in ('{"enabled": true, "chat_recall": "ON"}',
                        '{"enabled": true, "chat_recall": true}', "not json"):
            with open(self.paths.settings, "w", encoding="utf-8") as fh:
                fh.write(garbage)
            self.assertEqual(settings.recall_mode(self.paths), "off")

    def test_the_mode_needs_the_main_switch(self):
        settings.set_recall_mode(self.paths, "on")
        self.assertEqual(settings.stored_recall_mode(self.paths), "on")
        self.assertEqual(settings.recall_mode(self.paths), "off")     # switch OFF
        settings.set_enabled(self.paths, True)
        self.assertEqual(settings.recall_mode(self.paths), "on")
        os.environ["AMBER_MEMORY_V2"] = "off"                          # kill switch
        self.assertEqual(settings.recall_mode(self.paths), "off")

    def test_only_the_three_modes_are_accepted(self):
        with self.assertRaises(ValueError):
            settings.set_recall_mode(self.paths, "always")

    def test_changing_one_setting_keeps_the_others(self):
        settings.set_enabled(self.paths, True)
        settings.set_recall_mode(self.paths, "shadow")
        settings.set_timezone(self.paths, "+08:00")
        settings.set_enabled(self.paths, False)
        with open(self.paths.settings, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh), {"enabled": False, "chat_recall": "shadow",
                                             "timezone": "+08:00"})


class OwnerTimeTests(CliTestBase):
    def test_parse_auto_names_and_offsets(self):
        self.assertIsNone(owner_time.parse_timezone("auto"))
        self.assertIsNone(owner_time.parse_timezone(" AUTO "))
        self.assertEqual(owner_time.parse_timezone("+08:00").utcoffset(None),
                         timedelta(hours=8))
        self.assertEqual(owner_time.parse_timezone("-0530").utcoffset(None),
                         -timedelta(hours=5, minutes=30))
        zone = owner_time.parse_timezone("Asia/Singapore")
        self.assertEqual(datetime(2026, 11, 10, tzinfo=zone).utcoffset(),
                         timedelta(hours=8))

    def test_nonsense_is_rejected(self):
        for bad in ("", "Mars/Olympus", "+25:00", "+08:75", "8", "../../etc/passwd"):
            with self.assertRaises(ValueError, msg=bad):
                owner_time.normalize_timezone(bad)

    def test_owner_now_is_aware_and_follows_the_setting(self):
        instant = datetime(2026, 11, 9, 23, 30, tzinfo=timezone.utc)
        clock = lambda: instant                                   # noqa: E731
        self.assertIsNotNone(owner_time.owner_now(self.paths).tzinfo)   # auto
        settings.set_timezone(self.paths, "Asia/Singapore")
        now = owner_time.owner_now(self.paths, clock=clock)
        self.assertEqual((now.date().isoformat(), now.hour), ("2026-11-10", 7))
        settings.set_timezone(self.paths, "-05:00")
        self.assertEqual(owner_time.owner_now(self.paths, clock=clock).hour, 18)

    def test_a_broken_stored_value_falls_back_to_the_pc_clock(self):
        settings.set_timezone(self.paths, "Mars/Olympus")
        self.assertIsNotNone(owner_time.owner_now(self.paths).tzinfo)


if __name__ == "__main__":
    unittest.main()
