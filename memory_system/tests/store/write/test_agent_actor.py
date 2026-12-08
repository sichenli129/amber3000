"""The `agent` actor: narrow rights and own-scope isolation (Lesson 1).

An agent is an LLM agent's write, authenticated by the host. It may add new
knowledge (sources, memories, evidence, non-supersedes links, supersession)
only in shared scope or its own agent_private scope. It may not edit, hide,
delete, or approve anything.

All data is synthetic (Test-Owner, Agent-A/Agent-B).
Run (from the folder that contains memory_system/):
    python -m unittest discover -s memory_system/tests -t . -v
"""

import unittest

from memory_system import AuthorizationError, DuplicateCommandError
from memory_system.tests.testkit import (
    AGENT_A,
    AGENT_B,
    OWNER,
    MemoryV2Fixture,
    command_id,
)


class AgentTestBase(unittest.TestCase):
    def setUp(self):
        self.fx = MemoryV2Fixture()
        self.addCleanup(self.fx.close)
        self.store = self.fx.store
        self._n = 0

    def cmd(self) -> str:
        self._n += 1
        return command_id(self._n)

    def private_memory(self, agent, text="Synthetic private episode."):
        source = self.fx.make_source(self.cmd(), content=text, actor=agent,
                                     agent_id=agent.actor_id, speaker_role="assistant")
        return self.fx.make_memory(
            self.cmd(), source, text=text, actor=agent,
            memory_type="episodic", subject_type="agent", subject_id=agent.actor_id,
            attributed_to="assistant", scope_type="agent_private",
            agent_id=agent.actor_id, event_status="completed",
        )

    def shared_memory(self, actor=OWNER, text="Test-Owner studies at University A."):
        source = self.fx.make_source(self.cmd(), content=text, actor=actor)
        return self.fx.make_memory(self.cmd(), source, text=text, actor=actor)

    def assert_no_new_operations(self, before_count):
        self.assertEqual(len(self.store.list_operations(limit=10_000)), before_count)

    def op_count(self):
        return len(self.store.list_operations(limit=10_000))


class AgentMayAddKnowledgeTests(AgentTestBase):
    def test_agent_creates_shared_and_own_private_memories(self):
        shared = self.shared_memory(actor=AGENT_A)
        private = self.private_memory(AGENT_A)
        self.assertEqual(self.store.get_memory(shared).scope_type, "shared")
        mem = self.store.get_memory(private)
        self.assertEqual((mem.scope_type, mem.agent_id), ("agent_private", "agent-a"))

    def test_agent_writes_are_audited_as_that_agent(self):
        mem = self.shared_memory(actor=AGENT_A)
        ops = self.store.list_operations(target_id=mem)
        self.assertTrue(ops)
        self.assertEqual({(o.actor_type, o.actor_id) for o in ops},
                         {("agent", "agent-a")})

    def test_agent_adds_evidence_links_and_supersedes_visible_memories(self):
        shared = self.shared_memory()
        own = self.private_memory(AGENT_A)
        extra = self.fx.make_source(self.cmd(), content="Supporting note.",
                                    actor=AGENT_A)
        self.store.add_memory_source(AGENT_A, self.cmd(), memory_id=shared,
                                     source_id=extra, evidence_role="supporting",
                                     expected_version=1)
        self.store.create_memory_link(AGENT_A, self.cmd(), from_memory_id=own,
                                      to_memory_id=shared, link_type="supports")
        new_source = self.fx.make_source(self.cmd(), actor=AGENT_A,
                                         content="Test-Owner now studies at University B.")
        receipt = self.store.supersede_memory(
            AGENT_A, self.cmd(), old_memory_id=shared,
            expected_old_version=self.store.get_memory(shared).row_version,
            text="Test-Owner currently studies at University B.",
            memory_type="semantic", subject_type="user", subject_id="test-owner",
            attributed_to="user", scope_type="shared", content_mode="factual",
            epistemic_status="asserted", event_status="not_applicable",
            evidence=[(new_source, "primary")],
        )
        # Receipt covers the new memory and the version-bumped old one.
        (new_id,) = set(receipt.outcome_ids("memory")) - {shared}
        current = {m.id for m in self.store.list_memories()}
        self.assertIn(new_id, current)
        self.assertNotIn(shared, current)  # old fact is now history, not current

    def test_agent_procedure_stays_pending_and_agent_cannot_approve(self):
        source = self.fx.make_source(self.cmd(), actor=AGENT_A,
                                     content="Read the docs before editing.")
        proc = self.fx.make_memory(
            self.cmd(), source, actor=AGENT_A, text="Read the docs before editing.",
            memory_type="procedural", subject_type="agent", subject_id="agent-a",
            attributed_to="assistant",
        )
        self.assertEqual(self.store.get_memory(proc).approval_state, "pending")
        with self.assertRaises(AuthorizationError):
            self.store.approve_procedure(AGENT_A, self.cmd(), memory_id=proc,
                                         expected_version=1)


class AgentScopeIsolationTests(AgentTestBase):
    def test_agent_cannot_write_into_another_agents_private_scope(self):
        source = self.fx.make_source(self.cmd(), actor=AGENT_A)
        before = self.op_count()
        with self.assertRaises(AuthorizationError):
            self.fx.make_memory(self.cmd(), source, actor=AGENT_A,
                                scope_type="agent_private", agent_id="agent-b")
        with self.assertRaises(AuthorizationError):
            self.fx.make_source(self.cmd(), actor=AGENT_A, agent_id="agent-b")
        self.assert_no_new_operations(before)

    def test_agent_cannot_cite_another_agents_source(self):
        b_source = self.fx.make_source(self.cmd(), actor=AGENT_B, agent_id="agent-b",
                                       content="Agent-B private conversation.")
        shared = self.shared_memory()
        before = self.op_count()
        with self.assertRaises(AuthorizationError):
            self.fx.make_memory(self.cmd(), b_source, actor=AGENT_A)
        with self.assertRaises(AuthorizationError):
            self.store.add_memory_source(AGENT_A, self.cmd(), memory_id=shared,
                                         source_id=b_source, evidence_role="supporting",
                                         expected_version=1)
        self.assert_no_new_operations(before)

    def test_agent_cannot_touch_another_agents_private_memory(self):
        b_private = self.private_memory(AGENT_B)
        a_private = self.private_memory(AGENT_A)
        a_source = self.fx.make_source(self.cmd(), actor=AGENT_A)
        before = self.op_count()
        with self.assertRaises(AuthorizationError):
            self.store.add_memory_source(AGENT_A, self.cmd(), memory_id=b_private,
                                         source_id=a_source, evidence_role="supporting",
                                         expected_version=1)
        with self.assertRaises(AuthorizationError):
            self.store.create_memory_link(AGENT_A, self.cmd(), from_memory_id=a_private,
                                          to_memory_id=b_private, link_type="supports")
        with self.assertRaises(AuthorizationError):
            self.store.supersede_memory(
                AGENT_A, self.cmd(), old_memory_id=b_private, expected_old_version=1,
                text="Rewritten by the wrong agent.", memory_type="episodic",
                subject_type="agent", subject_id="agent-b", attributed_to="assistant",
                scope_type="shared", content_mode="factual",
                epistemic_status="asserted", event_status="completed",
                evidence=[(a_source, "primary")],
            )
        self.assert_no_new_operations(before)
        self.assertEqual(self.store.get_memory(b_private).row_version, 1)

    def test_agent_cannot_create_bare_supersedes_link(self):
        older = self.shared_memory(text="Old shared fact.")
        newer = self.shared_memory(text="New shared fact.")
        with self.assertRaises(AuthorizationError):
            self.store.create_memory_link(AGENT_A, self.cmd(), from_memory_id=newer,
                                          to_memory_id=older, link_type="supersedes")

    def _supersede(self, actor, old, *, scope_type, agent_id=None, text="Replacement."):
        source = self.fx.make_source(self.cmd(), actor=actor, content=text,
                                     agent_id=agent_id)
        return self.store.supersede_memory(
            actor, self.cmd(), old_memory_id=old,
            expected_old_version=self.store.get_memory(old).row_version,
            text=text, memory_type="semantic", subject_type="user",
            subject_id="test-owner", attributed_to="user", scope_type=scope_type,
            agent_id=agent_id, content_mode="factual", epistemic_status="asserted",
            event_status="not_applicable", evidence=[(source, "primary")])

    def test_private_replacement_cannot_hide_shared_memory(self):
        # Review finding H1: an agent superseded the owner's shared fact with its
        # own private "junk", hiding the fact from every other agent.
        shared = self.shared_memory(text="Owner lives in Beijing.")
        before = self.op_count()
        with self.assertRaises(AuthorizationError):
            self._supersede(AGENT_A, shared, scope_type="agent_private",
                            agent_id="agent-a", text="junk")
        visible = {m.id for m in self.store.list_memories(scope_type="shared")}
        self.assertIn(shared, visible)
        self.assertEqual(self.op_count(), before + 1)  # only the junk source exists

    def test_agent_supersede_must_stay_in_the_same_scope(self):
        own_private = self.private_memory(AGENT_A)
        with self.assertRaises(AuthorizationError):  # private -> shared
            self._supersede(AGENT_A, own_private, scope_type="shared")
        # Same-scope replacements stay allowed.
        self._supersede(AGENT_A, own_private, scope_type="agent_private",
                        agent_id="agent-a", text="Updated private episode.")
        shared = self.shared_memory(text="Shared fact v1.")
        self._supersede(AGENT_A, shared, scope_type="shared", text="Shared fact v2.")

    def test_agent_cannot_build_on_hidden_memories(self):
        # Review finding L3: agents could attach evidence to (or link, or
        # supersede) memories that ordinary reads hide from them.
        deleted = self.shared_memory(text="Soft-deleted fact.")
        self.store.soft_delete_memory(OWNER, self.cmd(), memory_id=deleted,
                                      expected_version=1, reason="owner hides")
        archived = self.shared_memory(text="Archived fact.")
        self.store.archive_memory(OWNER, self.cmd(), memory_id=archived,
                                  expected_version=1)
        pending = self.shared_memory(text="Pending-deletion fact.")
        self.store.request_deletion(AGENT_B, self.cmd(), memory_id=pending,
                                    action="soft_delete", reason="owner_request")
        visible = self.shared_memory(text="Visible fact.")
        source = self.fx.make_source(self.cmd(), actor=AGENT_A)
        before = self.op_count()
        for hidden in (deleted, archived, pending):
            version = self.store.get_memory(hidden, include_hidden=True).row_version
            with self.assertRaises(AuthorizationError, msg=hidden):
                self.store.add_memory_source(AGENT_A, self.cmd(), memory_id=hidden,
                                             source_id=source,
                                             evidence_role="supporting",
                                             expected_version=version)
            with self.assertRaises(AuthorizationError, msg=hidden):
                self.store.create_memory_link(AGENT_A, self.cmd(), from_memory_id=visible,
                                              to_memory_id=hidden, link_type="supports")
        with self.assertRaises(AuthorizationError):
            self._supersede(AGENT_A, archived, scope_type="shared")
        self.assertEqual(self.op_count(), before + 1)  # only _supersede's own source

    def test_owner_is_not_bound_by_agent_scope_guards(self):
        b_private = self.private_memory(AGENT_B)
        source = self.fx.make_source(self.cmd())
        self.store.add_memory_source(OWNER, self.cmd(), memory_id=b_private,
                                     source_id=source, evidence_role="supporting",
                                     expected_version=1)


class AgentCannotEditHideOrDeleteTests(AgentTestBase):
    def test_every_edit_hide_delete_and_approval_is_denied(self):
        shared = self.shared_memory(actor=AGENT_A)
        source = self.store.list_memory_sources(shared)[0].source_id
        link_target = self.shared_memory(actor=AGENT_A, text="Another shared fact.")
        link = self.store.create_memory_link(
            AGENT_A, self.cmd(), from_memory_id=link_target, to_memory_id=shared,
            link_type="supports").outcome_ids("memory_link")[0]
        version = self.store.get_memory(shared).row_version
        denied = {
            "correct_memory_text": lambda c: self.store.correct_memory_text(
                AGENT_A, c, memory_id=shared, new_text="Typo fixed.",
                expected_version=version, reason="typo"),
            "update_memory_metadata": lambda c: self.store.update_memory_metadata(
                AGENT_A, c, memory_id=shared, changes={"epistemic_status": "verified"},
                expected_version=version),
            "set_expiration": lambda c: self.store.set_expiration(
                AGENT_A, c, memory_id=shared, expires_at="2031-01-01T00:00:00Z",
                expected_version=version),
            "change_evidence_role": lambda c: self.store.change_evidence_role(
                AGENT_A, c, memory_id=shared, source_id=source, new_role="context",
                expected_version=version),
            "remove_memory_source": lambda c: self.store.remove_memory_source(
                AGENT_A, c, memory_id=shared, source_id=source,
                expected_version=version, reason="remove"),
            "remove_memory_link": lambda c: self.store.remove_memory_link(
                AGENT_A, c, link_id=link, reason="remove"),
            "archive_memory": lambda c: self.store.archive_memory(
                AGENT_A, c, memory_id=shared, expected_version=version),
            "unarchive_memory": lambda c: self.store.unarchive_memory(
                AGENT_A, c, memory_id=shared, expected_version=version),
            "soft_delete_memory": lambda c: self.store.soft_delete_memory(
                AGENT_A, c, memory_id=shared, expected_version=version, reason="forget"),
            "restore_memory": lambda c: self.store.restore_memory(
                AGENT_A, c, memory_id=shared, expected_version=version),
            "reject_procedure": lambda c: self.store.reject_procedure(
                AGENT_A, c, memory_id=shared, expected_version=version),
            "hard_delete_memory": lambda c: self.store.hard_delete_memory(
                AGENT_A, c, plan=self.store.inspect_hard_delete(shared), reason="erase"),
            "erase_source": lambda c: self.store.erase_source(
                AGENT_A, c, plan=self.store.inspect_source_erasure(source),
                reason="erase"),
        }
        before = self.op_count()
        for name, call in denied.items():
            with self.assertRaises(AuthorizationError, msg=name):
                call(self.cmd())
        self.assert_no_new_operations(before)
        self.assertEqual(self.store.get_memory(shared).row_version, version)


class AgentReplayTests(AgentTestBase):
    def test_same_agent_retry_returns_receipt(self):
        cmd = self.cmd()
        kwargs = dict(source_type="conversation", speaker_role="assistant",
                      content="Agent retry-safe message.")
        first = self.store.create_source(AGENT_A, cmd, **kwargs)
        retry = self.store.create_source(AGENT_A, cmd, **kwargs)
        self.assertEqual(retry.outcome_ids("source"), first.outcome_ids("source"))

    def test_another_agent_cannot_replay_command_for_its_receipt(self):
        cmd = self.cmd()
        kwargs = dict(source_type="conversation", speaker_role="assistant",
                      content="Agent-A message.")
        self.store.create_source(AGENT_A, cmd, **kwargs)
        with self.assertRaises(DuplicateCommandError):
            self.store.create_source(AGENT_B, cmd, **kwargs)
        self.assertEqual(len(self.store.list_operations(transaction_id=cmd)), 1)


if __name__ == "__main__":
    unittest.main()
