"""The owner's read-only `recall` inspection command (Stage 5).

Synthetic data in a temporary home only; never shared_state/. The real
embedder is replaced by memory_system's deterministic fake.
"""

import unittest
import uuid
from unittest import mock

from core.memory_v2 import recall_commands
from core.memory_v2.embedders import write_choice
from core.memory_v2.identity import shard_agent_actor
from memory_system import MemoryStore
from memory_system.tests.fake_embedder import HashingEmbedder
from tests.memory_v2_clikit import CliTestBase

NOW = "2026-11-10T12:00:00+08:00"


class RecallCliTests(CliTestBase):
    def setUp(self):
        super().setUp()
        self.run_cli("init")
        self.fake = HashingEmbedder(synonyms={"latte": "coffee", "咖啡": "coffee"})
        patcher = mock.patch.object(recall_commands, "build_embedder",
                                    lambda choice: self.fake)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.ids = {}
        for shard, text in (("Ivy", "Ivy记得十分每天早上点一杯latte"),
                            ("Nomi", "Nomi helped plan the Penang trip")):
            actor = shard_agent_actor(shard)
            with MemoryStore(self.paths.database, embedder=self.fake) as store:
                src = store.create_source(
                    actor, str(uuid.uuid4()), source_type="conversation",
                    speaker_role="user", content=text, channel="web",
                    agent_id=shard).outcome_ids("source")[0]
                self.ids[shard] = store.create_memory(
                    actor, str(uuid.uuid4()), text=text, memory_type="episodic",
                    subject_type="agent", subject_id=shard, attributed_to="assistant",
                    scope_type="agent_private", agent_id=shard,
                    content_mode="factual", epistemic_status="asserted",
                    event_status="completed", evidence=[(src, "primary")],
                ).outcome_ids("memory")[0]
                store.sync_embeddings()

    def recall(self, *argv, **kwargs):
        return self.run_cli("recall", *argv, "--now", NOW, **kwargs)

    def test_it_is_read_only_and_runs_without_a_console(self):
        write_choice(self.paths, "local-qwen3-0.6b")
        with MemoryStore(self.paths.database) as store:
            before = len(store.list_operations(limit=1000))
        code, out = self.recall("咖啡", "--as", "Ivy", "--min-score", "0.2", human=False)
        self.assertEqual(code, 0)
        self.assertIn("Route: search", out)
        self.assertIn("Searched by: fulltext + vector", out)
        self.assertIn(self.ids["Ivy"][:8], out)
        self.assertIn("tokens", out)
        with MemoryStore(self.paths.database) as store:
            self.assertEqual(len(store.list_operations(limit=1000)), before)

    def test_it_shows_only_the_named_shards_memories(self):
        write_choice(self.paths, "local-qwen3-0.6b")
        code, out = self.recall("Penang trip latte", "--as", "Ivy", "--min-score", "-1")
        self.assertIn(self.ids["Ivy"][:8], out)
        self.assertNotIn(self.ids["Nomi"][:8], out)
        self.assertNotIn("Penang", out.split("Route:")[1])
        code, out = self.recall("Penang trip", "--as", "Nomi", "--min-score", "-1")
        self.assertIn(self.ids["Nomi"][:8], out)

    def test_small_talk_and_nothing_found(self):
        write_choice(self.paths, "local-qwen3-0.6b")
        code, out = self.recall("哈哈哈", "--as", "Ivy")
        self.assertEqual(code, 0)
        self.assertIn("Route: no search", out)
        code, out = self.recall("volcano eruption", "--as", "Ivy", "--min-score", "0.9")
        self.assertIn("No memory would be added", out)

    def test_the_route_is_explained(self):
        write_choice(self.paths, "local-qwen3-0.6b")
        code, out = self.recall("上周以前喝什么咖啡", "--as", "Ivy", "--min-score", "-1")
        self.assertIn("older versions: yes", out)
        self.assertIn("2026-11-02 to 2026-11-09", out)

    def test_without_an_embedder_it_searches_by_words_and_says_so(self):
        code, out = self.recall("latte", "--as", "Ivy")
        self.assertEqual(code, 0)
        self.assertIn("no_embedder", out)
        self.assertIn(self.ids["Ivy"][:8], out)

    def test_bad_arguments(self):
        code, out = self.run_cli("recall", "latte", "--as", "Ivy", "--now", "2026-11-10")
        self.assertEqual(code, 1)
        self.assertIn("timezone", out)
        with self.assertRaises(SystemExit):          # --as is required
            self.run_cli("recall", "latte")

    def test_an_uninitialised_home_is_reported(self):
        self.run_cli("start-over", "--confirm", "START OVER")
        code, out = self.recall("latte", "--as", "Ivy")
        self.assertEqual(code, 1)
        self.assertIn("not healthy", out)


if __name__ == "__main__":
    unittest.main()
