"""Search privacy canaries: agent scope, hidden states, and permanent deletion.

The index only proposes candidates; these tests prove the canonical
visibility rules still decide what an agent sees, and that erased text
leaves the index at once and never reaches the database files.

All data is synthetic.
Run (from the folder that contains memory_system/):
    python -m unittest discover -s memory_system/tests -t . -v
"""

import os
import unittest
from datetime import timedelta

from memory_system import MemoryStore, backup_database, schema
from memory_system.tests.testkit import AGENT_A, AGENT_B, OWNER, StoreTestBase

CANARY = "zebracanary"


class SearchPrivacyTestBase(StoreTestBase):
    def setUp(self):
        super().setUp()
        self.source = self.fx.make_source(self.cmd())
        self.view_a = self.store.agent_view(AGENT_A)

    def memory(self, text=f"Canary {CANARY} fact.", **kwargs):
        return self.fx.make_memory(self.cmd(), self.source, text=text, **kwargs)

    def private(self, agent_id, **kwargs):
        return self.memory(scope_type="agent_private", agent_id=agent_id,
                           subject_type="agent", subject_id=agent_id,
                           attributed_to="assistant", **kwargs)

    def version(self, memory_id):
        return self.store.get_memory(memory_id, include_hidden=True).row_version

    def agent_finds(self, view=None, **kwargs):
        view = view or self.view_a
        found = {h.memory.record.id for h in view.search(CANARY, **kwargs)}
        found |= {h.memory.record.id
                  for h in view.search(CANARY, include_history=True, **kwargs)}
        return found

    def index_tables(self):
        return [row[0] for row in self.store._conn.execute(
            "SELECT name FROM sqlite_temp_master WHERE type = 'table' "
            "AND sql LIKE 'CREATE VIRTUAL TABLE%'")]

    def index_mentions(self, word):
        return sum(self.store._conn.execute(
            f"SELECT count(*) FROM temp.{table} WHERE tokens LIKE ?",
            (f"%{word}%",)).fetchone()[0] for table in self.index_tables())

    def score(self, view=None, query=CANARY):
        (hit,) = (view or self.view_a).search(query)
        return hit.score


class AgentScopeTests(SearchPrivacyTestBase):
    def test_agent_never_finds_another_agents_private_memory(self):
        shared = self.memory()
        own = self.private("agent-a")
        other = self.private("agent-b")
        self.assertEqual(self.agent_finds(), {shared, own})
        self.assertEqual(self.agent_finds(self.store.agent_view(AGENT_B)), {shared, other})

    def test_scope_filter_cannot_widen_search(self):
        self.private("agent-b")
        self.assertEqual(self.agent_finds(scope_type="agent_private"), set())

    def test_owner_search_sees_every_scope(self):
        ids = {self.private("agent-a"), self.private("agent-b"), self.memory()}
        self.assertEqual({h.memory.record.id for h in self.store.search_memories(CANARY)},
                         ids)


class HiddenStateTests(SearchPrivacyTestBase):
    def _check_hidden(self, hide):
        for mid in (self.memory(), self.private("agent-a")):
            hide(mid)
            self.assertNotIn(mid, self.agent_finds())
            self.assertNotIn(mid, {h.memory.record.id
                                   for h in self.store.search_memories(CANARY)})

    def test_soft_deleted(self):
        self._check_hidden(lambda mid: self.store.soft_delete_memory(
            OWNER, self.cmd(), memory_id=mid, expected_version=self.version(mid),
            reason="synthetic cleanup"))

    def test_archived(self):
        self._check_hidden(lambda mid: self.store.archive_memory(
            OWNER, self.cmd(), memory_id=mid, expected_version=self.version(mid)))

    def test_pending_deletion(self):
        self._check_hidden(lambda mid: self.store.request_deletion(
            AGENT_A, self.cmd(), memory_id=mid, action="soft_delete", reason="outdated"))

    def test_expired(self):
        def expire(mid):
            soon = self.fx.clock.current + timedelta(seconds=5)
            self.store.set_expiration(OWNER, self.cmd(), memory_id=mid,
                                      expires_at=schema.format_timestamp(soon),
                                      expected_version=self.version(mid))
            self.fx.clock.tick(10)
        self._check_hidden(expire)

    def test_unapproved_procedure(self):
        pending = self.private("agent-a", memory_type="procedural", actor=AGENT_A)
        self.assertNotIn(pending, self.agent_finds())


class ScoreIsolationTests(SearchPrivacyTestBase):
    """Review H1: hidden text must not move a visible result's score.

    BM25 weighs a word by how many indexed memories contain it, so an index
    that held hidden rows would let an agent count a word in another agent's
    private (or deleted) memories by watching its own score.
    """

    def setUp(self):
        super().setUp()
        self.memory(actor=AGENT_A)
        for i in range(5):
            self.memory(text=f"Filler memory number {i}.")
        self.baseline = self.score()

    def test_other_agents_private_memories_do_not_change_the_score(self):
        for _ in range(3):
            self.private("agent-b", actor=AGENT_B)
        self.assertEqual(self.score(), self.baseline)

    def test_hidden_memories_do_not_change_the_score(self):
        deleted = self.memory()
        self.store.soft_delete_memory(OWNER, self.cmd(), memory_id=deleted,
                                      expected_version=1, reason="synthetic cleanup")
        archived = self.memory()
        self.store.archive_memory(OWNER, self.cmd(), memory_id=archived,
                                  expected_version=1)
        self.memory(memory_type="procedural")  # pending approval
        pending = self.memory()
        self.store.request_deletion(AGENT_A, self.cmd(), memory_id=pending,
                                    action="soft_delete", reason="outdated")
        self.assertEqual(self.score(), self.baseline)

    def test_an_expired_memory_stops_counting(self):
        soon = schema.format_timestamp(self.fx.clock.current + timedelta(seconds=5))
        self.memory(expires_at=soon)
        self.assertNotEqual(self.score_any(), self.baseline)
        self.fx.clock.tick(10)
        self.assertEqual(self.score(), self.baseline)

    def test_each_agent_ranks_within_its_own_scope(self):
        self.private("agent-b", actor=AGENT_B)
        view_b = self.store.agent_view(AGENT_B)
        self.assertEqual(self.score(), self.baseline)
        self.assertEqual(len(view_b.search(CANARY)), 2)  # shared + its own private
        self.assertEqual(self.score(), self.baseline)

    def score_any(self):
        return max(h.score for h in self.view_a.search(CANARY))


class PermanentDeletionTests(SearchPrivacyTestBase):
    def test_hard_deleted_text_leaves_the_index_at_once(self):
        mid = self.memory()
        self.assertEqual(len(self.store.search_memories(CANARY)), 1)
        self.assertEqual(self.index_mentions(CANARY), 1)
        self.store.hard_delete_memory(OWNER, self.cmd(),
                                      plan=self.store.inspect_hard_delete(mid),
                                      reason="synthetic erasure")
        # Dropped immediately, before any further search.
        self.assertEqual(self.index_tables(), [])
        self.assertEqual(self.store.search_memories(CANARY), ())
        self.assertEqual(self.index_mentions(CANARY), 0)

    def test_erased_source_takes_its_memories_out_of_search(self):
        self.memory()
        self.assertEqual(len(self.store.search_memories(CANARY)), 1)
        self.store.erase_source(OWNER, self.cmd(),
                                plan=self.store.inspect_source_erasure(self.source),
                                reason="synthetic erasure")
        self.assertEqual(self.store.search_memories(CANARY), ())
        self.assertEqual(self.index_mentions(CANARY), 0)

    def test_index_never_reaches_the_database_files(self):
        # Index tokens only: the CJK pair below exists nowhere in canonical text.
        self.memory(text="Canary 斑马金丝雀 fact.")
        self.store.search_memories("斑马")
        self.assertEqual(self.store._conn.execute("PRAGMA temp_store").fetchone()[0], 2)
        pair = "马金 金丝".encode("utf-8")
        for suffix in ("", "-wal"):
            path = self.fx.db_path + suffix
            if os.path.exists(path):
                with open(path, "rb") as handle:
                    self.assertNotIn(pair, handle.read())

    def test_index_never_reaches_a_backup(self):
        self.memory(text="Canary 斑马金丝雀 fact.")
        self.store.search_memories("斑马")
        info = backup_database(self.fx.db_path, os.path.join(self.fx.tmpdir.name, "bk"))
        with open(info.path, "rb") as handle:
            self.assertNotIn("马金 金丝".encode("utf-8"), handle.read())

    def test_health_check_ignores_the_index(self):
        self.memory()
        self.store.search_memories(CANARY)
        self.assertTrue(self.store.health_check())
        self.assertTrue(self.store.verify_invariants().ok)

    def test_approved_hard_delete_request_drops_the_index(self):
        mid = self.memory()
        self.store.search_memories(CANARY)
        request = self.store.request_deletion(AGENT_A, self.cmd(), memory_id=mid,
                                              action="hard_delete", reason="incorrect")
        self.store.search_memories(CANARY)   # rebuilt while the request is pending
        self.store.approve_deletion_request(
            OWNER, self.cmd(), request_id=request.id, expected_version=self.version(mid),
            reason="confirmed", plan=self.store.inspect_hard_delete(mid))
        self.assertEqual(self.index_tables(), [])

    def test_dropped_index_pages_are_zeroed(self):
        self.memory()
        self.store.search_memories(CANARY)
        self.assertEqual(
            self.store._conn.execute("PRAGMA temp.secure_delete").fetchone()[0], 1)

    def test_another_instance_drops_erased_text_on_its_next_search(self):
        # Review M2: the guarantee for a second open store is "on its next
        # search", not "at once".
        mid = self.memory()
        other = MemoryStore(self.fx.db_path, clock=self.fx.clock).open()
        self.addCleanup(other.close)
        self.assertEqual(len(other.search_memories(CANARY)), 1)
        self.store.hard_delete_memory(OWNER, self.cmd(),
                                      plan=self.store.inspect_hard_delete(mid),
                                      reason="synthetic erasure")
        self.assertEqual(other.search_memories(CANARY), ())
        tables = [row[0] for row in other._conn.execute(
            "SELECT name FROM sqlite_temp_master WHERE type = 'table' "
            "AND sql LIKE 'CREATE VIRTUAL TABLE%'")]
        for table in tables:
            self.assertEqual(other._conn.execute(
                f"SELECT count(*) FROM temp.{table} WHERE tokens LIKE ?",
                (f"%{CANARY}%",)).fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
