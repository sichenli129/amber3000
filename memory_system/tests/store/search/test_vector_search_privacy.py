"""Privacy canaries for meaning (vector) search.

Each test puts a hidden memory that is a *better* match than the visible
one (another agent's private memory, or a deleted, archived, expired,
unapproved or pending-deletion one, all embedded before they were hidden)
and proves the reader never sees it: not in the results, not by taking a
place in the top-k, not by changing a visible result's score, and not
after a permanent deletion run by another store instance.

Weakening the filter-first rule (scoring every vector, then filtering) or
the scope rule makes these fail.

Run (from the folder that contains memory_system/):
    python -m unittest discover -s memory_system/tests -t . -v
"""

import unittest

from memory_system import MemoryStore
from memory_system.tests.store.search.test_vector_search import SYNONYMS, VectorSearchTestBase
from memory_system.tests.fake_embedder import HashingEmbedder
from memory_system.tests.testkit import AGENT_A, AGENT_B, OWNER

VISIBLE = "Test-Owner sometimes drinks coffee."
BETTER_MATCH = "Test-Owner drinks a latte, an espresso and 咖啡 daily."
QUERY = "latte espresso 咖啡"


class ScopeTests(VectorSearchTestBase):
    def setUp(self):
        super().setUp()
        self.shared = self.memory(VISIBLE)
        source = self.fx.make_source(self.cmd(), actor=AGENT_B,
                                     agent_id="agent-b", content="private")
        self.private_b = self.fx.make_memory(
            self.cmd(), source, text=BETTER_MATCH, actor=AGENT_B,
            scope_type="agent_private", agent_id="agent-b")
        self.store.sync_embeddings()
        self.view_a = self.store.agent_view(AGENT_A)

    def test_another_agents_private_memory_is_never_returned(self):
        hits = self.view_a.vector_search(QUERY, limit=50)
        self.assertEqual(self.ids(hits), [self.shared])
        # Agent B sees its own private memory first; the owner sees both.
        self.assertEqual(self.ids(self.store.agent_view(AGENT_B).vector_search(QUERY))[0],
                         self.private_b)
        self.assertEqual(set(self.ids(self.store.vector_search_memories(QUERY))),
                         {self.shared, self.private_b})

    def test_a_hidden_better_match_never_takes_the_top_place(self):
        # Filter first: with limit=1 the visible memory is still returned.
        self.assertEqual(self.ids(self.view_a.vector_search(QUERY, limit=1)),
                         [self.shared])

    def test_scores_do_not_depend_on_hidden_memories(self):
        before = self.view_a.vector_search(QUERY)[0].score
        for _ in range(3):  # more hidden near-duplicates
            source = self.fx.make_source(self.cmd(), actor=AGENT_B,
                                         agent_id="agent-b", content="private")
            self.fx.make_memory(self.cmd(), source, text=BETTER_MATCH, actor=AGENT_B,
                                scope_type="agent_private", agent_id="agent-b")
        self.store.sync_embeddings()
        hits = self.view_a.vector_search(QUERY)
        self.assertEqual(self.ids(hits), [self.shared])
        self.assertEqual(hits[0].score, before)

    def test_scope_filter_cannot_widen_access(self):
        self.assertEqual(self.view_a.vector_search(QUERY, scope_type="agent_private"), ())


class HiddenStateTests(VectorSearchTestBase):
    def hide_and_check(self, hide):
        visible = self.memory(VISIBLE)
        hidden = self.memory(BETTER_MATCH)
        self.store.sync_embeddings()  # embedded while still visible
        hide(hidden)
        for hits in (self.store.vector_search_memories(QUERY, include_history=True),
                     self.store.agent_view(AGENT_A).vector_search(
                         QUERY, include_history=True, limit=1)):
            self.assertEqual(self.ids(hits), [visible])

    def test_soft_deleted(self):
        self.hide_and_check(lambda m: self.store.soft_delete_memory(
            OWNER, self.cmd(), memory_id=m, expected_version=1, reason="test"))

    def test_archived(self):
        self.hide_and_check(lambda m: self.store.archive_memory(
            OWNER, self.cmd(), memory_id=m, expected_version=1))

    def test_expired(self):
        def expire(m):
            self.store.set_expiration(OWNER, self.cmd(), memory_id=m,
                                      expires_at="2030-01-01T12:00:30Z",
                                      expected_version=1)
            self.fx.clock.tick(120)
        self.hide_and_check(expire)

    def test_pending_deletion_request(self):
        self.hide_and_check(lambda m: self.store.request_deletion(
            AGENT_A, self.cmd(), memory_id=m, action="soft_delete", reason="outdated"))

    def test_unapproved_procedure(self):
        visible = self.memory(VISIBLE)
        pending = self.memory(BETTER_MATCH, memory_type="procedural")
        self.store.sync_embeddings()  # pending procedures are embedded ahead
        self.assertEqual(self.ids(self.store.vector_search_memories(QUERY)), [visible])
        self.store.approve_procedure(OWNER, self.cmd(), memory_id=pending,
                                     expected_version=1)
        self.assertEqual(self.ids(self.store.vector_search_memories(QUERY))[0], pending)


class OtherInstanceTests(VectorSearchTestBase):
    def test_a_deletion_by_another_instance_is_effective_at_once(self):
        mem = self.memory(BETTER_MATCH)
        self.store.sync_embeddings()
        view = self.store.agent_view(AGENT_A)
        self.assertEqual(self.ids(view.vector_search(QUERY)), [mem])
        other = MemoryStore(self.fx.db_path, clock=self.fx.clock,
                            uuid_factory=self.fx.uuids).open()
        self.addCleanup(other.close)
        other.hard_delete_memory(OWNER, self.cmd(),
                                 plan=other.inspect_hard_delete(mem), reason="privacy")
        # No cached vectors: the long-lived store misses it on its next search.
        self.assertEqual(view.vector_search(QUERY), ())

    def test_the_view_exposes_no_vector_administration(self):
        view = self.store.agent_view(AGENT_A)
        for name in ("sync_embeddings", "drop_embeddings", "embedding_status",
                     "vector_search_memories"):
            self.assertFalse(hasattr(view, name), name)


if __name__ == "__main__":
    unittest.main()
