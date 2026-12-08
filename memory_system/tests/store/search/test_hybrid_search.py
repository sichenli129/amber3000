"""Merged search through the store: results, failing soft, and privacy.

Uses the deterministic fake embedder (with a few synonyms) on synthetic
data. The privacy tests repeat the vector-search canaries on the merged
path: a hidden, better-matching memory must never appear, take a place, or
change a visible result, also when the embedder is down.

Run (from the folder that contains memory_system/):
    python -m unittest discover -s memory_system/tests -t . -v
"""

import unittest

from memory_system import EmbedderError, MergedSearch, ValidationError
from memory_system.tests.store.search.test_vector_search import VectorSearchTestBase
from memory_system.tests.testkit import AGENT_A, AGENT_B, OWNER


class HybridTestBase(VectorSearchTestBase):
    def ids(self, result):
        return [hit.memory.record.id for hit in result.hits]


class ResultTests(HybridTestBase):
    def test_finds_by_meaning_and_by_words_in_one_call(self):
        coffee = self.memory("Test-Owner orders a latte every morning.")
        code = self.memory("Error E1042 means the keys do not match.")
        self.memory("Test-Owner's bicycle is red.")
        self.store.sync_embeddings()
        result = self.store.hybrid_search_memories("咖啡", min_score=0.3)
        self.assertIsInstance(result, MergedSearch)
        self.assertEqual(self.ids(result), [coffee])        # no shared word
        self.assertEqual(result.methods, ("fulltext", "vector"))
        self.assertIsNone(result.degraded)
        hit = self.store.hybrid_search_memories("E1042", min_score=0.3).hits[0]
        self.assertEqual(hit.memory.record.id, code)
        self.assertTrue(hit.exact)
        self.assertEqual(hit.lexical, 1.0)

    def test_nothing_close_returns_nothing(self):
        self.memory("Test-Owner orders a latte every morning.")
        self.store.sync_embeddings()
        self.assertEqual(
            self.store.hybrid_search_memories("volcano eruption", min_score=0.3).hits, ())

    def test_an_exact_word_match_survives_a_low_similarity(self):
        # Not embedded yet: meaning search cannot see it, the words can.
        self.memory("Test-Owner orders a latte every morning.")
        self.store.sync_embeddings()
        late = self.memory("The lab server is called tembusu.")
        result = self.store.hybrid_search_memories("tembusu", min_score=0.9)
        self.assertEqual(self.ids(result), [late])
        self.assertIsNone(result.hits[0].cosine)

    def test_words_break_a_tie_in_meaning(self):
        self.memory("Test-Owner orders a latte.")
        with_word = self.memory("Test-Owner orders an espresso.")
        self.store.sync_embeddings()
        result = self.store.hybrid_search_memories("espresso")
        self.assertEqual(self.ids(result)[0], with_word)
        self.assertGreater(result.hits[0].score, result.hits[1].score)
        self.assertAlmostEqual(result.hits[0].cosine, result.hits[1].cosine, places=5)

    def test_filters_history_and_limit_apply(self):
        old = self.memory("Test-Owner drinks a latte at home.")
        source = self.fx.make_source(self.cmd(), content="changed")
        new = self.store.supersede_memory(
            OWNER, self.cmd(), old_memory_id=old, expected_old_version=1,
            text="Test-Owner drinks an espresso at home.", memory_type="semantic",
            subject_type="user", subject_id="test-owner", attributed_to="user",
            scope_type="shared", content_mode="factual", epistemic_status="asserted",
            event_status="not_applicable", evidence=[(source, "primary")],
        ).outcome_ids("memory")[0]
        self.store.sync_embeddings()
        self.assertEqual(self.ids(self.store.hybrid_search_memories("咖啡")), [new])
        both = self.store.hybrid_search_memories("咖啡", include_history=True)
        self.assertEqual({h.memory.record.id: h.memory.is_current for h in both.hits},
                         {old: False, new: True})
        self.assertEqual(len(self.store.hybrid_search_memories(
            "咖啡", include_history=True, limit=1).hits), 1)
        self.assertEqual(self.store.hybrid_search_memories(
            "咖啡", memory_type="episodic").hits, ())

    def test_invalid_arguments(self):
        for bad in ({"query": ""}, {"query": "tea", "limit": 0},
                    {"query": "tea", "min_score": 2}, {"query": "tea", "floor": "x"},
                    {"query": "tea", "colour": "red"}):
            with self.assertRaises(ValidationError):
                self.store.hybrid_search_memories(**bad)

    def test_a_query_without_words_still_searches_by_meaning(self):
        self.memory("Test-Owner orders a latte every morning.")
        self.store.sync_embeddings()
        result = self.store.hybrid_search_memories("😀")
        self.assertEqual(result.methods, ("vector",))


class FailSoftTests(HybridTestBase):
    def setUp(self):
        super().setUp()
        self.latte = self.memory("Test-Owner orders a latte every morning.")
        self.bike = self.memory("Test-Owner's bicycle is red.")
        self.store.sync_embeddings()

    def test_embedder_failure_falls_back_to_full_text(self):
        self.embedder.fail_with = RuntimeError("network down")
        result = self.store.hybrid_search_memories("latte", min_score=0.3)
        self.assertEqual(self.ids(result), [self.latte])
        self.assertEqual(result.methods, ("fulltext",))
        self.assertEqual(result.degraded, "embedder_failed")
        self.assertIsNone(result.hits[0].cosine)
        # Meaning-only matches are simply missed, never guessed.
        self.assertEqual(self.store.hybrid_search_memories("咖啡").hits, ())
        with self.assertRaises(EmbedderError):       # the plain meaning search still raises
            self.store.vector_search_memories("latte")

    def test_a_store_without_an_embedder_searches_by_words(self):
        self.store.close()
        self.store = self.open_store(None)
        result = self.store.hybrid_search_memories("bicycle latte")
        self.assertEqual(set(self.ids(result)), {self.latte, self.bike})
        self.assertEqual(result.degraded, "no_embedder")

    def test_full_text_only_puts_all_word_matches_first(self):
        both = self.memory("A red latte bicycle.")
        self.embedder.fail_with = RuntimeError("network down")
        self.assertEqual(self.ids(self.store.hybrid_search_memories("latte bicycle"))[0],
                         both)

    def test_nothing_can_run(self):
        self.embedder.fail_with = RuntimeError("network down")
        result = self.store.hybrid_search_memories("😀")
        self.assertEqual((result.hits, result.methods, result.degraded),
                         ((), (), "embedder_failed"))
        self.store.close()
        self.store = self.open_store(None)
        with self.assertRaises(ValidationError):
            self.store.hybrid_search_memories("😀")


VISIBLE = "Test-Owner sometimes drinks coffee."
BETTER_MATCH = "Test-Owner drinks a latte, an espresso and 咖啡 daily."
QUERY = "latte espresso 咖啡"


class PrivacyTests(HybridTestBase):
    def setUp(self):
        super().setUp()
        self.shared = self.memory(VISIBLE)
        source = self.fx.make_source(self.cmd(), actor=AGENT_B, agent_id="agent-b",
                                     content="private")
        self.private_b = self.fx.make_memory(
            self.cmd(), source, text=BETTER_MATCH, actor=AGENT_B,
            scope_type="agent_private", agent_id="agent-b")
        self.store.sync_embeddings()
        self.view_a = self.store.agent_view(AGENT_A)

    def snapshot(self, **kwargs):
        result = self.view_a.hybrid_search(QUERY, limit=50, **kwargs)
        return [(h.memory.record.id, h.score, h.cosine, h.lexical, h.exact)
                for h in result.hits]

    def test_another_agents_private_memory_is_never_returned(self):
        self.assertEqual([row[0] for row in self.snapshot()], [self.shared])
        self.assertEqual(self.ids(self.store.agent_view(AGENT_B).hybrid_search(QUERY))[0],
                         self.private_b)
        self.assertEqual(set(self.ids(self.store.hybrid_search_memories(QUERY))),
                         {self.shared, self.private_b})

    def test_hidden_memories_never_change_a_visible_result(self):
        before = self.snapshot()
        for _ in range(3):   # more of another agent's better matches
            source = self.fx.make_source(self.cmd(), actor=AGENT_B, agent_id="agent-b",
                                         content="private")
            self.fx.make_memory(self.cmd(), source, text=BETTER_MATCH, actor=AGENT_B,
                                scope_type="agent_private", agent_id="agent-b")
        deleted = self.memory(BETTER_MATCH)
        self.store.sync_embeddings()
        self.store.soft_delete_memory(OWNER, self.cmd(), memory_id=deleted,
                                      expected_version=1, reason="synthetic cleanup")
        self.assertEqual(self.snapshot(), before)

    def test_a_hidden_exact_match_does_not_open_the_gate(self):
        # Every query word is in agent B's private memory only. For agent A
        # nothing is close enough, so nothing comes back.
        self.assertEqual(self.snapshot(min_score=0.95), [])
        self.assertEqual(self.ids(self.store.agent_view(AGENT_B).hybrid_search(
            QUERY, min_score=0.95)), [self.private_b])

    def test_failing_soft_stays_inside_the_agents_scope(self):
        self.embedder.fail_with = RuntimeError("network down")
        result = self.view_a.hybrid_search("coffee latte espresso", limit=50)
        self.assertEqual(self.ids(result), [self.shared])
        self.assertEqual(result.degraded, "embedder_failed")

    def test_the_view_passes_filters_and_history(self):
        self.assertEqual(self.view_a.hybrid_search(QUERY, scope_type="agent_private").hits,
                         ())
        self.assertEqual(self.ids(self.view_a.hybrid_search(QUERY, include_history=True)),
                         [self.shared])


if __name__ == "__main__":
    unittest.main()
