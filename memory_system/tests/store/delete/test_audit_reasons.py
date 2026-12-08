"""Reason text in the audit ledger (review finding H2).

- Agents cannot write free-text reasons: they pass None or a fixed reason code.
- Hard deletion and source erasure blank the `reason` of earlier operations
  about the deleted records (the one documented exception to append-only), so
  no reason text survives about something that was permanently deleted.
- verify_invariants reports any reason that survives such a deletion.

All data is synthetic.
Run (from the folder that contains memory_system/):
    python -m unittest discover -s memory_system/tests -t . -v
"""

import sqlite3
import unittest

from memory_system import ValidationError, schema
from memory_system.tests.testkit import AGENT_A, OWNER, MemoryV2Fixture, command_id

SECRET = "HIV-positive"  # stand-in for private text quoted inside a reason


class ReasonTestBase(unittest.TestCase):
    def setUp(self):
        self.fx = MemoryV2Fixture()
        self.addCleanup(self.fx.close)
        self.store = self.fx.store
        self._n = 0

    def cmd(self):
        self._n += 1
        return command_id(self._n)

    def memory(self, text, actor=OWNER):
        source = self.fx.make_source(self.cmd(), content=text, actor=actor)
        return self.fx.make_memory(self.cmd(), source, text=text, actor=actor)

    def version(self, memory_id):
        return self.store.get_memory(memory_id, include_hidden=True).row_version

    def all_reasons(self):
        return [o.reason for o in self.store.list_operations(limit=10_000) if o.reason]

    def supersede(self, actor, old, reason):
        source = self.fx.make_source(self.cmd(), content="Replacement.", actor=actor)
        return self.store.supersede_memory(
            actor, self.cmd(), old_memory_id=old, expected_old_version=self.version(old),
            text="Replacement.", memory_type="semantic", subject_type="user",
            subject_id="test-owner", attributed_to="user", scope_type="shared",
            content_mode="factual", epistemic_status="asserted",
            event_status="not_applicable", evidence=[(source, "primary")], reason=reason)


class AgentReasonCodeTests(ReasonTestBase):
    def test_reason_codes_are_a_fixed_vocabulary(self):
        self.assertIn("owner_request", schema.AGENT_REASON_CODES)
        self.assertTrue(all(code.isidentifier() for code in schema.AGENT_REASON_CODES))

    def test_agent_free_text_reason_rejected_everywhere(self):
        shared = self.memory("Shared synthetic fact.")
        before = len(self.store.list_operations(limit=10_000))
        with self.assertRaises(ValidationError):
            self.supersede(AGENT_A, shared, reason=f"LLM free text: owner said {SECRET}")
        with self.assertRaises(ValidationError):
            self.store.request_deletion(AGENT_A, self.cmd(), memory_id=shared,
                                        action="soft_delete", reason=f"forget {SECRET}")
        req = self.store.request_deletion(AGENT_A, self.cmd(), memory_id=shared,
                                          action="soft_delete", reason="owner_request")
        with self.assertRaises(ValidationError):
            self.store.withdraw_deletion_request(AGENT_A, self.cmd(), request_id=req.id,
                                                 reason=f"never mind {SECRET}")
        self.assertNotIn(SECRET, " ".join(self.all_reasons()))
        # Written: the replacement's source (created before the rejected
        # supersede) and the accepted request. Nothing from the rejected calls.
        self.assertEqual(len(self.store.list_operations(limit=10_000)), before + 2)

    def test_agent_reason_codes_and_none_accepted(self):
        shared = self.memory("Shared synthetic fact.")
        self.supersede(AGENT_A, shared, reason="outdated")
        other = self.memory("Another synthetic fact.")
        self.supersede(AGENT_A, other, reason=None)
        req = self.store.request_deletion(AGENT_A, self.cmd(), memory_id=self.memory("x."),
                                          action="soft_delete", reason="incorrect")
        self.store.withdraw_deletion_request(AGENT_A, self.cmd(), request_id=req.id,
                                             reason="mistaken_request")

    def test_owner_keeps_free_text_reasons(self):
        mem = self.memory("Owner fact.")
        self.store.soft_delete_memory(OWNER, self.cmd(), memory_id=mem,
                                      expected_version=1, reason="owner's own words")
        self.assertIn("owner's own words", self.all_reasons())


class ReasonBlankingTests(ReasonTestBase):
    def _private_history(self, mem, other):
        """Owner edits that quote the private text in their reasons."""
        self.store.correct_memory_text(OWNER, self.cmd(), memory_id=mem,
                                       new_text="Owner is HIV positive.",
                                       expected_version=self.version(mem),
                                       reason=f"fix typo in 'owner is {SECRET}'")
        link = self.store.create_memory_link(
            OWNER, self.cmd(), from_memory_id=other, to_memory_id=mem,
            link_type="supports").outcome_ids("memory_link")[0]
        self.store.remove_memory_link(OWNER, self.cmd(), link_id=link,
                                      reason=f"unlink the {SECRET} note")
        self.store.soft_delete_memory(OWNER, self.cmd(), memory_id=mem,
                                      expected_version=self.version(mem),
                                      reason=f"hide {SECRET} for now")
        self.store.restore_memory(OWNER, self.cmd(), memory_id=mem,
                                  expected_version=self.version(mem))

    def test_hard_delete_blanks_earlier_reasons_but_keeps_tombstone(self):
        mem = self.memory("Owner is HIV postive.")
        other = self.memory("Unrelated synthetic fact.")
        self.store.archive_memory(OWNER, self.cmd(), memory_id=other,
                                  expected_version=self.version(other),
                                  reason="unrelated reason stays")
        self._private_history(mem, other)
        self.assertIn(SECRET, " ".join(self.all_reasons()))  # positive control

        self.store.hard_delete_memory(OWNER, self.cmd(),
                                      plan=self.store.inspect_hard_delete(mem),
                                      reason="owner erase")
        reasons = self.all_reasons()
        self.assertNotIn(SECRET, " ".join(reasons))
        self.assertIn("owner erase", reasons)             # the tombstone's own reason
        self.assertIn("unrelated reason stays", reasons)  # other records untouched
        report = self.store.verify_invariants()
        self.assertTrue(report.ok, report.problems)

    def test_source_erasure_blanks_earlier_reasons(self):
        source = self.fx.make_source(self.cmd(), content="Erasable synthetic source.")
        mem = self.fx.make_memory(self.cmd(), source, text="Erasable synthetic fact.")
        self.store.soft_delete_memory(OWNER, self.cmd(), memory_id=mem,
                                      expected_version=1, reason=f"about {SECRET}")
        self.store.erase_source(OWNER, self.cmd(),
                                plan=self.store.inspect_source_erasure(source),
                                reason="privacy erasure")
        self.assertNotIn(SECRET, " ".join(self.all_reasons()))
        self.assertTrue(self.store.verify_invariants().ok)

    def test_approved_hard_delete_request_blanks_earlier_reasons(self):
        mem = self.memory("Synthetic fact to erase.")
        self.store.archive_memory(OWNER, self.cmd(), memory_id=mem, expected_version=1,
                                  reason=f"archived because {SECRET}")
        self.store.unarchive_memory(OWNER, self.cmd(), memory_id=mem,
                                    expected_version=self.version(mem))
        req = self.store.request_deletion(AGENT_A, self.cmd(), memory_id=mem,
                                          action="hard_delete", reason="owner_request")
        self.store.approve_deletion_request(
            OWNER, self.cmd(), request_id=req.id, expected_version=self.version(mem),
            reason="approved erase", plan=self.store.inspect_hard_delete(mem))
        reasons = self.all_reasons()
        self.assertNotIn(SECRET, " ".join(reasons))
        self.assertIn("approved erase", reasons)
        self.assertTrue(self.store.verify_invariants().ok)


class ReasonInvariantTests(ReasonTestBase):
    def test_health_check_reports_reason_surviving_a_deletion(self):
        mem = self.memory("Synthetic fact.")
        self.store.hard_delete_memory(OWNER, self.cmd(),
                                      plan=self.store.inspect_hard_delete(mem),
                                      reason="owner erase")
        conn = sqlite3.connect(self.fx.db_path)
        try:  # simulate a ledger that kept an old reason (behind the store's back)
            conn.execute("UPDATE operations SET reason = 'leaked text' "
                         "WHERE target_id = ? AND action_type = 'create'", (mem,))
            conn.commit()
        finally:
            conn.close()
        report = self.store.verify_invariants()
        self.assertFalse(report.ok)
        self.assertIn("reason text survives", " | ".join(report.problems))


if __name__ == "__main__":
    unittest.main()
