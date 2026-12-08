"""The owner's chat-integration commands (Stage 6): chat-recall, timezone,
recall-log, and their lines in `status`.

Synthetic data in a temporary home only; never shared_state/.
"""

import unittest

from core.memory_v2 import recall_log, settings
from memory_system import MemoryStore
from tests.memory_v2_clikit import CliTestBase


class ChatCliTests(CliTestBase):
    def setUp(self):
        super().setUp()
        self.run_cli("init")

    def test_chat_recall_is_gated_and_reminds_about_the_switch(self):
        code, out = self.run_cli("chat-recall", "shadow", human=False)
        self.assertEqual(code, 1)
        self.assertEqual(settings.stored_recall_mode(self.paths), "off")
        code, out = self.run_cli("chat-recall", "shadow")
        self.assertEqual(code, 0)
        self.assertIn("main switch is OFF", out)
        self.assertEqual(settings.recall_mode(self.paths), "off")
        self.run_cli("enable")
        self.assertEqual(settings.recall_mode(self.paths), "shadow")
        with self.assertRaises(SystemExit):
            self.run_cli("chat-recall", "always")

    def test_status_shows_the_mode_and_the_timezone(self):
        code, out = self.run_cli("status")
        self.assertIn("Chat recall:  off", out)
        self.assertIn("Timezone:     auto", out)
        self.run_cli("chat-recall", "on")
        code, out = self.run_cli("status")
        self.assertIn("Chat recall:  on (not in effect: the switch is OFF)", out)

    def test_timezone_is_gated_and_validated(self):
        code, out = self.run_cli("timezone", "Asia/Singapore", human=False)
        self.assertEqual(code, 1)
        code, out = self.run_cli("timezone", "Mars/Olympus")
        self.assertEqual(code, 1)
        self.assertIn("Not changed", out)
        self.assertEqual(settings.stored_timezone(self.paths), "auto")
        code, out = self.run_cli("timezone", "Asia/Singapore")
        self.assertEqual(code, 0)
        self.assertIn("+0800", out)
        code, out = self.run_cli("status")
        self.assertIn("Timezone:     Asia/Singapore", out)

    def test_recall_log_looks_text_up_and_survives_deletion(self):
        code, out = self.run_cli("recall-log", human=False)
        self.assertEqual(code, 0)
        self.assertIn("No chat recall", out)
        self.run_cli("add", "The owner likes oolong tea.")
        with MemoryStore(self.paths.database) as store:
            memory_id = store.list_memories()[0].id
        recall_log.append(self.paths, {
            "at": "2026-11-14T10:00:00+08:00", "shard": "Ivy", "channel": "web",
            "mode": "shadow", "outcome": "shadow", "route": "search", "tokens": 9,
            "ms": 270, "memories": [
                {"id": memory_id, "why": "match", "score": 0.61, "tokens": 9},
                {"id": "00000000-0000-4000-8000-000000000000", "why": "match"},
                {"id": "\x1b[2Jnot-an-id", "why": "match"}]})
        code, out = self.run_cli("recall-log", human=False)
        self.assertEqual(code, 0)
        self.assertIn("shadow", out)
        self.assertIn("The owner likes oolong tea.", out)
        self.assertIn("no longer in the database", out)
        self.assertNotIn("\x1b", out)


if __name__ == "__main__":
    unittest.main()
