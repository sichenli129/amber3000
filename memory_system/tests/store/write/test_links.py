"""Typed links between memories and supersession.

All data is synthetic.
Run (from the folder that contains memory_system/):
    python -m unittest discover -s memory_system/tests -t . -v
"""

import unittest
from unittest import mock

from memory_system import (
    ConflictError,
    DependencyError,
    NotFoundError,
    StaleWriteError,
    ValidationError,
)
from memory_system.store import MemoryStore
from memory_system.tests.testkit import (
    OWNER,
    StoreTestBase,
)


class MemoryLinkTests(StoreTestBase):
    def test_all_link_types_created_and_listed(self):
        source_id, a, b = self.make_pair()
        for link_type in ("derived_from", "supports", "contradicts"):
            self.store.create_memory_link(
                OWNER, self.cmd(), from_memory_id=a, to_memory_id=b,
                link_type=link_type)
        links = self.store.list_memory_links(a)
        self.assertEqual({l.link_type for l in links},
                         {"derived_from", "supports", "contradicts"})

    def test_self_link_rejected(self):
        source_id = self.fx.make_source(self.cmd())
        a = self.fx.make_memory(self.cmd(), source_id)
        with self.assertRaises(ValidationError):
            self.store.create_memory_link(
                OWNER, self.cmd(), from_memory_id=a, to_memory_id=a,
                link_type="supports")

    def test_duplicate_link_rejected(self):
        source_id, a, b = self.make_pair()
        self.store.create_memory_link(OWNER, self.cmd(), from_memory_id=a,
                                      to_memory_id=b, link_type="supports")
        with self.assertRaises(ConflictError):
            self.store.create_memory_link(OWNER, self.cmd(), from_memory_id=a,
                                          to_memory_id=b, link_type="supports")

    def test_contradiction_stored_once_in_canonical_order(self):
        source_id, a, b = self.make_pair()
        lo, hi = sorted((a, b))
        # Create in reverse order; the store normalizes direction.
        self.store.create_memory_link(OWNER, self.cmd(), from_memory_id=hi,
                                      to_memory_id=lo, link_type="contradicts")
        links = self.store.list_memory_links(a)
        contradiction = [l for l in links if l.link_type == "contradicts"][0]
        self.assertEqual((contradiction.from_memory_id, contradiction.to_memory_id),
                         (lo, hi))
        # The reverse duplicate is also rejected after normalization.
        with self.assertRaises(ConflictError):
            self.store.create_memory_link(OWNER, self.cmd(), from_memory_id=lo,
                                          to_memory_id=hi, link_type="contradicts")

    def test_supersession_and_derivation_cycles_rejected(self):
        for link_type in ("supersedes", "derived_from"):
            source_id = self.fx.make_source(self.cmd())
            a = self.fx.make_memory(self.cmd(), source_id, text=f"{link_type} A.")
            b = self.fx.make_memory(self.cmd(), source_id, text=f"{link_type} B.")
            c = self.fx.make_memory(self.cmd(), source_id, text=f"{link_type} C.")
            self.store.create_memory_link(OWNER, self.cmd(), from_memory_id=b,
                                          to_memory_id=a, link_type=link_type)
            self.store.create_memory_link(OWNER, self.cmd(), from_memory_id=c,
                                          to_memory_id=b, link_type=link_type)
            with self.assertRaises(DependencyError, msg=link_type):
                self.store.create_memory_link(OWNER, self.cmd(), from_memory_id=a,
                                              to_memory_id=c, link_type=link_type)

    def test_link_to_missing_or_deleted_memory_rejected(self):
        source_id = self.fx.make_source(self.cmd())
        a = self.fx.make_memory(self.cmd(), source_id)
        ghost = "aaaaaaaa-0000-4000-8000-000000000009"
        with self.assertRaises(NotFoundError):
            self.store.create_memory_link(OWNER, self.cmd(), from_memory_id=a,
                                          to_memory_id=ghost, link_type="supports")
        b = self.fx.make_memory(self.cmd(), source_id, text="Doomed memory.")
        self.store.soft_delete_memory(OWNER, self.cmd(), memory_id=b,
                                      expected_version=1, reason="synthetic")
        with self.assertRaises(ConflictError):
            self.store.create_memory_link(OWNER, self.cmd(), from_memory_id=a,
                                          to_memory_id=b, link_type="supports")

    def test_remove_link_requires_reason_and_is_audited(self):
        source_id, a, b = self.make_pair()
        receipt = self.store.create_memory_link(
            OWNER, self.cmd(), from_memory_id=a, to_memory_id=b, link_type="supports")
        (link_id,) = receipt.outcome_ids("memory_link")
        with self.assertRaises(ValidationError):
            self.store.remove_memory_link(OWNER, self.cmd(), link_id=link_id,
                                          reason="   ")
        cmd = self.cmd()
        self.store.remove_memory_link(OWNER, cmd, link_id=link_id,
                                      reason="synthetic timeline correction")
        self.assertEqual(self.store.list_memory_links(a), ())
        ops = self.store.list_operations(transaction_id=cmd)
        self.assertEqual(ops[0].action_type, "remove_link")
        self.assertEqual(ops[0].reason, "synthetic timeline correction")


class SupersessionTests(StoreTestBase):
    def _supersede(self, old_id, new_text, cmd=None, expected_old_version=1):
        source2 = self.fx.make_source(
            self.cmd(), content="Now I study at University B.")
        return self.store.supersede_memory(
            OWNER, cmd or self.cmd(),
            old_memory_id=old_id, expected_old_version=expected_old_version,
            text=new_text, memory_type="semantic", subject_type="user",
            subject_id="test-owner", attributed_to="user",
            scope_type="shared", content_mode="factual",
            epistemic_status="asserted", event_status="not_applicable",
            evidence=[(source2, "primary")],
            reason="synthetic life change",
        )

    def test_supersession_creates_memory_evidence_and_link_atomically(self):
        source_id = self.fx.make_source(self.cmd())
        old = self.fx.make_memory(self.cmd(), source_id,
                                  text="Test-Owner studies at University A.")
        receipt = self._supersede(old, "Test-Owner studies at University B.")
        (new_id,) = receipt.outcome_ids("memory", action_type="create")
        links = self.store.list_memory_links(new_id, direction="outgoing")
        self.assertEqual([(l.link_type, l.to_memory_id) for l in links],
                         [("supersedes", old)])
        # Old record remains historical, not rewritten.
        self.assertIn("University A", self.store.get_memory(old).text)
        # Old record version bumped so stale concurrent supersessions fail.
        self.assertEqual(self.store.get_memory(old).row_version, 2)

    def test_current_view_hides_superseded_history_view_shows_it(self):
        source_id = self.fx.make_source(self.cmd())
        old = self.fx.make_memory(self.cmd(), source_id,
                                  text="Test-Owner studies at University A.")
        receipt = self._supersede(old, "Test-Owner studies at University B.")
        (new_id,) = receipt.outcome_ids("memory", action_type="create")
        current = {m.id for m in self.store.list_memories()}
        self.assertEqual(current, {new_id})
        history = {m.id for m in self.store.list_memories(include_superseded=True)}
        self.assertEqual(history, {old, new_id})

    def test_stale_supersession_rejected(self):
        source_id = self.fx.make_source(self.cmd())
        old = self.fx.make_memory(self.cmd(), source_id)
        self._supersede(old, "Test-Owner studies at University B.")
        with self.assertRaises(StaleWriteError):
            self._supersede(old, "Test-Owner studies at University C.",
                            expected_old_version=1)

    def test_superseding_soft_deleted_memory_rejected(self):
        source_id = self.fx.make_source(self.cmd())
        old = self.fx.make_memory(self.cmd(), source_id)
        self.store.soft_delete_memory(OWNER, self.cmd(), memory_id=old,
                                      expected_version=1, reason="synthetic")
        with self.assertRaises(ConflictError):
            self._supersede(old, "New plan.", expected_old_version=2)

    def test_failed_supersession_leaves_no_debris(self):
        source_id = self.fx.make_source(self.cmd())
        old = self.fx.make_memory(self.cmd(), source_id)
        original = MemoryStore._create_link_in_txn

        def sabotage(store_self, txn, from_id, to_id, link_type):
            raise RuntimeError("simulated crash before the link is written")

        memories_before = self.store.list_memories(include_superseded=True)
        ops_before = len(self.store.list_operations())
        with mock.patch.object(MemoryStore, "_create_link_in_txn", sabotage):
            with self.assertRaises(RuntimeError):
                self._supersede(old, "Half-finished update.")
        # The new source committed in its own earlier transaction, but the
        # supersession transaction itself left nothing behind.
        self.assertEqual(self.store.list_memories(include_superseded=True),
                         memories_before)
        self.assertEqual(self.store.list_memory_links(old), ())
        self.assertEqual(self.store.get_memory(old).row_version, 1)
        ops_after = [op for op in self.store.list_operations()
                     if op.action_type != "create" or op.target_type != "source"]
        self.assertEqual(len(ops_after), ops_before - 1)  # only the new source op


if __name__ == "__main__":
    unittest.main()
