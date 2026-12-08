"""Which version is current (Stage 3 review, H2): a memory counts as
superseded only while a newer version along its chain is live for the same
reader. A hidden replacement can never hide the fact it replaced.

All data is synthetic.
Run (from the folder that contains memory_system/):
    python -m unittest discover -s memory_system/tests -t . -v
"""

import unittest
from datetime import timedelta

from memory_system import schema
from memory_system.tests.testkit import AGENT_A, AGENT_B, OWNER, StoreTestBase


class CurrentRuleTestBase(StoreTestBase):
    def setUp(self):
        super().setUp()
        self.source = self.fx.make_source(self.cmd(), content="Room B12.")
        self.fact = self.fx.make_memory(self.cmd(), self.source,
                                        text="The meeting room is B12.")
        self.agent_source = self.fx.make_source(self.cmd(), actor=AGENT_A)

    def supersede(self, old_id, actor=OWNER, text="The meeting room is C3.", **overrides):
        source = self.agent_source if actor is AGENT_A else self.source
        fields = dict(memory_type="semantic", subject_type="user", subject_id="test-owner",
                      attributed_to="user", scope_type="shared", content_mode="factual",
                      epistemic_status="asserted", event_status="not_applicable",
                      evidence=[(source, "primary")])
        fields.update(overrides)
        version = self.store.get_memory(old_id, include_hidden=True).row_version
        return self.store.supersede_memory(actor, self.cmd(), old_memory_id=old_id,
                                           expected_old_version=version, text=text,
                                           **fields).outcome_ids("memory")[0]

    def version(self, memory_id):
        return self.store.get_memory(memory_id, include_hidden=True).row_version

    def owner_current(self):
        return [m.id for m in self.store.list_memories()]

    def agent_current(self, actor=AGENT_B):
        return [m.record.id for m in self.store.agent_view(actor).list_memories()]

    def owner_found(self, word="meeting"):
        return [h.memory.record.id for h in self.store.search_memories(word)]


class HiddenReplacementTests(CurrentRuleTestBase):
    def test_plain_replacement_takes_effect(self):
        new = self.supersede(self.fact, actor=AGENT_A)
        self.assertEqual(self.owner_current(), [new])
        self.assertEqual(self.agent_current(), [new])

    def test_pending_procedure_waits_for_approval_before_replacing(self):
        new = self.supersede(self.fact, actor=AGENT_A, memory_type="procedural")
        self.assertEqual(self.owner_current(), [self.fact])
        self.assertEqual(self.agent_current(), [self.fact])
        self.assertEqual(self.owner_found(), [self.fact])
        self.store.approve_procedure(OWNER, self.cmd(), memory_id=new,
                                     expected_version=self.version(new))
        self.assertEqual(self.owner_current(), [new])

    def test_rejected_procedure_never_replaces(self):
        new = self.supersede(self.fact, actor=AGENT_A, memory_type="procedural")
        self.store.reject_procedure(OWNER, self.cmd(), memory_id=new,
                                    expected_version=self.version(new))
        self.assertEqual(self.agent_current(), [self.fact])

    def test_expired_replacement_brings_the_old_fact_back(self):
        soon = schema.format_timestamp(self.fx.clock.current + timedelta(seconds=5))
        new = self.supersede(self.fact, actor=AGENT_A, expires_at=soon)
        self.assertEqual(self.agent_current(), [new])
        self.assertEqual(self.owner_found(), [new])
        self.fx.clock.tick(10)
        self.assertEqual(self.agent_current(), [self.fact])
        self.assertEqual(self.owner_found(), [self.fact])

    def test_pending_deletion_of_the_replacement_shows_the_old_fact(self):
        new = self.supersede(self.fact, actor=AGENT_A)
        request = self.store.request_deletion(AGENT_A, self.cmd(), memory_id=new,
                                              action="soft_delete", reason="incorrect")
        self.assertEqual(self.owner_current(), [self.fact])
        self.assertEqual(self.agent_current(), [self.fact])
        self.store.reject_deletion_request(OWNER, self.cmd(), request_id=request.id)
        self.assertEqual(self.agent_current(), [new])

    def test_soft_deleting_the_replacement_makes_the_old_fact_current_again(self):
        new = self.supersede(self.fact)
        self.store.soft_delete_memory(OWNER, self.cmd(), memory_id=new,
                                      expected_version=self.version(new),
                                      reason="wrong correction")
        self.assertEqual(self.owner_current(), [self.fact])
        self.assertEqual(self.owner_found(), [self.fact])
        self.store.restore_memory(OWNER, self.cmd(), memory_id=new,
                                  expected_version=self.version(new))
        self.assertEqual(self.owner_current(), [new])

    def test_hard_deleting_the_replacement_archives_the_old_fact(self):
        new = self.supersede(self.fact)
        self.store.hard_delete_memory(OWNER, self.cmd(),
                                      plan=self.store.inspect_hard_delete(new),
                                      reason="synthetic erasure")
        self.assertEqual(self.owner_current(), [])
        self.assertIsNotNone(self.store.get_memory(self.fact, include_hidden=True).archived_at)


class RequestAuthorTests(CurrentRuleTestBase):
    """Recheck R2: only the replacement's own author retracting it brings the
    older version back; anyone else's request never presents an outdated
    fact as current."""

    def test_another_agents_request_hides_both_until_the_owner_decides(self):
        new = self.supersede(self.fact)            # the owner's correction
        request = self.store.request_deletion(AGENT_B, self.cmd(), memory_id=new,
                                              action="soft_delete", reason="incorrect")
        self.assertEqual(self.owner_current(), [])
        self.assertEqual(self.agent_current(AGENT_A), [])
        self.assertEqual(self.owner_found(), [])
        self.store.reject_deletion_request(OWNER, self.cmd(), request_id=request.id)
        self.assertEqual(self.owner_current(), [new])

    def test_the_authors_own_request_brings_the_old_fact_back(self):
        new = self.supersede(self.fact, actor=AGENT_A)
        self.store.request_deletion(AGENT_A, self.cmd(), memory_id=new,
                                    action="soft_delete", reason="incorrect")
        self.assertEqual(self.agent_current(AGENT_B), [self.fact])

    def test_another_agents_request_on_an_agents_correction(self):
        new = self.supersede(self.fact, actor=AGENT_A)
        self.store.request_deletion(AGENT_B, self.cmd(), memory_id=new,
                                    action="soft_delete", reason="incorrect")
        self.assertEqual(self.agent_current(AGENT_B), [])

    def test_history_never_marks_the_outdated_fact_current(self):
        new = self.supersede(self.fact)
        self.store.request_deletion(AGENT_B, self.cmd(), memory_id=new,
                                    action="soft_delete", reason="incorrect")
        flags = {m.record.id: m.is_current for m in
                 self.store.agent_view(AGENT_A).list_memories(include_history=True)}
        self.assertEqual(flags, {self.fact: False})

    def test_approving_another_agents_hard_delete_request_archives_the_outdated_fact(self):
        new = self.supersede(self.fact)
        request = self.store.request_deletion(AGENT_B, self.cmd(), memory_id=new,
                                              action="hard_delete", reason="incorrect")
        self.store.approve_deletion_request(
            OWNER, self.cmd(), request_id=request.id, expected_version=self.version(new),
            reason="confirmed", plan=self.store.inspect_hard_delete(new))
        self.assertEqual(self.owner_current(), [])
        self.assertIsNotNone(self.store.get_memory(self.fact, include_hidden=True).archived_at)


class HardDeleteCleanupTests(CurrentRuleTestBase):
    """Review R1: hard-deleting a replacement archives the older version only
    if that older version is not already current."""

    def hard_delete(self, memory_id):
        plan = self.store.inspect_hard_delete(memory_id)
        self.store.hard_delete_memory(OWNER, self.cmd(), plan=plan,
                                      reason="synthetic cleanup")
        return plan

    def test_deleting_a_rejected_proposal_keeps_the_current_fact(self):
        new = self.supersede(self.fact, actor=AGENT_A, memory_type="procedural")
        self.store.reject_procedure(OWNER, self.cmd(), memory_id=new,
                                    expected_version=self.version(new))
        plan = self.hard_delete(new)
        self.assertEqual(plan.archived_older_ids, ())
        self.assertEqual(self.owner_current(), [self.fact])

    def test_deleting_a_soft_deleted_replacement_keeps_the_current_fact(self):
        new = self.supersede(self.fact)
        self.store.soft_delete_memory(OWNER, self.cmd(), memory_id=new,
                                      expected_version=self.version(new),
                                      reason="wrong correction")
        self.hard_delete(new)
        self.assertEqual(self.owner_current(), [self.fact])

    def test_agent_request_on_its_own_rejected_proposal_cannot_archive_the_fact(self):
        new = self.supersede(self.fact, actor=AGENT_A, memory_type="procedural")
        self.store.reject_procedure(OWNER, self.cmd(), memory_id=new,
                                    expected_version=self.version(new))
        request = self.store.request_deletion(AGENT_A, self.cmd(), memory_id=new,
                                              action="hard_delete", reason="incorrect")
        self.store.approve_deletion_request(
            OWNER, self.cmd(), request_id=request.id, expected_version=self.version(new),
            reason="cleanup", plan=self.store.inspect_hard_delete(new))
        self.assertEqual(self.owner_current(), [self.fact])

    def test_deleting_a_live_replacement_still_archives_the_outdated_fact(self):
        new = self.supersede(self.fact)
        plan = self.hard_delete(new)
        self.assertEqual(plan.archived_older_ids, (self.fact,))
        self.assertEqual(self.owner_current(), [])


class ScopeAndChainTests(CurrentRuleTestBase):
    def test_private_replacement_only_replaces_for_the_agent_who_sees_it(self):
        new = self.supersede(self.fact, scope_type="agent_private", agent_id="agent-a",
                             subject_type="agent", subject_id="agent-a",
                             attributed_to="assistant")
        self.assertEqual(self.agent_current(AGENT_A), [new])
        self.assertEqual(self.agent_current(AGENT_B), [self.fact])
        self.assertEqual(self.owner_current(), [new])

    def test_history_flags_follow_the_same_rule(self):
        new = self.supersede(self.fact, actor=AGENT_A, memory_type="procedural")
        flags = {m.record.id: m.is_current for m in
                 self.store.agent_view(AGENT_B).list_memories(include_history=True)}
        self.assertEqual(flags, {self.fact: True})
        self.store.approve_procedure(OWNER, self.cmd(), memory_id=new,
                                     expected_version=self.version(new))
        flags = {m.record.id: m.is_current for m in
                 self.store.agent_view(AGENT_B).list_memories(include_history=True)}
        self.assertEqual(flags, {self.fact: False, new: True})

    def test_a_live_version_further_down_the_chain_still_counts(self):
        middle = self.supersede(self.fact, text="The meeting room is C3.")
        newest = self.supersede(middle, text="The meeting room is D4.")
        self.store.soft_delete_memory(OWNER, self.cmd(), memory_id=middle,
                                      expected_version=self.version(middle),
                                      reason="tidy history")
        self.assertEqual(self.owner_current(), [newest])

    def test_a_dead_end_chain_brings_the_oldest_live_version_back(self):
        middle = self.supersede(self.fact, text="The meeting room is C3.")
        newest = self.supersede(middle, text="The meeting room is D4.")
        self.store.soft_delete_memory(OWNER, self.cmd(), memory_id=newest,
                                      expected_version=self.version(newest),
                                      reason="wrong correction")
        self.assertEqual(self.owner_current(), [middle])


if __name__ == "__main__":
    unittest.main()
