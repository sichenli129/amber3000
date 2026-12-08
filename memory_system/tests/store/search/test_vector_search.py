"""Meaning (vector) search: results, ranking, filters, thresholds, errors.

Uses the deterministic fake embedder with a few synonyms, so a query can
find a memory that shares no word with it (as a real model would). The
privacy canaries live in test_vector_search_privacy.py.

Run (from the folder that contains memory_system/):
    python -m unittest discover -s memory_system/tests -t . -v
"""

import unittest

from memory_system import EmbedderError, MemoryStore, ValidationError
from memory_system.tests.fake_embedder import HashingEmbedder
from memory_system.tests.store.search.test_embeddings import EmbeddingTestBase
from memory_system.tests.testkit import AGENT_A, OWNER

SYNONYMS = {"latte": "coffee", "espresso": "coffee", "咖啡": "coffee",
            "新加坡": "singapore", "狮城": "singapore"}


class VectorSearchTestBase(EmbeddingTestBase):
    def setUp(self):
        super().setUp()
        self.store.close()
        self.embedder = HashingEmbedder(synonyms=SYNONYMS)
        self.store = self.open_store(self.embedder)

    def ids(self, hits):
        return [h.memory.record.id for h in hits]


class ResultTests(VectorSearchTestBase):
    def test_finds_meaning_without_a_shared_word(self):
        coffee = self.memory("Test-Owner orders a latte every morning.")
        self.memory("Test-Owner's bicycle is red.")
        self.store.sync_embeddings()
        # Full-text search cannot find it: no shared word.
        self.assertEqual(self.store.search_memories("咖啡"), ())
        hits = self.store.vector_search_memories("咖啡", limit=1)
        self.assertEqual(self.ids(hits), [coffee])
        self.assertTrue(hits[0].memory.is_current)
        self.assertGreater(hits[0].score, 0.3)
        self.assertLessEqual(hits[0].score, 1.0 + 1e-6)

    def test_results_are_best_first_and_ties_newer_first(self):
        older = self.memory("Test-Owner lives in Singapore.")
        self.fx.clock.tick()
        newer = self.memory("Test-Owner lives in 狮城.")  # same meaning, same vector
        unrelated = self.memory("The bicycle is red.")
        self.store.sync_embeddings()
        hits = self.store.vector_search_memories("新加坡")
        self.assertEqual(self.ids(hits)[:2], [newer, older])
        self.assertAlmostEqual(hits[0].score, hits[1].score, places=5)
        self.assertEqual(self.ids(hits)[-1], unrelated)
        self.assertEqual([h.score for h in hits], sorted((h.score for h in hits),
                                                         reverse=True))

    def test_min_score_returns_nothing_when_nothing_is_close(self):
        self.memory("Test-Owner orders a latte every morning.")
        self.store.sync_embeddings()
        self.assertEqual(self.store.vector_search_memories(
            "quantum chromodynamics lecture", min_score=0.3), ())
        self.assertTrue(self.store.vector_search_memories("espresso", min_score=0.3))

    def test_a_memory_without_a_fresh_vector_is_missed_not_guessed(self):
        mem = self.memory("Test-Owner orders a latte every morning.")
        self.assertEqual(self.store.vector_search_memories("coffee"), ())
        self.store.sync_embeddings()
        self.assertEqual(self.ids(self.store.vector_search_memories("coffee")), [mem])
        self.store.correct_memory_text(OWNER, self.cmd(), memory_id=mem,
                                       new_text="Test-Owner orders tea every morning.",
                                       expected_version=1, reason="fix")
        self.assertEqual(self.store.vector_search_memories("coffee"), ())

    def test_only_this_embedders_vectors_count(self):
        mem = self.memory("Test-Owner orders a latte every morning.")
        other = self.open_store(HashingEmbedder(key="other-model:64",
                                                synonyms=SYNONYMS))
        other.sync_embeddings()
        self.assertEqual(self.store.vector_search_memories("coffee"), ())
        self.assertEqual(self.ids(other.vector_search_memories("coffee")), [mem])


class FilterTests(VectorSearchTestBase):
    def test_history_shows_superseded_versions_only_when_asked(self):
        source = self.fx.make_source(self.cmd())
        old = self.fx.make_memory(self.cmd(), source, text="Test-Owner lives in Singapore.")
        new = self.store.supersede_memory(
            OWNER, self.cmd(), old_memory_id=old, expected_old_version=1,
            text="Test-Owner lives in 狮城 near the river.", memory_type="semantic",
            subject_type="user", subject_id="test-owner", attributed_to="user",
            scope_type="shared", content_mode="factual", epistemic_status="asserted",
            event_status="not_applicable", evidence=[(source, "primary")],
        ).outcome_ids("memory")[0]
        self.store.sync_embeddings()
        self.assertEqual(self.ids(self.store.vector_search_memories("新加坡")), [new])
        hits = self.store.vector_search_memories("新加坡", include_history=True)
        self.assertEqual(set(self.ids(hits)), {old, new})
        current = {h.memory.record.id: h.memory.is_current for h in hits}
        self.assertEqual(current, {old: False, new: True})

    def test_field_filters_apply_and_unknown_ones_raise(self):
        fact = self.memory("Test-Owner orders a latte every morning.")
        procedure = self.memory("Always order an espresso for Test-Owner.",
                                memory_type="procedural")
        self.store.approve_procedure(OWNER, self.cmd(), memory_id=procedure,
                                     expected_version=1)
        self.store.sync_embeddings()
        self.assertEqual(self.ids(self.store.vector_search_memories(
            "coffee", memory_type="procedural")), [procedure])
        self.assertEqual(self.ids(self.store.vector_search_memories(
            "coffee", memory_type="semantic")), [fact])
        with self.assertRaises(ValidationError):
            self.store.vector_search_memories("coffee", colour="red")


class InputAndFailureTests(VectorSearchTestBase):
    def test_bad_inputs_are_validation_errors_and_send_nothing(self):
        self.memory("Fact.")
        self.store.sync_embeddings()
        for bad in ("", "   ", None, 5, "x" * 2001):
            with self.assertRaises(ValidationError):
                self.store.vector_search_memories(bad)
        for bad in (1.5, -2, True, "0.5"):
            with self.assertRaises(ValidationError):
                self.store.vector_search_memories("fact", min_score=bad)
        with self.assertRaises(ValidationError):
            self.store.vector_search_memories("fact", limit=0)
        self.assertEqual(self.embedder.queries_seen, [])

    def test_embedder_failure_is_an_embedder_error(self):
        self.memory("Fact.")
        self.store.sync_embeddings()
        self.embedder.fail_with = TimeoutError("api timeout")
        with self.assertRaises(EmbedderError):
            self.store.vector_search_memories("fact")
        with self.assertRaises(EmbedderError):
            self.store.agent_view(AGENT_A).vector_search("fact")
        # The store still works afterwards (no transaction left open).
        self.embedder.fail_with = None
        self.assertTrue(self.store.vector_search_memories("fact"))

    def test_a_store_without_embedder_cannot_search_by_meaning(self):
        plain = MemoryStore(self.fx.db_path).open()
        self.addCleanup(plain.close)
        with self.assertRaises(ValidationError):
            plain.vector_search_memories("fact")


if __name__ == "__main__":
    unittest.main()
