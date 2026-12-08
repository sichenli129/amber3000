"""Procedure approval, corrections, and lifecycle edits.

All data is synthetic.
Run (from the folder that contains memory_system/):
    python -m unittest discover -s memory_system/tests -t . -v
"""

import unittest


from memory_system import (
    AuthorizationError,
    ConflictError,
    StaleWriteError,
    ValidationError,
)
from memory_system.tests.testkit import (
    LLM_IMPOSTER,
    OWNER,
    SYSTEM,
    StoreTestBase,
)


class ProcedureApprovalTests(StoreTestBase):
    def _pending_procedure(self):
        source_id = self.fx.make_source(self.cmd())
        return self.fx.make_memory(
            self.cmd(), source_id, text="Always run tests before committing.",
            memory_type="procedural", subject_type="agent", subject_id="agent-a",
            attributed_to="assistant")

    def test_owner_approval_sets_fields_and_audits(self):
        memory_id = self._pending_procedure()
        cmd = self.cmd()
        self.store.approve_procedure(OWNER, cmd, memory_id=memory_id,
                                     expected_version=1)
        memory = self.store.get_memory(memory_id)
        self.assertEqual(memory.approval_state, "approved")
        self.assertEqual(memory.approved_by, OWNER.actor_id)
        self.assertIsNotNone(memory.approved_at)
        self.assertEqual(memory.row_version, 2)
        ops = self.store.list_operations(transaction_id=cmd)
        self.assertEqual(ops[0].action_type, "approve")
        # Approved procedures become normally visible.
        self.assertEqual([m.id for m in self.store.list_memories()], [memory_id])

    def test_owner_rejection(self):
        memory_id = self._pending_procedure()
        self.store.reject_procedure(OWNER, self.cmd(), memory_id=memory_id,
                                    expected_version=1, reason="not wanted")
        memory = self.store.get_memory(memory_id)
        self.assertEqual(memory.approval_state, "rejected")
        self.assertIsNone(memory.approved_by)
        self.assertEqual(self.store.list_memories(), ())

    def test_system_and_llm_cannot_approve(self):
        memory_id = self._pending_procedure()
        with self.assertRaises(AuthorizationError):
            self.store.approve_procedure(SYSTEM, self.cmd(), memory_id=memory_id,
                                         expected_version=1)
        with self.assertRaises(AuthorizationError):
            self.store.approve_procedure(LLM_IMPOSTER, self.cmd(),
                                         memory_id=memory_id, expected_version=1)
        self.assertEqual(self.store.get_memory(memory_id).approval_state, "pending")

    def test_non_procedural_and_already_decided_rejected(self):
        source_id, memory_id = self.fx.make_source(self.cmd()), None
        memory_id = self.fx.make_memory(self.cmd(), source_id)
        with self.assertRaises(ValidationError):
            self.store.approve_procedure(OWNER, self.cmd(), memory_id=memory_id,
                                         expected_version=1)
        procedure = self._pending_procedure()
        self.store.approve_procedure(OWNER, self.cmd(), memory_id=procedure,
                                     expected_version=1)
        with self.assertRaises(ConflictError):
            self.store.approve_procedure(OWNER, self.cmd(), memory_id=procedure,
                                         expected_version=2)


class CorrectionTests(StoreTestBase):
    def test_typo_correction_same_uuid_new_hash_and_version(self):
        source_id = self.fx.make_source(self.cmd())
        memory_id = self.fx.make_memory(self.cmd(), source_id,
                                        text="Test-Owner studys at University A.")
        old = self.store.get_memory(memory_id)
        cmd = self.cmd()
        self.store.correct_memory_text(
            OWNER, cmd, memory_id=memory_id,
            new_text="Test-Owner studies at University A.",
            expected_version=1, reason="typo: studys -> studies")
        new = self.store.get_memory(memory_id)
        self.assertEqual(new.id, old.id)
        self.assertEqual(new.text, "Test-Owner studies at University A.")
        self.assertNotEqual(new.content_hash, old.content_hash)
        self.assertEqual(new.row_version, 2)
        ops = self.store.list_operations(transaction_id=cmd)
        self.assertEqual(ops[0].action_type, "correct")
        self.assertEqual(ops[0].reason, "typo: studys -> studies")
        # Snapshots carry hashes, never raw text.
        self.assertNotIn("studys", ops[0].before_json or "")
        self.assertNotIn("studies", ops[0].after_json or "")

    def test_correction_requires_reason_and_fresh_version(self):
        source_id, memory_id = self.fx.source_and_memory(self.cmd(), self.cmd())
        with self.assertRaises(ValidationError):
            self.store.correct_memory_text(OWNER, self.cmd(), memory_id=memory_id,
                                           new_text="x", expected_version=1,
                                           reason="")
        with self.assertRaises(StaleWriteError):
            self.store.correct_memory_text(OWNER, self.cmd(), memory_id=memory_id,
                                           new_text="Corrected.",
                                           expected_version=7,
                                           reason="stale attempt")

    def test_metadata_update_validates_final_state(self):
        source_id, memory_id = self.fx.source_and_memory(self.cmd(), self.cmd())
        cmd = self.cmd()
        self.store.update_memory_metadata(
            OWNER, cmd, memory_id=memory_id,
            changes={"epistemic_status": "verified", "event_status": "confirmed"},
            expected_version=1, reason="synthetic verification")
        memory = self.store.get_memory(memory_id)
        self.assertEqual(memory.epistemic_status, "verified")
        self.assertEqual(memory.row_version, 2)
        # Forbidden fields and invalid final states are rejected.
        with self.assertRaises(ValidationError):
            self.store.update_memory_metadata(
                OWNER, self.cmd(), memory_id=memory_id,
                changes={"text": "sneaky rewrite"}, expected_version=2)
        with self.assertRaises(ValidationError):
            self.store.update_memory_metadata(
                OWNER, self.cmd(), memory_id=memory_id,
                changes={"scope_type": "agent_private"},  # no agent_id
                expected_version=2)
        with self.assertRaises(ValidationError):
            self.store.update_memory_metadata(
                OWNER, self.cmd(), memory_id=memory_id,
                changes={}, expected_version=2)

    def test_scope_correction_with_agent(self):
        source_id, memory_id = self.fx.source_and_memory(self.cmd(), self.cmd())
        self.store.update_memory_metadata(
            OWNER, self.cmd(), memory_id=memory_id,
            changes={"scope_type": "agent_private", "agent_id": "Agent-A"},
            expected_version=1, reason="was recorded with the wrong scope")
        memory = self.store.get_memory(memory_id)
        self.assertEqual((memory.scope_type, memory.agent_id),
                         ("agent_private", "Agent-A"))


class LifecycleTests(StoreTestBase):
    def test_archive_and_unarchive(self):
        source_id, memory_id = self.fx.source_and_memory(self.cmd(), self.cmd())
        self.store.archive_memory(OWNER, self.cmd(), memory_id=memory_id,
                                  expected_version=1)
        self.assertEqual(self.store.list_memories(), ())
        archived = self.store.list_memories(include_archived=True)
        self.assertEqual([m.id for m in archived], [memory_id])
        self.store.unarchive_memory(OWNER, self.cmd(), memory_id=memory_id,
                                    expected_version=2)
        self.assertEqual([m.id for m in self.store.list_memories()], [memory_id])

    def test_soft_delete_restore_roundtrip_preserves_dependencies(self):
        source_id, memory_id = self.fx.source_and_memory(self.cmd(), self.cmd())
        self.store.soft_delete_memory(OWNER, self.cmd(), memory_id=memory_id,
                                      expected_version=1, reason="synthetic")
        self.assertEqual(self.store.list_memories(), ())
        # Evidence and source survive soft deletion.
        self.assertEqual(len(self.store.list_memory_sources(memory_id)), 1)
        self.store.get_source(source_id)
        self.store.restore_memory(OWNER, self.cmd(), memory_id=memory_id,
                                  expected_version=2)
        restored = self.store.get_memory(memory_id)
        self.assertIsNone(restored.deleted_at)
        self.assertEqual(restored.row_version, 3)

    def test_double_lifecycle_transitions_rejected(self):
        source_id, memory_id = self.fx.source_and_memory(self.cmd(), self.cmd())
        self.store.soft_delete_memory(OWNER, self.cmd(), memory_id=memory_id,
                                      expected_version=1, reason="synthetic")
        with self.assertRaises(ConflictError):
            self.store.soft_delete_memory(OWNER, self.cmd(), memory_id=memory_id,
                                          expected_version=2, reason="again")
        with self.assertRaises(ConflictError):
            self.store.archive_memory(OWNER, self.cmd(), memory_id=memory_id,
                                      expected_version=2)
        self.store.restore_memory(OWNER, self.cmd(), memory_id=memory_id,
                                  expected_version=2)
        with self.assertRaises(ConflictError):
            self.store.restore_memory(OWNER, self.cmd(), memory_id=memory_id,
                                      expected_version=3)

    def test_set_and_clear_expiration(self):
        source_id, memory_id = self.fx.source_and_memory(self.cmd(), self.cmd())
        self.store.set_expiration(OWNER, self.cmd(), memory_id=memory_id,
                                  expires_at="2030-01-01T13:00:00+00:00",
                                  expected_version=1)
        self.fx.clock.tick(2 * 3600)
        self.assertEqual(self.store.list_memories(), ())
        self.store.set_expiration(OWNER, self.cmd(), memory_id=memory_id,
                                  expires_at=None, expected_version=2)
        self.assertEqual(len(self.store.list_memories()), 1)


if __name__ == "__main__":
    unittest.main()
