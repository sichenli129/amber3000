"""The owner's read-only `search` command (Stage 3).

Synthetic data in a temporary home only; never shared_state/.
"""

import unittest
import uuid

from core.memory_v2.identity import shard_agent_actor
from memory_system import MemoryStore
from tests.memory_v2_clikit import CliTestBase


class SearchCommandTests(CliTestBase):
    def setUp(self):
        super().setUp()
        self.run_cli("init")
        self.ids = {}
        for shard, text in (("Ivy", "Ivy今天说cheesecake太甜了"),
                            ("Nomi", "Nomi heard about the cheesecake too")):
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

    def test_owner_search_sees_every_scope(self):
        code, out = self.run_cli("search", "cheesecake")
        self.assertEqual(code, 0)
        self.assertIn(self.ids["Ivy"][:8], out)
        self.assertIn(self.ids["Nomi"][:8], out)

    def test_as_shard_shows_only_what_that_agent_sees(self):
        code, out = self.run_cli("search", "cheesecake", "--as", "Nomi")
        self.assertEqual(code, 0)
        self.assertIn(self.ids["Nomi"][:8], out)
        self.assertNotIn(self.ids["Ivy"][:8], out)

    def test_chinese_query(self):
        code, out = self.run_cli("search", "太甜")
        self.assertIn(self.ids["Ivy"][:8], out)
        self.assertNotIn(self.ids["Nomi"][:8], out)

    def test_no_matches(self):
        code, out = self.run_cli("search", "volcano")
        self.assertEqual(code, 0)
        self.assertIn("No matches.", out)

    def test_runs_unattended_because_it_is_read_only(self):
        code, out = self.run_cli("search", "cheesecake", human=False)
        self.assertEqual(code, 0)
        self.assertIn(self.ids["Ivy"][:8], out)

    def test_bad_query_reports_an_error(self):
        code, out = self.run_cli("search", "?!")
        self.assertEqual(code, 1)
        self.assertIn("ValidationError", out)


class SearchBeforeInitTests(CliTestBase):
    def test_search_needs_a_healthy_database(self):
        code, out = self.run_cli("search", "tea")
        self.assertEqual(code, 1)
        self.assertIn("not healthy", out)


if __name__ == "__main__":
    unittest.main()
