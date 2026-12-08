"""The owner's `add` command (Stage 6): memories written by hand.

Synthetic data in a temporary home only; never shared_state/.
"""

import os
import unittest

from core.memory_v2.identity import shard_agent_actor
from memory_system import MemoryStore
from tests.memory_v2_clikit import CliTestBase


class AddCliTests(CliTestBase):
    def setUp(self):
        super().setUp()
        self.run_cli("init")

    def memories(self):
        with MemoryStore(self.paths.database) as store:
            return store.list_memories(limit=1000)

    def test_add_needs_the_owner_at_the_console(self):
        code, out = self.run_cli("add", "The owner likes oolong tea.", human=False)
        self.assertEqual(code, 1)
        self.assertIn("Refused", out)
        code, out = self.run_cli("add", "The owner likes oolong tea.", answer="WRONG")
        self.assertEqual(code, 1)
        self.assertEqual(self.memories(), ())

    def test_one_shared_fact_with_its_own_source_and_preview(self):
        code, out = self.run_cli("add", "The owner likes oolong tea.")
        self.assertEqual(code, 0)
        self.assertIn("The owner likes oolong tea.", self.console.text)   # preview
        self.assertIn("Run `embed`", out)
        (memory,) = self.memories()
        self.assertEqual((memory.scope_type, memory.memory_type, memory.subject_id),
                         ("shared", "semantic", "owner"))
        with MemoryStore(self.paths.database) as store:
            operations = store.list_operations(limit=100)
            self.assertEqual({op.actor_type for op in operations
                              if op.action_type != "migrate"}, {"owner"})
            for shard in ("Ivy", "Nomi"):                  # every shard may read it
                view = store.agent_view(shard_agent_actor(shard))
                self.assertEqual(len(view.search("oolong")), 1)

    def test_a_private_memory_is_seen_by_that_shard_only(self):
        self.run_cli("add", "Ivy promised a bedtime reminder.", "--private-to", "Ivy")
        with MemoryStore(self.paths.database) as store:
            self.assertEqual(len(store.agent_view(shard_agent_actor("Ivy"))
                                 .search("bedtime")), 1)
            self.assertEqual(len(store.agent_view(shard_agent_actor("Nomi"))
                                 .search("bedtime")), 0)

    def test_a_dated_event(self):
        code, out = self.run_cli("add", "主人在滨海湾跑了十公里。", "--event", "2026-11-09")
        self.assertEqual(code, 0)
        (memory,) = self.memories()
        self.assertEqual((memory.memory_type, memory.event_status,
                          memory.event_time_precision),
                         ("episodic", "completed", "day"))
        self.assertTrue(memory.event_at.startswith("2026-11-09"))

    def test_a_notes_file_and_duplicates(self):
        self.run_cli("add", "The owner likes oolong tea.")
        notes = os.path.join(self.tmp.name, "notes.txt")
        with open(notes, "w", encoding="utf-8") as fh:
            fh.write("# my notes\n\nThe owner likes oolong tea.\n"
                     "主人不吃香菜。\n[2026-11-07] The owner submitted assignment 3.\n"
                     "主人不吃香菜。\n")
        code, out = self.run_cli("add", "--file", notes)
        self.assertEqual(code, 0)
        self.assertIn("Added 2 memory(ies)", out)
        self.assertIn("2 skipped", out)
        self.assertEqual(len(self.memories()), 3)
        code, out = self.run_cli("add", "--file", notes)       # nothing new
        self.assertIn("Nothing to add", out)

    def test_bad_input_changes_nothing(self):
        notes = os.path.join(self.tmp.name, "notes.txt")
        with open(notes, "w", encoding="utf-8") as fh:
            fh.write("[2026-13-40] not a date\n")
        for argv in (("add",), ("add", "text", "--file", notes), ("add", "--file", notes),
                     ("add", "text", "--event", "yesterday"),
                     ("add", "text", "--private-to", "not a shard!"),
                     ("add", "text", "--private-to", "ivy"),      # case matters
                     ("add", "--file", os.path.join(self.tmp.name, "missing.txt"))):
            code, out = self.run_cli(*argv)
            self.assertEqual(code, 1, argv)
            self.assertIn("Cannot add", out)
        self.assertEqual(self.memories(), ())


if __name__ == "__main__":
    unittest.main()
