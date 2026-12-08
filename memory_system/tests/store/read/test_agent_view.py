"""Agent read views (review M5): an agent sees only its own scope plus
shared, and never a hidden memory. Privacy canaries for every hidden state.

All data is synthetic.
Run (from the folder that contains memory_system/):
    python -m unittest discover -s memory_system/tests -t . -v
"""

import unittest
from datetime import timedelta

from memory_system import (
    ActorContext,
    AgentReadView,
    AuthorizationError,
    NotFoundError,
    ValidationError,
    VisibleMemory,
    schema,
)
from memory_system.tests.testkit import (
    AGENT_A,
    AGENT_B,
    LLM_IMPOSTER,
    OWNER,
    SYSTEM,
    StoreTestBase,
)

UNKNOWN_ID = "00000000-0000-4000-8000-999999999999"


class AgentViewTestBase(StoreTestBase):
    def setUp(self):
        super().setUp()
        self.source = self.fx.make_source(self.cmd())
        self.view_a = self.store.agent_view(AGENT_A)
        self.view_b = self.store.agent_view(AGENT_B)

    def memory(self, text, **kwargs):
        return self.fx.make_memory(self.cmd(), self.source, text=text, **kwargs)

    def private(self, text, agent_id, **kwargs):
        return self.memory(text, scope_type="agent_private", agent_id=agent_id,
                           subject_type="agent", subject_id=agent_id,
                           attributed_to="assistant", **kwargs)

    def version(self, memory_id):
        return self.store.get_memory(memory_id, include_hidden=True).row_version

    @staticmethod
    def ids(results):
        return {r.record.id for r in results}

    def assert_hidden_from(self, view, memory_id):
        self.assertNotIn(memory_id, self.ids(view.list_memories()))
        self.assertNotIn(memory_id, self.ids(view.list_memories(include_history=True)))
        with self.assertRaises(NotFoundError):
            view.get_memory(memory_id)
        with self.assertRaises(NotFoundError):
            view.get_memory(memory_id, include_history=True)


class BuildingViewsTests(AgentViewTestBase):
    def test_view_is_built_only_for_an_agent_actor(self):
        self.assertIsInstance(self.view_a, AgentReadView)
        self.assertEqual(self.view_a.agent_id, "agent-a")
        for actor in (OWNER, SYSTEM, LLM_IMPOSTER, "agent-a", None):
            with self.assertRaises(AuthorizationError):
                self.store.agent_view(actor)

    def test_view_needs_a_valid_agent_id(self):
        with self.assertRaises(ValidationError):
            self.store.agent_view(ActorContext(actor_type="agent", actor_id=" "))

    def test_view_filters_cannot_name_another_scope(self):
        # The view's scope is fixed: agent_id is not a filter it accepts, and
        # an unknown filter name is refused rather than ignored.
        for call in (lambda: self.view_a.list_memories(agent_id="agent-b"),
                     lambda: self.view_a.search("x", agent_id="agent-b"),
                     lambda: self.view_a.hybrid_search("x", agent_id="agent-b"),
                     lambda: self.view_a.list_memories(colour="red")):
            with self.assertRaises(ValidationError):
                call()

    def test_view_holds_no_administrative_or_write_method(self):
        public = {name for name in dir(self.view_a) if not name.startswith("_")}
        self.assertEqual(public, {"agent_id", "get_memory", "list_memories", "search",
                                  "vector_search", "hybrid_search", "versions",
                                  "count_memories", "list_my_deletion_requests"})

    def test_view_returns_visible_memory_records(self):
        shared = self.memory("Fact shared with every agent.")
        result = self.view_a.get_memory(shared)
        self.assertIsInstance(result, VisibleMemory)
        self.assertEqual(result.record.text, "Fact shared with every agent.")
        self.assertTrue(result.is_current)


class ScopeTests(AgentViewTestBase):
    def test_agent_sees_shared_and_its_own_private_only(self):
        shared = self.memory("Shared fact.")
        own_a = self.private("Agent-A private episode.", "agent-a")
        own_b = self.private("Agent-B private episode.", "agent-b")
        self.assertEqual(self.ids(self.view_a.list_memories()), {shared, own_a})
        self.assertEqual(self.ids(self.view_b.list_memories()), {shared, own_b})
        self.assertEqual(self.view_a.count_memories(), 2)
        self.assert_hidden_from(self.view_a, own_b)
        self.assert_hidden_from(self.view_b, own_a)

    def test_scope_filter_cannot_widen_access(self):
        self.private("Agent-B private episode.", "agent-b")
        own_a = self.private("Agent-A private episode.", "agent-a")
        self.assertEqual(
            self.ids(self.view_a.list_memories(scope_type="agent_private")), {own_a})

    def test_another_agents_memory_and_an_unknown_id_give_the_same_error(self):
        own_b = self.private("Agent-B private episode.", "agent-b")
        with self.assertRaises(NotFoundError) as hidden:
            self.view_a.get_memory(own_b)
        with self.assertRaises(NotFoundError) as unknown:
            self.view_a.get_memory(UNKNOWN_ID)
        self.assertEqual(str(hidden.exception).replace(own_b, "<id>"),
                         str(unknown.exception).replace(UNKNOWN_ID, "<id>"))

    def test_field_filters_still_apply_inside_the_scope(self):
        fact = self.memory("Shared fact.")
        self.private("Agent-A episode.", "agent-a", memory_type="episodic",
                     event_status="completed")
        self.assertEqual(self.ids(self.view_a.list_memories(memory_type="semantic")),
                         {fact})


class HiddenStateCanaryTests(AgentViewTestBase):
    """Each hidden state, once on a shared and once on the agent's own memory."""

    def _both_scopes(self):
        return (self.memory("Canary shared fact."),
                self.private("Canary private episode.", "agent-a"))

    def test_soft_deleted_memories_never_appear(self):
        for mid in self._both_scopes():
            self.store.soft_delete_memory(OWNER, self.cmd(), memory_id=mid,
                                          expected_version=self.version(mid),
                                          reason="synthetic cleanup")
            self.assert_hidden_from(self.view_a, mid)

    def test_archived_memories_never_appear(self):
        for mid in self._both_scopes():
            self.store.archive_memory(OWNER, self.cmd(), memory_id=mid,
                                      expected_version=self.version(mid))
            self.assert_hidden_from(self.view_a, mid)

    def test_pending_deletion_memories_never_appear_even_to_the_requester(self):
        for mid in self._both_scopes():
            self.store.request_deletion(AGENT_A, self.cmd(), memory_id=mid,
                                        action="soft_delete", reason="outdated")
            self.assert_hidden_from(self.view_a, mid)

    def test_expired_memories_never_appear(self):
        for mid in self._both_scopes():
            soon = self.fx.clock.current + timedelta(seconds=5)
            self.store.set_expiration(OWNER, self.cmd(), memory_id=mid,
                                      expires_at=schema.format_timestamp(soon),
                                      expected_version=self.version(mid))
            self.fx.clock.tick(10)
            self.assert_hidden_from(self.view_a, mid)

    def test_unapproved_procedures_never_appear_even_to_their_author(self):
        pending = self.private("Canary procedure.", "agent-a", memory_type="procedural",
                               actor=AGENT_A)
        self.assertEqual(self.store.get_memory(pending).approval_state, "pending")
        self.assert_hidden_from(self.view_a, pending)
        rejected = self.private("Canary rejected procedure.", "agent-a",
                                memory_type="procedural", actor=AGENT_A)
        self.store.reject_procedure(OWNER, self.cmd(), memory_id=rejected,
                                    expected_version=self.version(rejected))
        self.assert_hidden_from(self.view_a, rejected)

    def test_hidden_memories_are_not_counted(self):
        shared, own = self._both_scopes()
        self.assertEqual(self.view_a.count_memories(), 2)
        self.store.archive_memory(OWNER, self.cmd(), memory_id=shared,
                                  expected_version=self.version(shared))
        self.assertEqual(self.view_a.count_memories(), 1)

    def test_owner_reads_are_unchanged(self):
        own_b = self.private("Agent-B private episode.", "agent-b")
        self.assertIn(own_b, {m.id for m in self.store.list_memories()})


class HistoryTests(AgentViewTestBase):
    def _supersede(self, old_id, text):
        return self.store.supersede_memory(
            OWNER, self.cmd(), old_memory_id=old_id,
            expected_old_version=self.version(old_id), text=text,
            memory_type="semantic", subject_type="user", subject_id="test-owner",
            attributed_to="user", scope_type="shared", content_mode="factual",
            epistemic_status="asserted", event_status="not_applicable",
            evidence=[(self.source, "primary")], reason="synthetic life change",
        ).outcome_ids("memory")[0]

    def test_superseded_versions_appear_only_with_include_history(self):
        old = self.memory("Test-Owner planned to move to City N.")
        new = self._supersede(old, "Test-Owner now plans to stay in City S.")
        self.assertEqual(self.ids(self.view_a.list_memories()), {new})
        with self.assertRaises(NotFoundError):
            self.view_a.get_memory(old)
        history = {r.record.id: r.is_current
                   for r in self.view_a.list_memories(include_history=True)}
        self.assertEqual(history, {old: False, new: True})
        self.assertFalse(self.view_a.get_memory(old, include_history=True).is_current)

    def test_history_never_shows_hidden_older_versions(self):
        old = self.memory("Test-Owner planned to move to City N.")
        self._supersede(old, "Test-Owner now plans to stay in City S.")
        self.store.archive_memory(OWNER, self.cmd(), memory_id=old,
                                  expected_version=self.version(old))
        self.assert_hidden_from(self.view_a, old)

    def test_history_never_shows_another_agents_private_versions(self):
        old = self.private("Agent-B old episode.", "agent-b", actor=AGENT_B)
        self.store.supersede_memory(
            AGENT_B, self.cmd(), old_memory_id=old,
            expected_old_version=self.version(old), text="Agent-B new episode.",
            memory_type="semantic", subject_type="agent", subject_id="agent-b",
            attributed_to="assistant", scope_type="agent_private", agent_id="agent-b",
            content_mode="factual", epistemic_status="asserted",
            event_status="not_applicable", evidence=[(self.source, "primary")],
        )
        self.assertEqual(self.ids(self.view_a.list_memories(include_history=True)), set())


class OwnDeletionRequestsTests(AgentViewTestBase):
    def test_agent_lists_only_its_own_requests(self):
        first = self.memory("Shared fact one.")
        second = self.memory("Shared fact two.")
        mine = self.store.request_deletion(AGENT_A, self.cmd(), memory_id=first,
                                           action="soft_delete", reason="outdated")
        self.store.request_deletion(AGENT_B, self.cmd(), memory_id=second,
                                    action="soft_delete", reason="duplicate")
        self.assertEqual([r.id for r in self.view_a.list_my_deletion_requests()],
                         [mine.id])
        self.assertEqual(self.view_a.list_my_deletion_requests(status="rejected"), ())

    def test_owner_requests_are_not_an_agents_even_with_the_same_id(self):
        view = self.store.agent_view(ActorContext(actor_type="agent", actor_id="test-owner"))
        target = self.memory("Shared fact.")
        self.store.request_deletion(OWNER, self.cmd(), memory_id=target,
                                    action="soft_delete", reason="owner cleanup")
        self.assertEqual(view.list_my_deletion_requests(), ())

    def test_bad_limits_are_rejected(self):
        for bad in (0, -1, True, "5"):
            with self.assertRaises(ValidationError):
                self.view_a.list_memories(limit=bad)
            with self.assertRaises(ValidationError):
                self.view_a.list_my_deletion_requests(limit=bad)


if __name__ == "__main__":
    unittest.main()
