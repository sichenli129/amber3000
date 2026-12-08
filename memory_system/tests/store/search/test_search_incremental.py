"""The long-lived search index must always answer like a freshly built one.

A store that keeps its in-memory indexes across many changes (patching them)
is compared, after every change, with a second store that has just opened
the same database and built its indexes from nothing. For every reader
(the owner and two agents, with and without history) the two must return
the same memories, in the same order, with the same scores.

The changes are random but seeded (reproducible) and cover everything that
moves a memory in or out of a reader's sight: new memories, new versions,
soft deletion and restore, archive, expiry, deletion requests and their
outcomes, procedure approval, text correction, permanent deletion, and
writes made through another connection.

All data is synthetic.
Run (from the folder that contains memory_system/):
    python -m unittest discover -s memory_system/tests -t . -v
"""

import random
import unittest
from unittest import mock
from datetime import timedelta

from memory_system import MemoryStore, MemorySystemError, schema
from memory_system.tests.testkit import AGENT_A, AGENT_B, OWNER, StoreTestBase

WORDS = ("tea coffee library exam piano farm 奶茶 图书馆 考试 钢琴 农场 小狗 "
         "新加坡 cheesecake 蛋糕").split()
QUERIES = (("tea", "all"), ("tea 奶茶 piano", "any"), ("图书馆", "all"),
           ("考试 farm 小狗", "any"), ("cheesecake 蛋糕", "any"))
ACTORS = (OWNER, AGENT_A, AGENT_B)
FACT = dict(memory_type="semantic", subject_type="user", subject_id="test-owner",
            attributed_to="user", scope_type="shared", content_mode="factual",
            epistemic_status="asserted", event_status="not_applicable")


def _answers(store):
    """Every reader's results for every query: ids, order, flags, and scores."""
    out = {}
    for query, mode in QUERIES:
        for history in (False, True):
            readers = {"owner": store.search_memories}
            for actor in (AGENT_A, AGENT_B):
                readers[actor.actor_id] = store.agent_view(actor).search
            for name, search in readers.items():
                hits = search(query, mode=mode, include_history=history, limit=200)
                out[(name, history, query, mode)] = [
                    (h.memory.record.id, h.memory.is_current, h.score) for h in hits]
    return out


class IncrementalIndexTestBase(StoreTestBase):
    def setUp(self):
        super().setUp()
        self.source = self.fx.make_source(self.cmd())
        self.ids = []

    def assert_same_as_fresh_build(self, note=""):
        mine = _answers(self.store)
        with MemoryStore(self.fx.db_path, clock=self.fx.clock) as fresh:
            expected = _answers(fresh)
        for key in expected:
            self.assertEqual(mine[key], expected[key], f"{key} after {note}")

    def version(self, memory_id):
        return self.store.get_memory(memory_id, include_hidden=True).row_version

    def add(self, text, store=None, **kwargs):
        fields = dict(FACT, evidence=[(self.source, "primary")])
        fields.update(kwargs)
        actor = fields.pop("actor", OWNER)
        mid = (store or self.store).create_memory(
            actor, self.cmd(), text=text, **fields).outcome_ids("memory")[0]
        self.ids.append(mid)
        return mid


class RandomChangeTests(IncrementalIndexTestBase):
    STEPS = 60

    def _text(self, rng):
        return " ".join(rng.sample(WORDS, 5)) + "."

    def _private(self, rng):
        agent = rng.choice(("agent-a", "agent-b"))
        return dict(scope_type="agent_private", agent_id=agent, subject_type="agent",
                    subject_id=agent, attributed_to="assistant")

    def _change(self, rng):
        """One random change; returns its name. Refused changes are fine."""
        store, pick = self.store, (rng.choice(self.ids) if self.ids else None)
        kind = rng.choice((
            "create", "create", "create_private", "create_expiring", "create_procedure",
            "supersede", "supersede", "soft_delete", "restore", "archive", "unarchive",
            "expire_soon", "tick", "request", "request", "resolve", "resolve",
            "procedure", "correct", "hard_delete", "other_connection"))
        if kind == "create":
            self.add(self._text(rng))
        elif kind == "create_private":
            self.add(self._text(rng), **self._private(rng))
        elif kind == "create_expiring":
            soon = self.fx.clock.current + timedelta(seconds=rng.randint(2, 30))
            self.add(self._text(rng), expires_at=schema.format_timestamp(soon))
        elif kind == "create_procedure":
            self.add(self._text(rng), memory_type="procedural",
                     actor=rng.choice(ACTORS))
        elif kind == "other_connection":
            with MemoryStore(self.fx.db_path, clock=self.fx.clock) as other:
                self.add(self._text(rng), store=other)
                if pick:
                    other.soft_delete_memory(OWNER, self.cmd(), memory_id=pick,
                                             expected_version=self.version(pick),
                                             reason="synthetic cleanup")
        elif kind == "tick":
            self.fx.clock.tick(rng.randint(1, 20))
        elif pick is None:
            return kind
        elif kind == "supersede":
            old = store.get_memory(pick, include_hidden=True)
            fields = dict(FACT, scope_type=old.scope_type, agent_id=old.agent_id,
                          evidence=[(self.source, "primary")])
            new = store.supersede_memory(
                rng.choice(ACTORS), self.cmd(), old_memory_id=pick,
                expected_old_version=old.row_version, text=self._text(rng), **fields)
            self.ids.append(new.outcome_ids("memory")[0])
        elif kind in ("soft_delete", "restore", "archive", "unarchive"):
            if kind in ("restore", "unarchive"):   # aim at one that can be undone
                column = "deleted_at" if kind == "restore" else "archived_at"
                hidden = [r[0] for r in store._conn.execute(
                    f"SELECT id FROM memories WHERE {column} IS NOT NULL ORDER BY id")]
                pick = rng.choice(hidden) if hidden else pick
            reason = {"reason": "synthetic cleanup"} if kind == "soft_delete" else {}
            getattr(store, f"{kind}_memory")(
                OWNER, self.cmd(), memory_id=pick,
                expected_version=self.version(pick), **reason)
        elif kind == "expire_soon":
            soon = self.fx.clock.current + timedelta(seconds=rng.randint(2, 30))
            store.set_expiration(OWNER, self.cmd(), memory_id=pick,
                                 expires_at=rng.choice((None, schema.format_timestamp(soon))),
                                 expected_version=self.version(pick))
        elif kind == "request":
            store.request_deletion(rng.choice(ACTORS), self.cmd(), memory_id=pick,
                                   action=rng.choice(("soft_delete", "hard_delete")),
                                   reason="outdated")
        elif kind == "resolve":
            pending = store.list_deletion_requests(status="pending")
            if pending:
                self._resolve(rng, rng.choice(pending))
        elif kind == "procedure":
            decide = rng.choice((store.approve_procedure, store.reject_procedure))
            decide(OWNER, self.cmd(), memory_id=pick,
                   expected_version=self.version(pick))
        elif kind == "correct":
            store.correct_memory_text(OWNER, self.cmd(), memory_id=pick,
                                      new_text=self._text(rng),
                                      expected_version=self.version(pick), reason="typo")
        elif kind == "hard_delete":
            store.hard_delete_memory(OWNER, self.cmd(),
                                     plan=store.inspect_hard_delete(pick),
                                     reason="synthetic erasure")
        return kind

    def _resolve(self, rng, request):
        store, target = self.store, request.target_memory_id
        how = rng.choice(("approve", "reject", "withdraw"))
        if how == "approve":
            plan = (store.inspect_hard_delete(target)
                    if request.action == "hard_delete" else None)
            store.approve_deletion_request(
                OWNER, self.cmd(), request_id=request.id,
                expected_version=self.version(target), reason="confirmed", plan=plan)
        elif how == "reject":
            store.reject_deletion_request(OWNER, self.cmd(), request_id=request.id)
        else:
            requester = next(a for a in ACTORS
                             if a.actor_id == request.requested_by_id)
            store.withdraw_deletion_request(requester, self.cmd(), request_id=request.id)

    def _run(self, seed):
        rng = random.Random(seed)
        done = set()
        for _ in range(8):
            self.add(self._text(rng))
        self.assert_same_as_fresh_build("setup")
        for step in range(self.STEPS):
            try:
                kind = self._change(rng)
                done.add(kind)
            except MemorySystemError:
                kind = "a refused change"
            self.assert_same_as_fresh_build(f"step {step}: {kind} (seed {seed})")
        return done

    def test_patched_index_always_matches_a_fresh_build(self):
        done = set()
        for seed in (11, 12, 13):
            with self.subTest(seed=seed):
                done |= self._run(seed)
        # The random walk really exercised the changes that matter.
        for kind in ("supersede", "soft_delete", "restore", "request", "resolve",
                     "tick", "correct", "hard_delete", "other_connection"):
            self.assertIn(kind, done)


class ReaderIndependenceTests(IncrementalIndexTestBase):
    def test_a_reader_that_was_not_searching_catches_up_later(self):
        # Only the owner searches while changes happen; the agents' indexes
        # (built at the start) must still be right when they search again.
        first = self.add("Test-Owner likes tea.")
        self.add("Agent note about tea.", scope_type="agent_private", agent_id="agent-a",
                 subject_type="agent", subject_id="agent-a", attributed_to="assistant")
        self.assert_same_as_fresh_build("setup")
        self.store.soft_delete_memory(OWNER, self.cmd(), memory_id=first,
                                      expected_version=1, reason="synthetic cleanup")
        self.store.search_memories("tea")
        self.add("Test-Owner drinks 奶茶 and tea.")
        self.store.search_memories("tea")
        self.store.restore_memory(OWNER, self.cmd(), memory_id=first, expected_version=2)
        self.store.search_memories("tea")
        self.assert_same_as_fresh_build("owner-only searches")

    def test_a_replacement_that_expires_brings_the_older_version_back(self):
        old = self.add("Test-Owner keeps the dog at the farm with tea.")
        soon = schema.format_timestamp(self.fx.clock.current + timedelta(seconds=5))
        self.store.supersede_memory(
            OWNER, self.cmd(), old_memory_id=old, expected_old_version=1,
            text="Test-Owner brings the dog and tea to City B.", expires_at=soon,
            **dict(FACT, evidence=[(self.source, "primary")]))
        self.assert_same_as_fresh_build("superseded")
        self.fx.clock.tick(10)
        self.assert_same_as_fresh_build("replacement expired")
        self.assertEqual([h.memory.record.id for h in self.store.search_memories("dog")],
                         [old])


class PatchOrRebuildTests(IncrementalIndexTestBase):
    """Changes of visibility patch the index; erased text rebuilds it."""

    def table(self, store=None):
        return (store or self.store)._search_indexes[("owner", False)].table

    def found(self, query="tea", store=None):
        return [h.memory.record.id for h in (store or self.store).search_memories(query)]

    def test_visibility_changes_patch_the_same_index(self):
        first = self.add("Test-Owner likes tea.")
        self.assertEqual(self.found(), [first])
        table = self.table()
        second = self.add("Agent-A ordered tea.")
        self.store.soft_delete_memory(OWNER, self.cmd(), memory_id=first,
                                      expected_version=1, reason="synthetic cleanup")
        self.assertEqual(self.found(), [second])
        self.store.restore_memory(OWNER, self.cmd(), memory_id=first, expected_version=2)
        self.assertEqual(set(self.found()), {first, second})
        self.assertEqual(self.table(), table)          # never rebuilt
        self.assertEqual(self.store._conn.execute(
            f"SELECT count(*) FROM temp.{table}").fetchone()[0], 2)

    def test_a_text_correction_rebuilds(self):
        mid = self.add("Test-Owner likes teaa.")
        self.found("teaa")
        table = self.table()
        self.store.correct_memory_text(OWNER, self.cmd(), memory_id=mid,
                                       new_text="Test-Owner likes tea.",
                                       expected_version=1, reason="typo")
        self.assertEqual(self.found(), [mid])
        self.assertNotEqual(self.table(), table)
        self.assert_same_as_fresh_build("correction")

    def test_text_erased_after_it_left_the_index_still_rebuilds(self):
        # The row was removed by a patch (its tokens stay in the table's
        # pages); when the text is later erased by another store, this
        # store must drop the table on its next search.
        mid = self.add("Test-Owner likes tea.")
        self.add("Agent-A ordered tea.")
        other = MemoryStore(self.fx.db_path, clock=self.fx.clock).open()
        self.addCleanup(other.close)
        self.assertEqual(len(self.found(store=other)), 2)
        table = self.table(other)
        self.store.soft_delete_memory(OWNER, self.cmd(), memory_id=mid,
                                      expected_version=1, reason="synthetic cleanup")
        self.assertEqual(len(self.found(store=other)), 1)
        self.assertEqual(self.table(other), table)     # patched
        self.store.hard_delete_memory(OWNER, self.cmd(),
                                      plan=self.store.inspect_hard_delete(mid),
                                      reason="synthetic erasure")
        self.assertEqual(len(self.found(store=other)), 1)
        self.assertNotEqual(self.table(other), table)  # dropped and rebuilt
        tables = [row[0] for row in other._conn.execute(
            "SELECT name FROM sqlite_temp_master WHERE type = 'table' "
            "AND sql LIKE 'CREATE VIRTUAL TABLE%'")]
        self.assertEqual(tables, [self.table(other)])

    def test_erased_text_drops_every_readers_index(self):
        mid = self.add("Test-Owner likes tea.")
        other = MemoryStore(self.fx.db_path, clock=self.fx.clock).open()
        self.addCleanup(other.close)
        other.search_memories("tea")
        other.agent_view(AGENT_A).search("tea")
        self.store.hard_delete_memory(OWNER, self.cmd(),
                                      plan=self.store.inspect_hard_delete(mid),
                                      reason="synthetic erasure")
        other.agent_view(AGENT_B).search("tea")        # a third reader searches
        self.assertEqual(list(other._search_indexes), [("agent", "agent-b", False)])

    def test_an_index_with_many_removed_rows_starts_clean(self):
        ids = [self.add(f"Tea note {i}.") for i in range(6)]
        self.found()
        table = self.table()
        with mock.patch("memory_system.store.search.fulltext._GHOST_ALLOWANCE", 0):
            for mid in ids[:5]:
                self.store.soft_delete_memory(OWNER, self.cmd(), memory_id=mid,
                                              expected_version=1,
                                              reason="synthetic cleanup")
            self.assertEqual(self.found(), [ids[5]])
        self.assertNotEqual(self.table(), table)
        self.assertEqual(len(self.store._search_indexes[("owner", False)].known), 1)

    def test_readers_do_not_refresh_each_other_needlessly(self):
        self.add("Test-Owner likes tea.")
        view = self.store.agent_view(AGENT_A)
        self.found()
        view.search("tea")
        with mock.patch.object(type(self.store), "_refresh_index",
                               side_effect=AssertionError("refreshed")):
            self.found()
            view.search("tea")
            self.found()


if __name__ == "__main__":
    unittest.main()
