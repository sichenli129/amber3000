"""Version families: every visible version of a changed fact, per reader.

All data is synthetic.
Run (from the folder that contains memory_system/):
    python -m unittest discover -s memory_system/tests -t . -v
"""

import unittest

from memory_system import ValidationError
from memory_system.tests.testkit import AGENT_A, AGENT_B, OWNER, StoreTestBase

FACT = dict(memory_type="semantic", subject_type="user", subject_id="test-owner",
            attributed_to="user", scope_type="shared", content_mode="factual",
            epistemic_status="asserted", event_status="not_applicable")
PRIVATE_B = dict(FACT, scope_type="agent_private", agent_id="agent-b")


class VersionsTestBase(StoreTestBase):
    def setUp(self):
        super().setUp()
        self.source = self.fx.make_source(self.cmd())
        self.view_a = self.store.agent_view(AGENT_A)

    def replace(self, old, text, actor=OWNER, **fields):
        self.fx.clock.tick(3600)
        fields = dict(FACT, evidence=[(self.source, "primary")]) | fields
        version = self.store.get_memory(old, include_hidden=True).row_version
        return self.store.supersede_memory(
            actor, self.cmd(), old_memory_id=old, expected_old_version=version,
            text=text, **fields).outcome_ids("memory")[0]

    def chain(self):
        v1 = self.fx.make_memory(self.cmd(), self.source, text="Lives in the dorm.")
        v2 = self.replace(v1, "Lives in a shared flat.")
        v3 = self.replace(v2, "Lives in a studio.")
        return v1, v2, v3

    def ids(self, family):
        return [m.record.id for m in family]


class FamilyTests(VersionsTestBase):
    def test_every_version_newest_first_from_any_member(self):
        v1, v2, v3 = self.chain()
        for start in (v1, v2, v3):
            (family,) = self.view_a.versions([start])
            self.assertEqual(self.ids(family), [v3, v2, v1])
            self.assertEqual([m.is_current for m in family], [True, False, False])

    def test_a_memory_that_never_changed_is_its_own_family(self):
        only = self.fx.make_memory(self.cmd(), self.source, text="Likes tea.")
        self.assertEqual(self.ids(self.view_a.versions([only])[0]), [only])

    def test_one_result_per_requested_id_in_order(self):
        v1, v2, v3 = self.chain()
        other = self.fx.make_memory(self.cmd(), self.source, text="Likes tea.")
        families = self.view_a.versions([other, v2])
        self.assertEqual([self.ids(f) for f in families], [[other], [v3, v2, v1]])
        self.assertEqual(self.view_a.versions([]), ())

    def test_valid_at_keeps_the_version_that_held_then(self):
        v1 = self.fx.make_memory(self.cmd(), self.source, text="Lives in the dorm.")
        before_change = self.fx.clock.current
        v2 = self.replace(v1, "Lives in a shared flat.")
        self.fx.clock.tick(3600)
        from memory_system import schema
        (then,) = self.view_a.versions([v2],
                                       valid_at=schema.format_timestamp(before_change))
        self.assertEqual(self.ids(then), [v1])
        (now,) = self.view_a.versions(
            [v1], valid_at=schema.format_timestamp(self.fx.clock.current))
        self.assertEqual(self.ids(now), [v2])

    def test_other_links_are_not_versions(self):
        a = self.fx.make_memory(self.cmd(), self.source, text="Fact A.")
        b = self.fx.make_memory(self.cmd(), self.source, text="Fact B.")
        self.store.create_memory_link(OWNER, self.cmd(), from_memory_id=a,
                                      to_memory_id=b, link_type="supports")
        self.assertEqual(self.ids(self.view_a.versions([a])[0]), [a])

    def test_the_owner_read_sees_every_scope(self):
        v1, v2, v3 = self.chain()
        self.assertEqual(self.ids(self.store.memory_versions([v1])[0]), [v3, v2, v1])

    def test_invalid_ids_are_rejected(self):
        with self.assertRaises(ValidationError):
            self.view_a.versions(["not-an-id"])


class PrivacyTests(VersionsTestBase):
    def test_an_unseen_or_unknown_start_gives_nothing(self):
        private = self.fx.make_memory(self.cmd(), self.source, text="B's own note.",
                                      **{k: PRIVATE_B[k] for k in ("scope_type", "agent_id")})
        unknown = "00000000-0000-4000-8000-999999999999"
        self.assertEqual(self.view_a.versions([private, unknown]), ((), ()))

    def test_hidden_versions_are_left_out(self):
        v1, v2, v3 = self.chain()
        self.store.soft_delete_memory(OWNER, self.cmd(), memory_id=v2,
                                      expected_version=self.store.get_memory(
                                          v2, include_hidden=True).row_version,
                                      reason="synthetic cleanup")
        (family,) = self.view_a.versions([v3])
        self.assertNotIn(v2, self.ids(family))

    def test_a_hidden_version_is_not_a_bridge(self):
        # shared v1 -> v2 private to agent B -> shared v3. Agent A may see v1
        # and v3, but must not reach from one to the other through B's v2.
        v1 = self.fx.make_memory(self.cmd(), self.source, text="Shared plan.")
        v2 = self.replace(v1, "B's private revision.", scope_type="agent_private",
                          agent_id="agent-b")
        v3 = self.replace(v2, "Shared again.")
        families = self.view_a.versions([v1, v3])
        self.assertEqual([self.ids(f) for f in families], [[v1], [v3]])
        (seen_by_b,) = self.store.agent_view(AGENT_B).versions([v1])
        self.assertEqual(self.ids(seen_by_b), [v3, v2, v1])
        self.assertEqual(self.ids(self.store.memory_versions([v1])[0]), [v3, v2, v1])

    def test_a_deleted_middle_version_does_not_join_its_neighbours(self):
        v1, v2, v3 = self.chain()
        self.store.hard_delete_memory(OWNER, self.cmd(),
                                      plan=self.store.inspect_hard_delete(v2),
                                      reason="synthetic erasure")
        families = self.view_a.versions([v1, v3])
        self.assertNotIn(v3, self.ids(families[0]))
        self.assertNotIn(v1, self.ids(families[1]))


if __name__ == "__main__":
    unittest.main()
