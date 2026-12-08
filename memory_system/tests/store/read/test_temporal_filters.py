"""Time filters on reads: current versus historical facts, validity windows,
and event ranges (design evaluation cases 1-4 and 14).

All data is synthetic.
Run (from the folder that contains memory_system/):
    python -m unittest discover -s memory_system/tests -t . -v
"""

import unittest

from memory_system import ValidationError, schema
from memory_system.tests.testkit import AGENT_A, OWNER, StoreTestBase


class TemporalTestBase(StoreTestBase):
    def setUp(self):
        super().setUp()
        self.source = self.fx.make_source(self.cmd())
        self.view = self.store.agent_view(AGENT_A)
        # Education: an undergraduate degree that ended, then a master's.
        self.undergrad = self.fx.make_memory(
            self.cmd(), self.source,
            text="Test-Owner is an undergraduate at University R.",
            valid_from="2022-09-01T00:00:00Z", valid_until="2026-06-01T00:00:00Z")
        self.masters = self.store.supersede_memory(
            OWNER, self.cmd(), old_memory_id=self.undergrad, expected_old_version=1,
            text="Test-Owner is a master's student at University N.",
            memory_type="semantic", subject_type="user", subject_id="test-owner",
            attributed_to="user", scope_type="shared", content_mode="factual",
            epistemic_status="asserted", event_status="not_applicable",
            evidence=[(self.source, "primary")],
            valid_from="2026-08-01T00:00:00Z", reason="synthetic graduation",
        ).outcome_ids("memory")[0]

    def ids(self, results):
        return {r.record.id for r in results}


class CurrentVersusHistoryTests(TemporalTestBase):
    def test_current_view_shows_only_the_current_fact(self):
        self.assertEqual(self.ids(self.view.list_memories()), {self.masters})

    def test_history_marks_the_old_fact_as_not_current(self):
        flags = {r.record.id: r.is_current
                 for r in self.view.list_memories(include_history=True)}
        self.assertEqual(flags, {self.undergrad: False, self.masters: True})

    def test_what_was_true_at_a_past_moment(self):
        past = self.view.list_memories(include_history=True,
                                       valid_at="2025-01-01T00:00:00Z")
        self.assertEqual(self.ids(past), {self.undergrad})

    def test_what_is_true_at_a_later_moment(self):
        later = self.view.list_memories(include_history=True,
                                        valid_at="2027-01-01T00:00:00Z")
        self.assertEqual(self.ids(later), {self.masters})

    def test_gap_between_validity_windows_returns_nothing(self):
        gap = self.view.list_memories(include_history=True,
                                      valid_at="2026-07-01T00:00:00Z")
        self.assertEqual(gap, ())

    def test_valid_until_is_exclusive(self):
        edge = self.view.list_memories(include_history=True,
                                       valid_at="2026-06-01T00:00:00Z")
        self.assertEqual(edge, ())

    def test_open_ended_validity_counts_as_unbounded(self):
        open_fact = self.fx.make_memory(self.cmd(), self.source,
                                        text="Test-Owner likes tea.")
        moment = self.view.list_memories(valid_at="1999-01-01T00:00:00Z")
        self.assertIn(open_fact, self.ids(moment))

    def test_owner_listing_supports_the_same_filter(self):
        rows = self.store.list_memories(include_superseded=True,
                                        valid_at="2025-01-01T00:00:00Z")
        self.assertEqual({m.id for m in rows}, {self.undergrad})


class EventRangeTests(TemporalTestBase):
    def _episode(self, text, event_at):
        return self.fx.make_memory(self.cmd(), self.source, text=text,
                                   memory_type="episodic", event_status="completed",
                                   event_at=event_at, event_time_precision="day")

    def test_event_range_selects_episodes_in_the_window(self):
        trip = self._episode("Test-Owner visited City B.", "2026-03-10T00:00:00Z")
        self._episode("Test-Owner visited City C.", "2026-05-20T00:00:00Z")
        hits = self.view.list_memories(event_after="2026-03-01T00:00:00Z",
                                       event_before="2026-03-31T00:00:00Z")
        self.assertEqual(self.ids(hits), {trip})

    def test_memories_without_an_event_time_are_left_out(self):
        self._episode("Test-Owner visited City B.", "2026-03-10T00:00:00Z")
        hits = self.view.list_memories(event_after="2000-01-01T00:00:00Z")
        self.assertNotIn(self.masters, self.ids(hits))

    def test_bad_timestamps_are_rejected(self):
        for kwargs in ({"valid_at": "yesterday"}, {"event_after": "2026-03-10"},
                       {"event_before": 5}):
            with self.assertRaises(ValidationError):
                self.view.list_memories(**kwargs)


class OrdinarySupersessionTests(StoreTestBase):
    """Review M3: a supersession without validity fields still answers "what
    was true then", using the moment of supersession as the boundary."""

    def setUp(self):
        super().setUp()
        self.source = self.fx.make_source(self.cmd())
        self.view = self.store.agent_view(AGENT_A)
        self.before = schema.format_timestamp(self.fx.clock.current)
        self.city_a = self.fx.make_memory(self.cmd(), self.source,
                                          text="Test-Owner lives in City A.")
        self.fx.clock.tick(3600)
        self.middle = schema.format_timestamp(self.fx.clock.current)
        self.fx.clock.tick(3600)
        self.city_b = self.store.supersede_memory(
            OWNER, self.cmd(), old_memory_id=self.city_a, expected_old_version=1,
            text="Test-Owner lives in City B.", memory_type="semantic",
            subject_type="user", subject_id="test-owner", attributed_to="user",
            scope_type="shared", content_mode="factual", epistemic_status="asserted",
            event_status="not_applicable", evidence=[(self.source, "primary")],
        ).outcome_ids("memory")[0]
        self.fx.clock.tick(3600)
        self.after = schema.format_timestamp(self.fx.clock.current)

    def at(self, moment):
        return {r.record.id for r in self.view.list_memories(include_history=True,
                                                             valid_at=moment)}

    def test_before_the_change_only_the_old_fact_held(self):
        self.assertEqual(self.at(self.middle), {self.city_a})
        self.assertEqual(self.at(self.before), {self.city_a})

    def test_after_the_change_only_the_new_fact_holds(self):
        self.assertEqual(self.at(self.after), {self.city_b})

    def test_search_uses_the_same_boundary(self):
        hits = self.view.search("lives", include_history=True, valid_at=self.middle)
        self.assertEqual([h.memory.record.id for h in hits], [self.city_a])

    def test_owner_listing_uses_the_same_boundary(self):
        rows = self.store.list_memories(include_superseded=True, valid_at=self.after)
        self.assertEqual({m.id for m in rows}, {self.city_b})

    def test_a_withdrawn_replacement_does_not_end_the_old_fact(self):
        self.store.soft_delete_memory(OWNER, self.cmd(), memory_id=self.city_b,
                                      expected_version=1, reason="wrong correction")
        self.assertEqual(self.at(self.after), {self.city_a})

    def test_explicit_validity_still_wins(self):
        explicit = self.fx.make_memory(self.cmd(), self.source,
                                       text="Test-Owner works at Lab Z.",
                                       valid_until=self.middle)
        self.assertNotIn(explicit, self.at(self.after))


if __name__ == "__main__":
    unittest.main()
