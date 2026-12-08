"""Scope, attribution, and what ordinary reads show.

All data is synthetic.
Run (from the folder that contains memory_system/):
    python -m unittest discover -s memory_system/tests -t . -v
"""

import unittest


from memory_system import (
    AuthorizationError,
    NotFoundError,
)
from memory_system.tests.testkit import (
    LLM_IMPOSTER,
    MIGRATION,
    OWNER,
    SYSTEM,
    StoreTestBase,
)


class ScopeAndAttributionTests(StoreTestBase):
    def _make_scoped_world(self):
        source_id = self.fx.make_source(self.cmd())
        m_global = self.fx.make_memory(
            self.cmd(), source_id, text="Test-Owner moved to City S.")
        m_agent_a = self.fx.make_memory(
            self.cmd(), source_id, text="Agent-A comforted Test-Owner before the move.",
            memory_type="episodic", subject_type="agent", subject_id="agent-a",
            attributed_to="assistant", scope_type="agent_private", agent_id="Agent-A",
            event_status="completed",
        )
        return m_global, m_agent_a

    def test_scope_filtering_separates_global_and_agent_private(self):
        m_global, m_agent_a = self._make_scoped_world()
        global_ids = {m.id for m in self.store.list_memories(scope_type="shared")}
        self.assertEqual(global_ids, {m_global})
        agent_a_ids = {m.id for m in self.store.list_memories(
            scope_type="agent_private", agent_id="Agent-A")}
        self.assertEqual(agent_a_ids, {m_agent_a})
        agent_b_ids = {m.id for m in self.store.list_memories(
            scope_type="agent_private", agent_id="Agent-B")}
        self.assertEqual(agent_b_ids, set())

    def test_subject_and_attribution_are_separate(self):
        source_id = self.fx.make_source(
            self.cmd(), content="Agent-A promised to remind Test-Owner.",
            speaker_role="assistant")
        memory_id = self.fx.make_memory(
            self.cmd(), source_id,
            text="Agent-A promised to remind Test-Owner about the paper.",
            memory_type="episodic", subject_type="agent", subject_id="agent-a",
            attributed_to="assistant", scope_type="agent_private",
            agent_id="Agent-A", event_status="confirmed",
        )
        memory = self.store.get_memory(memory_id)
        self.assertEqual((memory.subject_type, memory.subject_id),
                         ("agent", "agent-a"))
        self.assertEqual(memory.attributed_to, "assistant")

    def test_assistant_evidence_does_not_become_owner_fact_automatically(self):
        # Ingesting assistant speech creates a source only. No user-subject
        # memory exists until a caller explicitly creates one.
        self.fx.make_source(
            self.cmd(), content="You should study biology, Test-Owner!",
            speaker_role="assistant")
        user_facts = self.store.list_memories(subject_type="user")
        self.assertEqual(user_facts, ())

    def test_unauthorized_actors_rejected(self):
        source_id = self.fx.make_source(self.cmd())
        with self.assertRaises(AuthorizationError):
            self.fx.make_source(self.cmd(), actor=LLM_IMPOSTER)
        with self.assertRaises(AuthorizationError):
            self.fx.make_memory(self.cmd(), source_id, actor=LLM_IMPOSTER)
        with self.assertRaises(AuthorizationError):
            self.fx.make_memory(self.cmd(), source_id, actor=MIGRATION)
        with self.assertRaises(AuthorizationError):
            self.store.create_source(
                "not-an-actor", self.cmd(), source_type="conversation",
                speaker_role="user", content="x")

    def test_system_actor_may_create_ordinary_records(self):
        source_id = self.fx.make_source(self.cmd(), actor=SYSTEM)
        memory_id = self.fx.make_memory(self.cmd(), source_id, actor=SYSTEM)
        ops = self.store.list_operations(target_type="memory", target_id=memory_id)
        self.assertEqual(ops[0].actor_type, "system")


class ReadVisibilityTests(StoreTestBase):
    def test_get_memory_hides_soft_deleted_by_default(self):
        source_id, memory_id = self.fx.source_and_memory(self.cmd(), self.cmd())
        self.store.soft_delete_memory(OWNER, self.cmd(), memory_id=memory_id,
                                      expected_version=1, reason="synthetic cleanup")
        with self.assertRaises(NotFoundError):
            self.store.get_memory(memory_id)
        record = self.store.get_memory(memory_id, include_hidden=True)
        self.assertIsNotNone(record.deleted_at)

    def test_list_hides_expired_unless_requested(self):
        source_id = self.fx.make_source(self.cmd())
        memory_id = self.fx.make_memory(
            self.cmd(), source_id, text="Temporary plan.",
            expires_at="2030-01-01T13:00:00+00:00",  # one hour after test epoch
        )
        self.assertEqual(len(self.store.list_memories()), 1)
        self.fx.clock.tick(2 * 3600)  # two hours later -> expired
        self.assertEqual(self.store.list_memories(), ())
        expired = self.store.list_memories(include_expired=True)
        self.assertEqual([m.id for m in expired], [memory_id])

    def test_list_hides_pending_procedures_unless_requested(self):
        source_id = self.fx.make_source(self.cmd())
        self.fx.make_memory(self.cmd(), source_id, text="Proposed workflow.",
                            memory_type="procedural", subject_type="agent",
                            subject_id="agent-a", attributed_to="assistant")
        self.assertEqual(self.store.list_memories(), ())
        self.assertEqual(len(self.store.list_memories(include_unapproved=True)), 1)

    def test_reads_are_not_recorded_in_operations(self):
        source_id, memory_id = self.fx.source_and_memory(self.cmd(), self.cmd())
        before = len(self.store.list_operations())
        self.store.get_memory(memory_id)
        self.store.list_memories()
        self.store.list_memory_sources(memory_id)
        self.store.inspect_dependencies(memory_id)
        self.assertEqual(len(self.store.list_operations()), before)


if __name__ == "__main__":
    unittest.main()
