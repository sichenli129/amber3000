"""Hard deletion must not resurrect an older version (review finding M2).

Stage 0 contract: "deleting a new fact never silently makes an old superseded
fact current again." When B supersedes A and B is hard-deleted (directly, via
source erasure, or via an approved request), A is archived in the same
transaction, and the preview plan lists it.

All data is synthetic.
Run (from the folder that contains memory_system/):
    python -m unittest discover -s memory_system/tests -t . -v
"""

import unittest

from memory_system.tests.testkit import OWNER, MemoryV2Fixture, command_id


class HistoryTestBase(unittest.TestCase):
    def setUp(self):
        self.fx = MemoryV2Fixture()
        self.addCleanup(self.fx.close)
        self.store = self.fx.store
        self._n = 0

    def cmd(self):
        self._n += 1
        return command_id(self._n)

    def memory(self, text):
        source = self.fx.make_source(self.cmd(), content=text)
        return self.fx.make_memory(self.cmd(), source, text=text)

    def supersede(self, old, text):
        source = self.fx.make_source(self.cmd(), content=text)
        receipt = self.store.supersede_memory(
            OWNER, self.cmd(), old_memory_id=old,
            expected_old_version=self.store.get_memory(old, include_hidden=True).row_version,
            text=text, memory_type="semantic", subject_type="user",
            subject_id="test-owner", attributed_to="user", scope_type="shared",
            content_mode="factual", epistemic_status="asserted",
            event_status="not_applicable", evidence=[(source, "primary")])
        (new_id,) = set(receipt.outcome_ids("memory")) - {old}
        return new_id, source

    def current(self):
        return {m.id for m in self.store.list_memories()}


class OlderVersionTests(HistoryTestBase):
    def test_deleting_newer_fact_does_not_resurrect_older(self):
        old = self.memory("Owner lives in Beijing.")
        new, _ = self.supersede(old, "Owner lives in Singapore.")
        plan = self.store.inspect_hard_delete(new)
        self.assertEqual(plan.archived_older_ids, (old,))  # shown in the preview
        self.store.hard_delete_memory(OWNER, self.cmd(), plan=plan, reason="erase")
        self.assertNotIn(old, self.current())
        record = self.store.get_memory(old, include_hidden=True)
        self.assertIsNotNone(record.archived_at)
        # Archived, not deleted: the owner can bring it back on purpose.
        self.store.unarchive_memory(OWNER, self.cmd(), memory_id=old,
                                    expected_version=record.row_version)
        self.assertIn(old, self.current())
        self.assertTrue(self.store.verify_invariants().ok)

    def test_older_fact_still_superseded_elsewhere_is_left_alone(self):
        old = self.memory("Plan v1.")
        mid, _ = self.supersede(old, "Plan v2.")
        other = self.memory("Plan v2 (independent restatement).")
        self.store.create_memory_link(OWNER, self.cmd(), from_memory_id=other,
                                      to_memory_id=old, link_type="supersedes")
        plan = self.store.inspect_hard_delete(mid)
        self.assertEqual(plan.archived_older_ids, ())
        self.store.hard_delete_memory(OWNER, self.cmd(), plan=plan, reason="erase")
        self.assertIsNone(self.store.get_memory(old, include_hidden=True).archived_at)
        self.assertNotIn(old, self.current())  # still hidden by the other supersedes

    def test_source_erasure_archives_older_versions_too(self):
        old = self.memory("Owner works at Company A.")
        new, new_source = self.supersede(old, "Owner works at Company B.")
        plan = self.store.inspect_source_erasure(new_source)
        self.assertEqual(plan.archived_older_ids, (old,))
        self.store.erase_source(OWNER, self.cmd(), plan=plan, reason="privacy erasure")
        self.assertNotIn(old, self.current())
        self.assertIsNotNone(self.store.get_memory(old, include_hidden=True).archived_at)


if __name__ == "__main__":
    unittest.main()
