"""Stale-write protection and command-ID idempotency.

All data is synthetic.
Run (from the folder that contains memory_system/):
    python -m unittest discover -s memory_system/tests -t . -v
"""

import unittest


from memory_system import (
    AuthorizationError,
    DuplicateCommandError,
    StaleWriteError,
    ValidationError,
)
from memory_system.tests.testkit import (
    LLM_IMPOSTER,
    OWNER,
    StoreTestBase,
)


class ConcurrencyTests(StoreTestBase):
    def test_stale_write_rejected_without_overwrite_or_false_audit(self):
        source_id, memory_id = self.fx.source_and_memory(self.cmd(), self.cmd())
        # Another process moves the record to version 2.
        self.store.update_memory_metadata(
            OWNER, self.cmd(), memory_id=memory_id,
            changes={"epistemic_status": "verified"}, expected_version=1)
        ops_before = len(self.store.list_operations())
        # A stale UI still holding version 1 tries to write.
        with self.assertRaises(StaleWriteError):
            self.store.update_memory_metadata(
                OWNER, self.cmd(), memory_id=memory_id,
                changes={"epistemic_status": "disputed"}, expected_version=1)
        memory = self.store.get_memory(memory_id)
        self.assertEqual(memory.epistemic_status, "verified")  # not overwritten
        self.assertEqual(memory.row_version, 2)
        self.assertEqual(len(self.store.list_operations()), ops_before)

    def test_two_sequential_valid_edits_succeed(self):
        source_id, memory_id = self.fx.source_and_memory(self.cmd(), self.cmd())
        self.store.update_memory_metadata(
            OWNER, self.cmd(), memory_id=memory_id,
            changes={"epistemic_status": "verified"}, expected_version=1)
        self.store.update_memory_metadata(
            OWNER, self.cmd(), memory_id=memory_id,
            changes={"event_status": "confirmed"}, expected_version=2)
        self.assertEqual(self.store.get_memory(memory_id).row_version, 3)


class IdempotencyTests(StoreTestBase):
    def test_identical_retry_returns_committed_receipt_without_duplication(self):
        cmd = self.cmd()
        kwargs = dict(source_type="conversation", speaker_role="user",
                      content="Retry-safe synthetic message.", channel="web")
        first = self.store.create_source(OWNER, cmd, **kwargs)
        retry = self.store.create_source(OWNER, cmd, **kwargs)
        self.assertEqual(retry.transaction_id, first.transaction_id)
        self.assertEqual(retry.command_fingerprint, first.command_fingerprint)
        self.assertEqual(retry.outcome_ids("source"), first.outcome_ids("source"))
        # Only one source and one audit row exist.
        ops = self.store.list_operations(transaction_id=cmd)
        self.assertEqual(len(ops), 1)

    def test_command_id_reuse_with_different_content_rejected(self):
        cmd = self.cmd()
        self.store.create_source(OWNER, cmd, source_type="conversation",
                                 speaker_role="user", content="Original request.")
        with self.assertRaises(DuplicateCommandError):
            self.store.create_source(OWNER, cmd, source_type="conversation",
                                     speaker_role="user", content="Different request!")

    def test_memory_creation_retry_is_idempotent(self):
        source_id = self.fx.make_source(self.cmd())
        cmd = self.cmd()
        first_id = self.fx.make_memory(cmd, source_id)
        retry_id = self.fx.make_memory(cmd, source_id)
        self.assertEqual(first_id, retry_id)
        self.assertEqual(len(self.store.list_memories()), 1)

    def test_retry_succeeds_even_after_state_moved_on(self):
        source_id, memory_id = self.fx.source_and_memory(self.cmd(), self.cmd())
        cmd = self.cmd()
        self.store.soft_delete_memory(OWNER, cmd, memory_id=memory_id,
                                      expected_version=1, reason="synthetic")
        # The record is now version 2 and deleted; an identical network retry
        # of the committed command must still return the receipt.
        retry = self.store.soft_delete_memory(OWNER, cmd, memory_id=memory_id,
                                              expected_version=1,
                                              reason="synthetic")
        self.assertEqual(retry.transaction_id, cmd)
        self.assertEqual(len(self.store.list_operations(transaction_id=cmd)), 1)

    def test_invalid_command_ids_rejected(self):
        source_kwargs = dict(source_type="conversation", speaker_role="user",
                             content="x")
        for bad in ("", "   ", None, 42, "c" * 500):
            with self.assertRaises(ValidationError, msg=repr(bad)):
                self.store.create_source(OWNER, bad, **source_kwargs)

    def test_unauthorized_retry_does_not_return_receipt(self):
        # Identical retry is allowed only for an authorized actor. A known
        # command_id must not become an existence oracle for an LLM or a
        # missing ActorContext.
        cmd = self.cmd()
        kwargs = dict(source_type="conversation", speaker_role="user",
                      content="Retry-gated synthetic message.", channel="web")
        first = self.store.create_source(OWNER, cmd, **kwargs)
        with self.assertRaises(AuthorizationError):
            self.store.create_source(LLM_IMPOSTER, cmd, **kwargs)
        with self.assertRaises(AuthorizationError):
            self.store.create_source("not-an-actor", cmd, **kwargs)
        # Conflicting reuse by an unauthorized actor is also AuthorizationError,
        # not DuplicateCommandError — the actor gate runs before the lookup.
        with self.assertRaises(AuthorizationError):
            self.store.create_source(
                LLM_IMPOSTER, cmd, source_type="conversation",
                speaker_role="user", content="Different payload.",
            )
        retry = self.store.create_source(OWNER, cmd, **kwargs)
        self.assertEqual(retry.outcome_ids("source"), first.outcome_ids("source"))
        self.assertEqual(len(self.store.list_operations(transaction_id=cmd)), 1)


if __name__ == "__main__":
    unittest.main()
