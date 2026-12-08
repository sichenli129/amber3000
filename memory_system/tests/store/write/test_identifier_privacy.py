"""Identifier fields must not carry private free text (review round 2, R1).

subject_id and conversation_id are short slugs ([A-Za-z0-9_.-], alphanumeric
first, at most 64 characters); source_reference is at most 200 characters and
never copied into audit snapshots. Hard deletion and source erasure redact
subject_id, conversation_id and source_reference from earlier snapshots of the
deleted records, and verify_invariants flags any that survive.

A read-only check (find_identifier_rule_violations) reports existing rows that
break these rules, so an owner can check a database before upgrading.

All data is synthetic.
Run (from the folder that contains memory_system/):
    python -m unittest discover -s memory_system/tests -t . -v
"""

import sqlite3
import unittest

from memory_system import ValidationError, schema
from memory_system.tests.testkit import AGENT_A, OWNER, StoreTestBase


class IdentifierRuleCheckTests(StoreTestBase):
    """The read-only pre-upgrade check (built before tightening validation)."""

    def raw(self, sql, params=()):
        conn = sqlite3.connect(self.fx.db_path)
        try:
            conn.execute(sql, params)
            conn.commit()
        finally:
            conn.close()

    def test_rules_are_published_in_the_schema(self):
        for good in ("owner", "Ivy", "agent-a", "owner_main", "thread.2"):
            self.assertTrue(schema.is_slug_identifier(good), good)
        for bad in ("owner HIV positive", "-x", "", "x" * 65, "微信", "a/b"):
            self.assertFalse(schema.is_slug_identifier(bad), repr(bad))
        self.assertEqual(schema.MAX_SOURCE_REFERENCE_LENGTH, 200)

    def test_clean_database_reports_nothing(self):
        source = self.fx.make_source(self.cmd(), conversation_id="owner_main")
        self.fx.make_memory(self.cmd(), source)
        self.assertEqual(self.store.find_identifier_rule_violations(), ())

    def test_violating_rows_are_reported_without_their_text(self):
        source = self.fx.make_source(self.cmd())
        mem = self.fx.make_memory(self.cmd(), source)
        self.raw("UPDATE sources SET conversation_id = ?, source_reference = ? "
                 "WHERE id = ?", ("chat about owner HIV result", "r" * 201, source))
        self.raw("UPDATE memories SET subject_id = ? WHERE id = ?",
                 ("owner HIV positive", mem))
        found = self.store.find_identifier_rule_violations()
        self.assertEqual(sorted(found), sorted([
            ("sources", source, "conversation_id"),
            ("sources", source, "source_reference"),
            ("memories", mem, "subject_id"),
        ]))
        self.assertNotIn("HIV", repr(found))

    def test_check_is_read_only(self):
        before = len(self.store.list_operations(limit=10_000))
        self.store.find_identifier_rule_violations()
        self.assertEqual(len(self.store.list_operations(limit=10_000)), before)


class IdentifierEnforcementTests(StoreTestBase):
    """The reviewer's probe, rebuilt: agent free text in identifier fields."""

    def ops_text(self):
        return " ".join(f"{o.before_json} {o.after_json}"
                        for o in self.store.list_operations(limit=10_000))

    def test_sentences_rejected_in_identifier_fields(self):
        with self.assertRaises(ValidationError):
            self.fx.make_source(self.cmd(), actor=AGENT_A,
                                conversation_id="chat about owner HIV result")
        with self.assertRaises(ValidationError):
            self.fx.make_source(self.cmd(), actor=AGENT_A,
                                source_reference="r" * 201)
        source = self.fx.make_source(self.cmd(), actor=AGENT_A)
        with self.assertRaises(ValidationError):
            self.fx.make_memory(self.cmd(), source, actor=AGENT_A,
                                subject_id="owner HIV positive")
        self.assertNotIn("HIV", self.ops_text())

    def test_upper_case_ids_allowed(self):
        source = self.fx.make_source(self.cmd(), actor=AGENT_A, conversation_id="Ivy_QQ")
        self.fx.make_memory(self.cmd(), source, actor=AGENT_A,
                            subject_type="agent", subject_id="Ivy",
                            memory_type="episodic", attributed_to="assistant",
                            event_status="completed")

    def test_source_reference_never_enters_snapshots(self):
        self.fx.make_source(self.cmd(), source_reference="note about HIV test")
        self.assertNotIn("HIV", self.ops_text())

    def test_erasure_redacts_identifiers_of_deleted_records(self):
        source = self.fx.make_source(self.cmd(), actor=AGENT_A,
                                     conversation_id="talk_HIV_result")
        self.fx.make_memory(self.cmd(), source, actor=AGENT_A,
                            subject_id="owner_HIV_positive")
        self.assertIn("HIV", self.ops_text())  # positive control (valid slugs)
        self.store.erase_source(OWNER, self.cmd(),
                                plan=self.store.inspect_source_erasure(source),
                                reason="privacy erasure")
        self.assertNotIn("HIV", self.ops_text())
        report = self.store.verify_invariants()
        self.assertTrue(report.ok, report.problems)

    def test_hard_delete_redacts_memory_identifiers_keeps_live_source(self):
        source = self.fx.make_source(self.cmd(), conversation_id="kept_thread")
        mem = self.fx.make_memory(self.cmd(), source, subject_id="owner_HIV_positive")
        self.store.hard_delete_memory(OWNER, self.cmd(),
                                      plan=self.store.inspect_hard_delete(mem),
                                      reason="owner erase")
        text = self.ops_text()
        self.assertNotIn("HIV", text)
        self.assertIn("kept_thread", text)  # the surviving source is untouched
        self.assertTrue(self.store.verify_invariants().ok)

    def test_health_check_flags_surviving_identifier(self):
        source = self.fx.make_source(self.cmd())
        mem = self.fx.make_memory(self.cmd(), source, subject_id="owner_secret")
        self.store.hard_delete_memory(OWNER, self.cmd(),
                                      plan=self.store.inspect_hard_delete(mem),
                                      reason="owner erase")
        conn = sqlite3.connect(self.fx.db_path)
        try:
            conn.execute("UPDATE operations SET after_json = '{\"subject_id\": \"x\"}' "
                         "WHERE target_id = ? AND action_type = 'create'", (mem,))
            conn.commit()
        finally:
            conn.close()
        report = self.store.verify_invariants()
        self.assertFalse(report.ok)
        self.assertIn("identifier survives", " | ".join(report.problems))


if __name__ == "__main__":
    unittest.main()
