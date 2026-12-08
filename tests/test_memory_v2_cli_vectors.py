"""The owner's meaning-search commands (Stage 4).

Synthetic data in a temporary home only; never shared_state/. The real
embedder is replaced by memory_system's deterministic fake, so nothing is
downloaded or sent anywhere.
"""

import unittest
import uuid
from unittest import mock

from core.memory_v2 import vector_commands
from core.memory_v2.embedders import write_choice
from core.memory_v2.identity import shard_agent_actor
from memory_system import MemoryStore
from memory_system.tests.fake_embedder import HashingEmbedder
from tests.memory_v2_clikit import CliTestBase


class VectorCliTests(CliTestBase):
    def setUp(self):
        super().setUp()
        self.run_cli("init")
        self.fake = HashingEmbedder(synonyms={"latte": "coffee", "咖啡": "coffee"})
        patcher = mock.patch.object(vector_commands, "build_embedder",
                                    lambda choice: self.fake)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.ids = {}
        for shard, text in (("Ivy", "Ivy记得十分每天早上点一杯latte"),
                            ("Nomi", "Nomi likes the red bicycle")):
            actor = shard_agent_actor(shard)
            with MemoryStore(self.paths.database) as store:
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

    def test_without_a_chosen_embedder_meaning_search_is_off(self):
        code, out = self.run_cli("embedder")
        self.assertEqual(code, 0)
        self.assertIn("none chosen", out)
        code, out = self.run_cli("vsearch", "咖啡")
        self.assertEqual(code, 1)
        self.assertIn("No embedder chosen", out)

    def test_choosing_an_embedder_needs_the_console_code(self):
        code, out = self.run_cli("embedder-use", "dashscope-v4", human=False)
        self.assertEqual(code, 1)
        self.assertIn("Refused", out)
        code, out = self.run_cli("embedder-use", "dashscope-v4")
        self.assertEqual(code, 0)
        code, out = self.run_cli("embedder")
        self.assertIn("memory text is sent there", out)

    def test_embed_warns_that_text_leaves_the_pc_then_asks(self):
        write_choice(self.paths, "dashscope-v4")
        code, out = self.run_cli("embed", human=False)
        self.assertEqual(code, 1)
        self.assertEqual(self.fake.documents_seen, [])
        code, out = self.run_cli("embed", answer="WRONG")
        self.assertEqual(code, 1)
        self.assertIn("TEXT WILL BE SENT", self.console.text)
        self.assertEqual(self.fake.documents_seen, [])
        code, out = self.run_cli("embed")
        self.assertEqual(code, 0)
        self.assertIn("Embedded 2", out)
        code, out = self.run_cli("embed")
        self.assertIn("Nothing to do", out)

    def test_local_embed_says_no_text_leaves(self):
        write_choice(self.paths, "local-qwen3-0.6b")
        self.run_cli("embed")
        self.assertIn("no memory text leaves it", self.console.text)

    def test_vsearch_is_read_only_and_respects_the_shards_scope(self):
        write_choice(self.paths, "local-qwen3-0.6b")
        self.run_cli("embed")
        code, out = self.run_cli("vsearch", "咖啡", "--limit", "1", "--min-score", "-1",
                                 human=False)
        self.assertEqual(code, 0)
        self.assertIn(self.ids["Ivy"][:8], out)
        code, out = self.run_cli("vsearch", "咖啡", "--as", "Nomi", "--min-score", "-1",
                                 human=False)
        self.assertNotIn(self.ids["Ivy"][:8], out)
        self.assertIn(self.ids["Nomi"][:8], out)

    def test_vsearch_applies_the_presets_calibrated_threshold(self):
        write_choice(self.paths, "local-qwen3-0.6b")  # min_score 0.46
        self.run_cli("embed")
        code, out = self.run_cli("vsearch", "volcano eruption")
        self.assertIn("No matches. (scores below 0.46 are hidden", out)
        code, out = self.run_cli("vsearch", "volcano eruption", "--min-score", "-1")
        self.assertIn(self.ids["Ivy"][:8], out)

    def test_vsearch_reports_memories_without_vectors(self):
        write_choice(self.paths, "local-qwen3-0.6b")
        code, out = self.run_cli("vsearch", "咖啡")
        self.assertIn("No matches.", out)
        self.assertIn("2 eligible memory(ies) have no vector yet", out)

    def test_drop_embeddings_is_gated(self):
        write_choice(self.paths, "local-qwen3-0.6b")
        self.run_cli("embed")
        code, out = self.run_cli("drop-embeddings", self.fake.key, human=False)
        self.assertEqual(code, 1)
        code, out = self.run_cli("drop-embeddings", self.fake.key)
        self.assertIn("Deleted 2 vector(s)", out)


if __name__ == "__main__":
    unittest.main()
