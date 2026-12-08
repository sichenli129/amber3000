"""Owner review commands: deletion requests and agents' supersessions.

Every test uses a temporary home folder; none touches shared_state/.
Run: python -m unittest discover -s tests -t . -v
"""

import unittest
import uuid

from core.memory_v2.identity import shard_agent_actor
from memory_system import MemoryStore
from tests.memory_v2_clikit import CliTestBase


class DeletionRequestCommandTests(CliTestBase):
    def setUp(self):
        super().setUp()
        self.run_cli("init")

    def test_requests_listed_and_soft_approval(self):
        mem, req = self.seed_request()
        code, out = self.run_cli("requests")
        self.assertIn(req.id, out)
        self.assertIn("by Ivy", out)
        code, out = self.run_cli("approve", req.id, "--reason", "owner agreed")
        self.assertEqual(code, 0)
        self.assertIn("Approved", out)
        with MemoryStore(self.paths.database) as store:
            self.assertIsNotNone(store.get_memory(mem, include_hidden=True).deleted_at)
            self.assertEqual(store.get_deletion_request(req.id).status, "approved")

    def test_typed_confirmation_required(self):
        mem, req = self.seed_request()
        code, out = self.run_cli("approve", req.id, "--reason", "maybe", answer="no")
        self.assertEqual(code, 1)
        self.assertIn("Cancelled", out)
        with MemoryStore(self.paths.database) as store:
            self.assertEqual(store.get_deletion_request(req.id).status, "pending")

    def test_hard_delete_approval_warns_about_backups(self):
        mem, req = self.seed_request(action="hard_delete")
        self.run_cli("backup")
        code, out = self.run_cli("approve", req.id, "--reason", "erase it")
        self.assertEqual(code, 0)
        self.assertIn("PERMANENT", out)
        self.assertIn("backup(s) still contain this memory", out)

    def test_reject_and_reject_agent(self):
        mem, req = self.seed_request()
        code, out = self.run_cli("reject", req.id)
        self.assertIn("visible again", out)
        mem2, req2 = self.seed_request(text="Another synthetic fact.")
        code, out = self.run_cli("reject-agent", "Ivy")
        self.assertIn("Rejected 1 request(s) from Ivy", out)

    def test_memories_listing_hides_pending_unless_all(self):
        mem, req = self.seed_request()
        code, out = self.run_cli("memories")
        self.assertIn("No memories", out)
        code, out = self.run_cli("memories", "--all")
        self.assertIn(mem[:8], out)


class SupersessionReviewCommandTests(CliTestBase):
    """Round 2, R4: the owner can review agents' supersessions read-only."""

    def test_supersessions_lists_agent_edits_safely(self):
        self.run_cli("init")
        ivy = shard_agent_actor("Ivy")
        with MemoryStore(self.paths.database) as store:
            src = store.create_source(ivy, str(uuid.uuid4()), source_type="conversation",
                                      speaker_role="user", content="Beijing.",
                                      ).outcome_ids("source")[0]
            old = store.create_memory(
                ivy, str(uuid.uuid4()), text="Owner lives in Beijing.",
                memory_type="semantic", subject_type="user", subject_id="owner",
                attributed_to="user", scope_type="shared", content_mode="factual",
                epistemic_status="asserted", event_status="not_applicable",
                evidence=[(src, "primary")]).outcome_ids("memory")[0]
            store.supersede_memory(
                ivy, str(uuid.uuid4()), old_memory_id=old, expected_old_version=1,
                text="Owner lives on the Moon.\x1b[2K", memory_type="semantic",
                subject_type="user", subject_id="owner", attributed_to="user",
                scope_type="shared", content_mode="factual",
                epistemic_status="asserted", event_status="not_applicable",
                evidence=[(src, "primary")])
        code, out = self.run_cli("supersessions", human=False)  # read-only
        self.assertEqual(code, 0)
        self.assertIn("by Ivy", out)
        self.assertIn("Owner lives in Beijing.", out)
        self.assertIn("Owner lives on the Moon.", out)
        self.assertNotIn("\x1b[", out)  # no raw escape reaches stdout


class ReplacementDeletionPreviewTests(CliTestBase):
    """Stage 3 review H2: soft-deleting a replacement brings the older
    version back, so the approval preview says so."""

    def test_preview_warns_and_the_older_version_returns(self):
        self.run_cli("init")
        old, req = self.seed_request(text="The meeting room is B12.")
        ivy = shard_agent_actor("Ivy")
        with MemoryStore(self.paths.database) as store:
            store.withdraw_deletion_request(ivy, str(uuid.uuid4()), request_id=req.id)
            src = store.list_memory_sources(old)[0].source_id
            new = store.supersede_memory(
                ivy, str(uuid.uuid4()), old_memory_id=old, expected_old_version=1,
                text="The meeting room is C3.", memory_type="semantic",
                subject_type="user", subject_id="owner", attributed_to="user",
                scope_type="shared", content_mode="factual", epistemic_status="asserted",
                event_status="not_applicable", evidence=[(src, "primary")],
            ).outcome_ids("memory")[0]
            req2 = store.request_deletion(ivy, str(uuid.uuid4()), memory_id=new,
                                          action="soft_delete", reason="incorrect")
        code, out = self.run_cli("approve", req2.id, "--reason", "wrong correction")
        self.assertEqual(code, 0)
        self.assertIn("older version becomes current again", out)
        with MemoryStore(self.paths.database) as store:
            self.assertEqual([m.id for m in store.list_memories()], [old])


if __name__ == "__main__":
    unittest.main()
