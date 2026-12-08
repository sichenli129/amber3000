"""Deletion requests: agents request, the owner decides (Lesson 2).

An agent cannot delete. It files a request; the memory is hidden from
ordinary reads while pending; the owner approves (deletion runs) or rejects
(memory reappears). The requester's free-text reason never enters the audit
ledger, and a hard-delete approval leaves no request row behind.

All data is synthetic (Test-Owner, Agent-A/Agent-B).
Run (from the folder that contains memory_system/):
    python -m unittest discover -s memory_system/tests -t . -v
"""

import unittest

from memory_system import (
    AuthorizationError,
    ConflictError,
    NotFoundError,
    StaleWriteError,
    ValidationError,
)
from memory_system.tests.testkit import (
    AGENT_A,
    AGENT_B,
    LLM_IMPOSTER,
    OWNER,
    SYSTEM,
    MemoryV2Fixture,
    command_id,
)

# Agents give only a fixed reason code (review H2); free text is rejected.
SECRET_REASON = "owner_request"


class RequestTestBase(unittest.TestCase):
    def setUp(self):
        self.fx = MemoryV2Fixture()
        self.addCleanup(self.fx.close)
        self.store = self.fx.store
        self._n = 0

    def cmd(self) -> str:
        self._n += 1
        return command_id(self._n)

    def shared_memory(self, text="Test-Owner studies at University A."):
        source = self.fx.make_source(self.cmd(), content=text)
        return self.fx.make_memory(self.cmd(), source, text=text)

    def private_memory(self, agent):
        source = self.fx.make_source(self.cmd(), actor=agent, agent_id=agent.actor_id,
                                     speaker_role="assistant",
                                     content="Synthetic private episode.")
        return self.fx.make_memory(
            self.cmd(), source, actor=agent, text="Synthetic private episode.",
            memory_type="episodic", subject_type="agent", subject_id=agent.actor_id,
            attributed_to="assistant", scope_type="agent_private",
            agent_id=agent.actor_id, event_status="completed",
        )

    def request(self, memory_id, action="soft_delete", actor=AGENT_A,
                reason=SECRET_REASON, cmd=None):
        return self.store.request_deletion(actor, cmd or self.cmd(), memory_id=memory_id,
                                           action=action, reason=reason)

    def visible_ids(self):
        return {m.id for m in self.store.list_memories()}

    def version(self, memory_id):
        return self.store.get_memory(memory_id, include_hidden=True).row_version

    def all_audit_text(self):
        ops = self.store.list_operations(limit=10_000)
        return " ".join(f"{o.reason} {o.before_json} {o.after_json} {o.metadata_json}"
                        for o in ops)

    def op_count(self):
        return len(self.store.list_operations(limit=10_000))


class FilingTests(RequestTestBase):
    def test_request_is_pending_and_hides_memory(self):
        mem = self.shared_memory()
        req = self.request(mem)
        self.assertEqual((req.status, req.action, req.requested_by_id),
                         ("pending", "soft_delete", "agent-a"))
        self.assertEqual(req.target_row_version, 1)
        self.assertNotIn(mem, self.visible_ids())
        with self.assertRaises(NotFoundError):
            self.store.get_memory(mem)
        # Nothing is deleted: administrative reads still see it.
        self.assertIsNone(self.store.get_memory(mem, include_hidden=True).deleted_at)
        admin = {m.id for m in self.store.list_memories(include_pending_deletion=True)}
        self.assertIn(mem, admin)

    def test_request_is_audited_without_reason_text(self):
        mem = self.shared_memory()
        req = self.request(mem)
        ops = self.store.list_operations(target_id=req.id)
        self.assertEqual([o.action_type for o in ops], ["request_delete"])
        self.assertEqual((ops[0].actor_type, ops[0].actor_id), ("agent", "agent-a"))
        self.assertNotIn("Zeta-42", self.all_audit_text())

    def test_other_agents_duplicate_request_reveals_nothing(self):
        # Review finding H3: Nomi filing the same request got back Ivy's record
        # (requested_by_id and reason).
        mem = self.shared_memory()
        first = self.request(mem, actor=AGENT_A, reason="outdated")
        before = self.op_count()
        with self.assertRaises(ConflictError) as ctx:
            self.request(mem, actor=AGENT_B, reason="duplicate")
        message = str(ctx.exception)
        self.assertNotIn("agent-a", message)
        self.assertNotIn("outdated", message)
        self.assertNotIn(first.id, message)
        self.assertEqual(self.op_count(), before)

    def test_duplicate_check_runs_after_command_id_validation(self):
        mem = self.shared_memory()
        self.request(mem)
        with self.assertRaises(ValidationError):
            self.store.request_deletion(AGENT_A, "   ",  # invalid: blank
                                        memory_id=mem, action="soft_delete",
                                        reason="duplicate")

    def test_duplicate_pending_request_returns_existing(self):
        mem = self.shared_memory()
        first = self.request(mem)
        before = self.op_count()
        again = self.request(mem, reason="duplicate")
        self.assertEqual(again.id, first.id)
        self.assertEqual(self.op_count(), before)
        # A different action is a different request.
        hard = self.request(mem, action="hard_delete")
        self.assertNotEqual(hard.id, first.id)

    def test_retry_of_same_command_after_resolution_returns_same_request(self):
        mem = self.shared_memory()
        cmd = self.cmd()
        first = self.request(mem, cmd=cmd)
        self.store.reject_deletion_request(OWNER, self.cmd(), request_id=first.id)
        retry = self.request(mem, cmd=cmd)
        self.assertEqual(retry.id, first.id)
        self.assertEqual(retry.status, "rejected")

    def test_invalid_requests_rejected(self):
        mem = self.shared_memory()
        b_private = self.private_memory(AGENT_B)
        before = self.op_count()
        with self.assertRaises(AuthorizationError):
            self.request(b_private, actor=AGENT_A)
        with self.assertRaises(AuthorizationError):
            self.request(mem, actor=LLM_IMPOSTER)
        with self.assertRaises(ValidationError):
            self.request(mem, action="erase_source")
        for bad_reason in ("", "   ", None, "x" * 501):
            with self.assertRaises(ValidationError, msg=repr(bad_reason)):
                self.request(mem, reason=bad_reason)
        self.assertEqual(self.op_count(), before)
        self.assertIn(mem, self.visible_ids())

    def test_cannot_request_deletion_of_soft_deleted_memory(self):
        mem = self.shared_memory()
        self.store.soft_delete_memory(OWNER, self.cmd(), memory_id=mem,
                                      expected_version=1, reason="owner cleanup")
        with self.assertRaises(ConflictError):
            self.request(mem)


class DecisionTests(RequestTestBase):
    def test_agents_and_system_cannot_decide(self):
        mem = self.shared_memory()
        req = self.request(mem)
        for actor in (AGENT_A, AGENT_B, SYSTEM):
            with self.assertRaises(AuthorizationError):
                self.store.approve_deletion_request(actor, self.cmd(), request_id=req.id,
                                                    expected_version=1, reason="ok")
            with self.assertRaises(AuthorizationError):
                self.store.reject_deletion_request(actor, self.cmd(), request_id=req.id)
        self.assertEqual(self.store.get_deletion_request(req.id).status, "pending")

    def test_owner_approves_soft_delete(self):
        mem = self.shared_memory()
        req = self.request(mem)
        self.store.approve_deletion_request(OWNER, self.cmd(), request_id=req.id,
                                            expected_version=1, reason="owner agreed")
        done = self.store.get_deletion_request(req.id)
        self.assertEqual((done.status, done.resolved_by), ("approved", "test-owner"))
        self.assertIsNotNone(self.store.get_memory(mem, include_hidden=True).deleted_at)
        # The owner's reason is audited; the agent's free text is not.
        self.assertIn("owner agreed", self.all_audit_text())
        self.assertNotIn("Zeta-42", self.all_audit_text())
        # Soft deletion stays recoverable by the owner.
        self.store.restore_memory(OWNER, self.cmd(), memory_id=mem,
                                  expected_version=self.version(mem))
        self.assertIn(mem, self.visible_ids())

    def test_owner_rejects_and_memory_reappears(self):
        mem = self.shared_memory()
        req = self.request(mem)
        self.store.reject_deletion_request(OWNER, self.cmd(), request_id=req.id,
                                           reason="keep it")
        self.assertEqual(self.store.get_deletion_request(req.id).status, "rejected")
        self.assertIn(mem, self.visible_ids())
        self.assertIsNone(self.store.get_memory(mem).deleted_at)

    def test_resolved_request_cannot_be_decided_again(self):
        mem = self.shared_memory()
        req = self.request(mem)
        self.store.reject_deletion_request(OWNER, self.cmd(), request_id=req.id)
        with self.assertRaises(ConflictError):
            self.store.approve_deletion_request(OWNER, self.cmd(), request_id=req.id,
                                                expected_version=1, reason="late")

    def test_changed_memory_needs_fresh_review(self):
        mem = self.shared_memory()
        req = self.request(mem)
        self.store.update_memory_metadata(OWNER, self.cmd(), memory_id=mem,
                                          changes={"epistemic_status": "verified"},
                                          expected_version=1)
        current = self.version(mem)
        self.assertNotEqual(current, req.target_row_version)  # "changed since requested"
        with self.assertRaises(StaleWriteError):
            self.store.approve_deletion_request(OWNER, self.cmd(), request_id=req.id,
                                                expected_version=req.target_row_version,
                                                reason="stale view")
        self.store.approve_deletion_request(OWNER, self.cmd(), request_id=req.id,
                                            expected_version=current,
                                            reason="re-reviewed")
        self.assertEqual(self.store.get_deletion_request(req.id).status, "approved")


class HardDeleteRequestTests(RequestTestBase):
    def test_hard_delete_approval_needs_plan(self):
        mem = self.shared_memory()
        req = self.request(mem, action="hard_delete")
        with self.assertRaises(ValidationError):
            self.store.approve_deletion_request(OWNER, self.cmd(), request_id=req.id,
                                                expected_version=1, reason="erase")
        other = self.shared_memory(text="Unrelated fact.")
        with self.assertRaises(ValidationError):
            self.store.approve_deletion_request(
                OWNER, self.cmd(), request_id=req.id, expected_version=1,
                reason="erase", plan=self.store.inspect_hard_delete(other))
        self.assertEqual(self.store.get_deletion_request(req.id).status, "pending")

    def test_hard_delete_approval_leaves_no_request_or_text(self):
        mem = self.shared_memory()
        soft = self.request(mem, action="soft_delete", actor=AGENT_B,
                            reason="duplicate")
        req = self.request(mem, action="hard_delete")
        self.store.approve_deletion_request(
            OWNER, self.cmd(), request_id=req.id, expected_version=1,
            reason="owner confirmed erase", plan=self.store.inspect_hard_delete(mem))
        with self.assertRaises(NotFoundError):
            self.store.get_memory(mem, include_hidden=True)
        for request_id in (req.id, soft.id):
            with self.assertRaises(NotFoundError):
                self.store.get_deletion_request(request_id)
        self.assertNotIn("Zeta-42", self.all_audit_text())
        actions = [o.action_type for o in self.store.list_operations(target_id=req.id)]
        self.assertEqual(actions, ["request_delete", "approve_request", "hard_delete"])

    def test_stale_plan_blocks_hard_delete_approval(self):
        mem = self.shared_memory()
        req = self.request(mem, action="hard_delete")
        plan = self.store.inspect_hard_delete(mem)
        source = self.fx.make_source(self.cmd(), content="Derived synthetic note.")
        self.fx.make_memory(self.cmd(), source, text="Derived synthetic note.")
        derived = self.store.list_memories()[-1].id
        self.store.create_memory_link(OWNER, self.cmd(), from_memory_id=derived,
                                      to_memory_id=mem, link_type="derived_from")
        with self.assertRaises(ConflictError):
            self.store.approve_deletion_request(OWNER, self.cmd(), request_id=req.id,
                                                expected_version=1, reason="erase",
                                                plan=plan)

    def test_owner_direct_hard_delete_cleans_pending_requests(self):
        mem = self.shared_memory()
        req = self.request(mem)
        self.store.hard_delete_memory(OWNER, self.cmd(),
                                      plan=self.store.inspect_hard_delete(mem),
                                      reason="owner erase")
        with self.assertRaises(NotFoundError):
            self.store.get_deletion_request(req.id)

    def test_source_erasure_cleans_requests(self):
        source = self.fx.make_source(self.cmd(), content="Erasable synthetic source.")
        mem = self.fx.make_memory(self.cmd(), source, text="Erasable synthetic fact.")
        req = self.request(mem)
        self.store.erase_source(OWNER, self.cmd(),
                                plan=self.store.inspect_source_erasure(source),
                                reason="privacy erasure")
        with self.assertRaises(NotFoundError):
            self.store.get_deletion_request(req.id)


class WithdrawBulkAndStaleTests(RequestTestBase):
    def test_requester_withdraws_and_memory_reappears(self):
        mem = self.shared_memory()
        req = self.request(mem)
        for other in (AGENT_B, OWNER):
            with self.assertRaises(AuthorizationError):
                self.store.withdraw_deletion_request(other, self.cmd(), request_id=req.id)
        self.store.withdraw_deletion_request(AGENT_A, self.cmd(), request_id=req.id,
                                             reason="mistaken_request")
        self.assertEqual(self.store.get_deletion_request(req.id).status, "withdrawn")
        self.assertIn(mem, self.visible_ids())

    def test_bulk_reject_only_touches_one_agents_pending_requests(self):
        a_reqs = [self.request(self.shared_memory(text=f"Fact {i}.")) for i in range(3)]
        b_req = self.request(self.shared_memory(text="Fact B."), actor=AGENT_B)
        self.store.reject_pending_requests_from(OWNER, self.cmd(),
                                                requested_by_id="agent-a",
                                                reason="manipulated agent")
        for req in a_reqs:
            self.assertEqual(self.store.get_deletion_request(req.id).status, "rejected")
        self.assertEqual(self.store.get_deletion_request(b_req.id).status, "pending")
        pending = self.store.list_deletion_requests(status="pending")
        self.assertEqual([r.id for r in pending], [b_req.id])
        with self.assertRaises(ConflictError):
            self.store.reject_pending_requests_from(OWNER, self.cmd(),
                                                    requested_by_id="agent-a")
        with self.assertRaises(AuthorizationError):
            self.store.reject_pending_requests_from(AGENT_B, self.cmd(),
                                                    requested_by_id="agent-a")

    def test_owner_soft_delete_marks_pending_soft_request_stale(self):
        mem = self.shared_memory()
        soft = self.request(mem, action="soft_delete")
        hard = self.request(mem, action="hard_delete")
        self.store.soft_delete_memory(OWNER, self.cmd(), memory_id=mem,
                                      expected_version=1, reason="owner cleanup")
        self.assertEqual(self.store.get_deletion_request(soft.id).status, "stale")
        # A hard-delete request is still meaningful for a soft-deleted memory.
        self.assertEqual(self.store.get_deletion_request(hard.id).status, "pending")


if __name__ == "__main__":
    unittest.main()
