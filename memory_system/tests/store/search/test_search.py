"""Full-text search API: matching, modes, ranking, filters, and index freshness.

All data is synthetic.
Run (from the folder that contains memory_system/):
    python -m unittest discover -s memory_system/tests -t . -v
"""

import unittest
from unittest import mock

from memory_system import MemoryStore, SearchHit, StorageError, ValidationError
from memory_system.retrieval.tokenizer import index_tokens
from memory_system.tests.testkit import AGENT_A, OWNER, StoreTestBase


class SearchTestBase(StoreTestBase):
    def setUp(self):
        super().setUp()
        self.source = self.fx.make_source(self.cmd())

    def memory(self, text, **kwargs):
        return self.fx.make_memory(self.cmd(), self.source, text=text, **kwargs)

    def found(self, query, **kwargs):
        return [h.memory.record.id for h in self.store.search_memories(query, **kwargs)]


class MatchingTests(SearchTestBase):
    def test_finds_by_a_word_and_returns_search_hits(self):
        tea = self.memory("Test-Owner prefers tea over coffee.")
        self.memory("Test-Owner moved to City S.")
        hits = self.store.search_memories("tea")
        self.assertEqual([h.memory.record.id for h in hits], [tea])
        self.assertIsInstance(hits[0], SearchHit)
        self.assertTrue(hits[0].memory.is_current)
        self.assertGreater(hits[0].score, 0)

    def test_all_mode_needs_every_term_any_mode_needs_one(self):
        both = self.memory("Agent-A said the cheesecake was too sweet.")
        one = self.memory("Test-Owner baked a cheesecake.")
        self.assertEqual(self.found("sweet cheesecake"), [both])
        self.assertEqual(set(self.found("sweet cheesecake", mode="any")), {both, one})

    def test_any_mode_ranks_more_overlap_first(self):
        both = self.memory("Agent-A said the cheesecake was too sweet.")
        self.memory("Test-Owner baked a cheesecake.")
        self.assertEqual(self.found("sweet cheesecake", mode="any")[0], both)
        first, second = self.store.search_memories("sweet cheesecake", mode="any")
        self.assertGreater(first.score, second.score)   # scores, not just order

    def test_no_match_returns_nothing(self):
        self.memory("Test-Owner prefers tea over coffee.")
        self.assertEqual(self.store.search_memories("volcano"), ())

    def test_empty_database(self):
        self.assertEqual(self.store.search_memories("tea"), ())

    def test_ties_prefer_newer_memories(self):
        old = self.memory("Note about tea.")
        self.fx.clock.tick()
        new = self.memory("Note about tea.")
        self.assertEqual(self.found("tea"), [new, old])

    def test_limit(self):
        for i in range(5):
            self.memory(f"Tea note {i}.")
        self.assertEqual(len(self.found("tea", limit=3)), 3)

    def test_invalid_queries_and_arguments(self):
        for bad in ({"query": ""}, {"query": "?!"}, {"query": "tea", "mode": "x"},
                    {"query": "tea", "limit": 0}, {"query": "tea", "valid_at": "now"},
                    {"query": "tea", "colour": "red"}):
            with self.assertRaises(ValidationError):
                self.store.search_memories(**bad)


class TempStoreTests(SearchTestBase):
    def test_search_refuses_builds_that_keep_temp_tables_in_files(self):
        # Review L2: a TEMP_STORE=0 build ignores temp_store = MEMORY.
        self.memory("Test-Owner likes tea.")
        with mock.patch("memory_system.store.search.fulltext._temp_tables_can_live_in_ram",
                        return_value=False):
            with self.assertRaises(StorageError):
                self.store.search_memories("tea")


class FilterTests(SearchTestBase):
    def test_field_filters_apply(self):
        fact = self.memory("Test-Owner likes tea.")
        self.memory("Test-Owner drank tea at the station.", memory_type="episodic",
                    event_status="completed", event_at="2026-03-01T00:00:00Z",
                    event_time_precision="day")
        self.assertEqual(self.found("tea", memory_type="semantic"), [fact])

    def test_time_filters_apply(self):
        self.memory("Test-Owner likes tea.")
        trip = self.memory("Test-Owner drank tea at the station.", memory_type="episodic",
                           event_status="completed", event_at="2026-03-01T00:00:00Z",
                           event_time_precision="day")
        self.assertEqual(self.found("tea", event_after="2026-01-01T00:00:00Z"), [trip])

    def test_superseded_versions_only_with_history(self):
        old = self.memory("Test-Owner plans to keep the dog in City B.")
        new = self.store.supersede_memory(
            OWNER, self.cmd(), old_memory_id=old, expected_old_version=1,
            text="Test-Owner plans to leave the dog at the farm.",
            memory_type="semantic", subject_type="user", subject_id="test-owner",
            attributed_to="user", scope_type="shared", content_mode="factual",
            epistemic_status="asserted", event_status="not_applicable",
            evidence=[(self.source, "primary")], reason="synthetic change of plan",
        ).outcome_ids("memory")[0]
        self.assertEqual(self.found("dog"), [new])
        hits = self.store.search_memories("dog", include_history=True)
        self.assertEqual({h.memory.record.id: h.memory.is_current for h in hits},
                         {old: False, new: True})


class FreshnessTests(SearchTestBase):
    def test_new_memory_is_found_right_after_it_is_written(self):
        self.memory("Test-Owner likes tea.")
        self.assertEqual(len(self.found("tea")), 1)
        second = self.memory("Agent-A ordered tea.")
        self.assertIn(second, self.found("tea"))

    def test_corrected_text_is_searched_by_its_new_words(self):
        mid = self.memory("Test-Owner likes teaa.")
        self.assertEqual(self.found("teaa"), [mid])
        self.store.correct_memory_text(OWNER, self.cmd(), memory_id=mid,
                                       new_text="Test-Owner likes tea.",
                                       expected_version=1, reason="typo")
        self.assertEqual(self.found("teaa"), [])
        self.assertEqual(self.found("tea"), [mid])

    def test_writes_by_another_connection_are_seen(self):
        self.assertEqual(self.found("tea"), [])
        with MemoryStore(self.fx.db_path, clock=self.fx.clock) as other:
            source = other.create_source(OWNER, self.cmd(), source_type="conversation",
                                         speaker_role="user", content="tea", channel="web"
                                         ).outcome_ids("source")[0]
            other.create_memory(OWNER, self.cmd(), text="Test-Owner likes tea.",
                                memory_type="semantic", subject_type="user",
                                subject_id="test-owner", attributed_to="user",
                                scope_type="shared", content_mode="factual",
                                epistemic_status="asserted", event_status="not_applicable",
                                evidence=[(source, "primary")])
        self.assertEqual(len(self.found("tea")), 1)

    def test_a_commit_during_the_build_is_picked_up_next_time(self):
        # Review M1: another connection commits while this store builds its
        # index; the stamp must not claim that commit was indexed.
        self.memory("Test-Owner likes tea.")
        other = MemoryStore(self.fx.db_path, clock=self.fx.clock).open()
        self.addCleanup(other.close)
        fired = []

        def racing_tokens(text):
            if not fired:
                fired.append(True)
                source = other.create_source(
                    OWNER, self.cmd(), source_type="conversation", speaker_role="user",
                    content="race", channel="web").outcome_ids("source")[0]
                other.create_memory(
                    OWNER, self.cmd(), text="Racing zebrarace note.",
                    memory_type="semantic", subject_type="user", subject_id="test-owner",
                    attributed_to="user", scope_type="shared", content_mode="factual",
                    epistemic_status="asserted", event_status="not_applicable",
                    evidence=[(source, "primary")])
            return index_tokens(text)

        with mock.patch("memory_system.store.search.fulltext.index_tokens", racing_tokens):
            self.found("tea")
        self.assertTrue(fired)
        self.assertEqual(len(self.found("zebrarace")), 1)

    def test_unchanged_database_reuses_the_index(self):
        self.memory("Test-Owner likes tea.")
        self.found("tea")
        stamp = self.store._search_stamp
        self.found("tea")
        self.assertEqual(self.store._search_stamp, stamp)

    def test_reopened_store_rebuilds(self):
        mid = self.memory("Test-Owner likes tea.")
        self.found("tea")
        self.store.close()
        self.store.open()
        self.assertEqual(self.found("tea"), [mid])

    def test_agent_view_search_uses_the_same_index(self):
        mid = self.memory("Test-Owner likes tea.")
        hits = self.store.agent_view(AGENT_A).search("tea")
        self.assertEqual([h.memory.record.id for h in hits], [mid])


if __name__ == "__main__":
    unittest.main()
