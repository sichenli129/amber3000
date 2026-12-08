"""Hard deletion, privacy-source erasure, dependency previews, and audit
tombstone hygiene (test families 9 + 10).

Synthetic world used throughout:

    S1 supports M1 and M2
    M3 derived_from M2
    M4 merely mentions similar words (structurally unrelated)

Run (from the folder that contains memory_system/):
    python -m unittest discover -s memory_system/tests -t . -v
"""

import unittest

from memory_system import (
    AuthorizationError,
    ConflictError,
    NotFoundError,
    ValidationError,
)
from memory_system.tests.testkit import (
    OWNER,
    SYSTEM,
    MemoryV2Fixture,
    command_id,
)

PRIVATE_TEXT = "Test-Owner privately confided a synthetic secret feeling."


class DeletionTestBase(unittest.TestCase):
    def setUp(self):
        self.fx = MemoryV2Fixture()
        self.addCleanup(self.fx.close)
        self.store = self.fx.store
        self._n = 0

    def cmd(self) -> str:
        self._n += 1
        return command_id(self._n)

    def build_world(self):
        """S1 -> M1, M2; M3 derived_from M2; M4 similar but unrelated."""
        s1 = self.fx.make_source(self.cmd(), content=PRIVATE_TEXT)
        m1 = self.fx.make_memory(self.cmd(), s1,
                                 text="Synthetic private fact one.")
        m2 = self.fx.make_memory(self.cmd(), s1,
                                 text="Synthetic private fact two.")
        s3 = self.fx.make_source(self.cmd(), content="Derived synthetic analysis.")
        m3 = self.fx.make_memory(self.cmd(), s3,
                                 text="Conclusion derived from private fact two.")
        self.store.create_memory_link(OWNER, self.cmd(), from_memory_id=m3,
                                      to_memory_id=m2, link_type="derived_from")
        s4 = self.fx.make_source(self.cmd(), content="Unrelated chat.")
        m4 = self.fx.make_memory(self.cmd(), s4,
                                 text="A similar-sounding but unrelated fact.")
        return s1, m1, m2, m3, m4, s3, s4


class DependencyInspectionTests(DeletionTestBase):
    def test_report_lists_bridges_links_and_transitive_dependents(self):
        s1, m1, m2, m3, m4, s3, s4 = self.build_world()
        report = self.store.inspect_dependencies(m2)
        self.assertEqual(report.memory_id, m2)
        self.assertEqual([b.source_id for b in report.evidence_bridges], [s1])
        self.assertEqual([l.from_memory_id for l in report.incoming_links], [m3])
        self.assertEqual(report.dependent_memory_ids, (m3,))
        self.assertEqual(report.superseded_by, ())

    def test_transitive_dependents_chain(self):
        s1, m1, m2, m3, m4, s3, s4 = self.build_world()
        s5 = self.fx.make_source(self.cmd(), content="Deeper derivation.")
        m5 = self.fx.make_memory(self.cmd(), s5, text="Derived from the derivation.")
        self.store.create_memory_link(OWNER, self.cmd(), from_memory_id=m5,
                                      to_memory_id=m3, link_type="derived_from")
        report = self.store.inspect_dependencies(m2)
        self.assertEqual(set(report.dependent_memory_ids), {m3, m5})


class HardDeletePlanTests(DeletionTestBase):
    def test_plan_contains_group_bridges_links_and_retained_sources(self):
        s1, m1, m2, m3, m4, s3, s4 = self.build_world()
        plan = self.store.inspect_hard_delete(m2)
        self.assertEqual(set(plan.memory_group), {m2, m3})   # dependents included
        self.assertNotIn(m4, plan.memory_group)              # similarity != dependency
        self.assertNotIn(m1, plan.memory_group)
        self.assertEqual(len(plan.bridge_ids), 2)            # m2->s1, m3->s3
        self.assertEqual(len(plan.link_ids), 1)              # the derived_from link
        self.assertEqual(set(plan.retained_source_ids), {s1, s3})

    def test_plan_for_missing_memory_rejected(self):
        with self.assertRaises(NotFoundError):
            self.store.inspect_hard_delete("aaaaaaaa-0000-4000-8000-000000000001")


class HardDeleteTests(DeletionTestBase):
    def test_full_flow_deletes_approved_group_only(self):
        s1, m1, m2, m3, m4, s3, s4 = self.build_world()
        plan = self.store.inspect_hard_delete(m2)
        self.store.hard_delete_memory(OWNER, self.cmd(), plan=plan,
                                      reason="synthetic privacy cleanup")
        # Group gone, including from administrative reads.
        for gone in (m2, m3):
            with self.assertRaises(NotFoundError):
                self.store.get_memory(gone, include_hidden=True)
        # M1 (same source, not dependent) and M4 (merely similar) survive.
        self.store.get_memory(m1)
        self.store.get_memory(m4)
        # Sources are retained: memory deletion is not source erasure.
        self.store.get_source(s1)
        self.store.get_source(s3)
        # No dangling bridges or links reference the deleted group.
        self.assertEqual([b.source_id for b in self.store.list_memory_sources(m1)],
                         [s1])
        self.assertEqual(self.store.list_source_memories(s3), ())
        self.assertEqual(self.store.list_memory_links(m1), ())

    def test_requires_owner_reason_and_valid_plan(self):
        s1, m1, m2, m3, m4, s3, s4 = self.build_world()
        plan = self.store.inspect_hard_delete(m2)
        with self.assertRaises(AuthorizationError):
            self.store.hard_delete_memory(SYSTEM, self.cmd(), plan=plan,
                                          reason="system may not do this")
        with self.assertRaises(ValidationError):
            self.store.hard_delete_memory(OWNER, self.cmd(), plan=plan, reason="  ")
        with self.assertRaises(ValidationError):
            self.store.hard_delete_memory(OWNER, self.cmd(), plan="not a plan",
                                          reason="bad plan object")
        # Nothing was deleted by the failed attempts.
        self.store.get_memory(m2)

    def test_stale_plan_conflicts_after_dependencies_change(self):
        s1, m1, m2, m3, m4, s3, s4 = self.build_world()
        plan = self.store.inspect_hard_delete(m2)
        # The world changes after the preview: a new derived memory appears.
        s6 = self.fx.make_source(self.cmd(), content="Late-arriving derivation.")
        m6 = self.fx.make_memory(self.cmd(), s6, text="New conclusion from fact two.")
        self.store.create_memory_link(OWNER, self.cmd(), from_memory_id=m6,
                                      to_memory_id=m2, link_type="derived_from")
        with self.assertRaises(ConflictError):
            self.store.hard_delete_memory(OWNER, self.cmd(), plan=plan,
                                          reason="stale approval must fail")
        # Nothing deleted; a fresh preview covering m6 succeeds.
        self.store.get_memory(m2)
        fresh = self.store.inspect_hard_delete(m2)
        self.assertIn(m6, fresh.memory_group)
        self.store.hard_delete_memory(OWNER, self.cmd(), plan=fresh,
                                      reason="confirmed new plan")
        with self.assertRaises(NotFoundError):
            self.store.get_memory(m6, include_hidden=True)

    def test_stale_plan_conflicts_after_member_version_change(self):
        s1, m1, m2, m3, m4, s3, s4 = self.build_world()
        plan = self.store.inspect_hard_delete(m2)
        # Even a metadata change inside the group invalidates the preview.
        self.store.update_memory_metadata(
            OWNER, self.cmd(), memory_id=m3,
            changes={"epistemic_status": "verified"}, expected_version=1)
        with self.assertRaises(ConflictError):
            self.store.hard_delete_memory(OWNER, self.cmd(), plan=plan,
                                          reason="member changed since preview")

    def test_tombstone_contains_no_private_text(self):
        s1, m1, m2, m3, m4, s3, s4 = self.build_world()
        plan = self.store.inspect_hard_delete(m2)
        cmd = self.cmd()
        self.store.hard_delete_memory(OWNER, cmd, plan=plan,
                                      reason="synthetic privacy cleanup")
        ops = self.store.list_operations(transaction_id=cmd)
        self.assertEqual({op.action_type for op in ops}, {"hard_delete"})
        self.assertEqual({op.target_id for op in ops}, {m2, m3})
        for op in ops:
            self.assertIsNone(op.before_json)   # tombstone only
            self.assertIsNone(op.after_json)
            self.assertEqual(op.actor_type, "owner")
            self.assertEqual(op.reason, "synthetic privacy cleanup")
        # The whole ledger holds no fragment of the deleted memory text.
        for op in self.store.list_operations(limit=1000):
            for payload in (op.before_json, op.after_json, op.metadata_json):
                if payload:
                    self.assertNotIn("private fact two", payload)
                    self.assertNotIn("Conclusion derived", payload)

    def test_hard_delete_retry_is_idempotent(self):
        s1, m1, m2, m3, m4, s3, s4 = self.build_world()
        plan = self.store.inspect_hard_delete(m2)
        cmd = self.cmd()
        first = self.store.hard_delete_memory(OWNER, cmd, plan=plan,
                                              reason="synthetic cleanup")
        retry = self.store.hard_delete_memory(OWNER, cmd, plan=plan,
                                              reason="synthetic cleanup")
        self.assertEqual(retry.transaction_id, first.transaction_id)
        self.assertEqual(len(self.store.list_operations(transaction_id=cmd)), 2)

    def test_system_cannot_replay_owner_hard_delete(self):
        s1, m1, m2, m3, m4, s3, s4 = self.build_world()
        plan = self.store.inspect_hard_delete(m2)
        cmd = self.cmd()
        self.store.hard_delete_memory(OWNER, cmd, plan=plan,
                                      reason="synthetic cleanup")
        with self.assertRaises(AuthorizationError):
            self.store.hard_delete_memory(SYSTEM, cmd, plan=plan,
                                          reason="synthetic cleanup")


class SourceErasureTests(DeletionTestBase):
    def test_erasure_plan_previews_full_dependency_closure(self):
        s1, m1, m2, m3, m4, s3, s4 = self.build_world()
        plan = self.store.inspect_source_erasure(s1)
        self.assertEqual(plan.source_id, s1)
        # Closure: both memories fed by S1, plus M3 derived from M2. Not M4.
        self.assertEqual(set(plan.memory_group), {m1, m2, m3})
        self.assertNotIn(m4, plan.memory_group)

    def test_erasure_removes_source_and_closure_but_not_similar_memories(self):
        s1, m1, m2, m3, m4, s3, s4 = self.build_world()
        plan = self.store.inspect_source_erasure(s1)
        cmd = self.cmd()
        self.store.erase_source(OWNER, cmd, plan=plan,
                                reason="synthetic privacy erasure")
        with self.assertRaises(NotFoundError):
            self.store.get_source(s1)
        for gone in (m1, m2, m3):
            with self.assertRaises(NotFoundError):
                self.store.get_memory(gone, include_hidden=True)
        # The merely similar memory and other sources survive.
        self.store.get_memory(m4)
        self.store.get_source(s3)
        self.store.get_source(s4)
        # Audit: tombstones for three memories + one source, no private text.
        ops = self.store.list_operations(transaction_id=cmd)
        self.assertEqual(len(ops), 4)
        self.assertEqual({op.target_type for op in ops}, {"memory", "source"})
        for op in self.store.list_operations(limit=1000):
            for payload in (op.before_json, op.after_json, op.metadata_json):
                if payload:
                    self.assertNotIn("synthetic secret feeling", payload)

    def test_erasure_requires_owner_and_fresh_plan(self):
        s1, m1, m2, m3, m4, s3, s4 = self.build_world()
        plan = self.store.inspect_source_erasure(s1)
        with self.assertRaises(AuthorizationError):
            self.store.erase_source(SYSTEM, self.cmd(), plan=plan,
                                    reason="not allowed")
        # World changes -> stale plan conflicts.
        extra = self.fx.make_memory(self.cmd(), s1, text="Late memory from S1.")
        with self.assertRaises(ConflictError):
            self.store.erase_source(OWNER, self.cmd(), plan=plan,
                                    reason="stale plan")
        self.store.get_source(s1)  # nothing happened
        fresh = self.store.inspect_source_erasure(s1)
        self.assertIn(extra, fresh.memory_group)

    def test_erasing_source_with_no_memories(self):
        lonely = self.fx.make_source(self.cmd(), content="Evidence nobody used.")
        plan = self.store.inspect_source_erasure(lonely)
        self.assertEqual(plan.memory_group, ())
        self.store.erase_source(OWNER, self.cmd(), plan=plan,
                                reason="remove unused synthetic evidence")
        with self.assertRaises(NotFoundError):
            self.store.get_source(lonely)

    def test_cancellation_is_a_no_op(self):
        # "Cancel" simply means never calling erase_source with the plan.
        s1, m1, m2, m3, m4, s3, s4 = self.build_world()
        ops_before = len(self.store.list_operations(limit=1000))
        self.store.inspect_source_erasure(s1)
        self.store.inspect_hard_delete(m2)
        self.assertEqual(len(self.store.list_operations(limit=1000)), ops_before)
        self.store.get_source(s1)
        self.store.get_memory(m2)


class AuditIntegrityTests(DeletionTestBase):
    def test_every_committed_mutation_shares_transaction_and_fingerprint(self):
        s1, m1, m2, m3, m4, s3, s4 = self.build_world()
        for op in self.store.list_operations(limit=1000):
            self.assertTrue(op.transaction_id)
            self.assertEqual(len(op.command_fingerprint), 64)
            self.assertIn(op.actor_type, ("owner", "system", "migration"))
        # All rows of one transaction share one fingerprint.
        by_txn = {}
        for op in self.store.list_operations(limit=1000):
            by_txn.setdefault(op.transaction_id, set()).add(op.command_fingerprint)
        for txn, fingerprints in by_txn.items():
            self.assertEqual(len(fingerprints), 1, txn)

    def test_rejected_mutations_leave_no_committed_audit(self):
        s1, m1, m2, m3, m4, s3, s4 = self.build_world()
        ops_before = len(self.store.list_operations(limit=1000))
        with self.assertRaises(ValidationError):
            self.fx.make_memory(self.cmd(), s1, text="   ")
        with self.assertRaises(AuthorizationError):
            self.store.approve_procedure(SYSTEM, self.cmd(), memory_id=m1,
                                         expected_version=1)
        self.assertEqual(len(self.store.list_operations(limit=1000)), ops_before)

    def test_operations_ledger_is_append_only_across_a_scenario(self):
        s1, m1, m2, m3, m4, s3, s4 = self.build_world()
        snapshot = [(op.id, op.action_type, op.target_id)
                    for op in self.store.list_operations(limit=1000)]
        # Perform more work; earlier rows must remain byte-identical.
        self.store.soft_delete_memory(OWNER, self.cmd(), memory_id=m4,
                                      expected_version=1, reason="synthetic")
        self.store.restore_memory(OWNER, self.cmd(), memory_id=m4,
                                  expected_version=2)
        later = [(op.id, op.action_type, op.target_id)
                 for op in self.store.list_operations(limit=1000)]
        self.assertEqual(later[:len(snapshot)], snapshot)
        self.assertEqual(len(later), len(snapshot) + 2)


if __name__ == "__main__":
    unittest.main()
