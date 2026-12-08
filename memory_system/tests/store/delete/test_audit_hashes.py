"""Hashes that outlive deletion (review finding M3, owner chose Option B).

A plain SHA-256 of a short private sentence can be confirmed by guessing.
So when records are permanently deleted (hard deletion, approved hard-delete
request, or source erasure), earlier audit rows about them lose:
- the `content_hash` inside their before/after snapshots, and
- their `command_fingerprint` (replaced, for the whole transaction, by the
  constant REDACTED_FINGERPRINT).
Consequence (documented): an identical retry of a command whose records were
since deleted is no longer recognized and raises DuplicateCommandError.

All data is synthetic.
Run (from the folder that contains memory_system/):
    python -m unittest discover -s memory_system/tests -t . -v
"""

import sqlite3
import unittest

from memory_system import DuplicateCommandError, schema
from memory_system.tests.testkit import OWNER, StoreTestBase, command_id

PRIVATE = "Owner is HIV positive."


class HashRedactionTests(StoreTestBase):
    def ops(self):
        return self.store.list_operations(limit=10_000)

    def snapshots(self):
        return " ".join(f"{o.before_json} {o.after_json}" for o in self.ops())

    def create(self, text, n):
        source = self.fx.make_source(command_id(9000 + n), content=f"Said: {text}")
        cmd = command_id(9100 + n)
        memory = self.fx.make_memory(cmd, source, text=text)
        return source, memory, cmd

    def test_hard_delete_drops_hashes_and_fingerprints(self):
        _, mem, cmd = self.create(PRIVATE, 1)
        _, keep, keep_cmd = self.create("Unrelated synthetic fact.", 2)
        private_hash = schema.hash_text(schema.normalize_text(PRIVATE))
        keep_hash = schema.hash_text("Unrelated synthetic fact.")
        self.assertIn(private_hash, self.snapshots())  # positive control

        self.store.hard_delete_memory(OWNER, self.cmd(),
                                      plan=self.store.inspect_hard_delete(mem),
                                      reason="owner erase")
        self.assertNotIn(private_hash, self.snapshots())
        created = [o for o in self.ops() if o.transaction_id == cmd]
        self.assertTrue(created)
        self.assertEqual({o.command_fingerprint for o in created},
                         {schema.REDACTED_FINGERPRINT})
        # Untouched: the surviving memory's hash and fingerprint.
        self.assertIn(keep_hash, self.snapshots())
        kept = [o for o in self.ops() if o.transaction_id == keep_cmd]
        self.assertNotIn(schema.REDACTED_FINGERPRINT,
                         {o.command_fingerprint for o in kept})
        report = self.store.verify_invariants()
        self.assertTrue(report.ok, report.problems)

    def test_source_erasure_drops_source_hash(self):
        source, mem, cmd = self.create(PRIVATE, 3)
        source_hash = self.store.get_source(source).content_hash
        self.store.erase_source(OWNER, self.cmd(),
                                plan=self.store.inspect_source_erasure(source),
                                reason="privacy erasure")
        self.assertNotIn(source_hash, self.snapshots())
        self.assertTrue(self.store.verify_invariants().ok)

    def test_retry_after_deletion_is_no_longer_recognized(self):
        source = self.fx.make_source(command_id(9201), content="Said something.")
        cmd = command_id(9202)
        kwargs = dict(text=PRIVATE, memory_type="semantic", subject_type="user",
                      subject_id="test-owner", attributed_to="user",
                      scope_type="shared", content_mode="factual",
                      epistemic_status="asserted", event_status="not_applicable",
                      evidence=[(source, "primary")])
        receipt = self.store.create_memory(OWNER, cmd, **kwargs)
        mem = receipt.outcome_ids("memory")[0]
        self.store.hard_delete_memory(OWNER, self.cmd(),
                                      plan=self.store.inspect_hard_delete(mem),
                                      reason="owner erase")
        with self.assertRaises(DuplicateCommandError):
            self.store.create_memory(OWNER, cmd, **kwargs)

    def test_health_check_reports_a_surviving_hash(self):
        _, mem, cmd = self.create(PRIVATE, 4)
        self.store.hard_delete_memory(OWNER, self.cmd(),
                                      plan=self.store.inspect_hard_delete(mem),
                                      reason="owner erase")
        conn = sqlite3.connect(self.fx.db_path)
        try:  # put a hash back behind the store's back
            conn.execute("UPDATE operations SET after_json = ? WHERE target_id = ? "
                         "AND action_type = 'create'",
                         ('{"content_hash": "' + "a" * 64 + '"}', mem))
            conn.commit()
        finally:
            conn.close()
        report = self.store.verify_invariants()
        self.assertFalse(report.ok)
        self.assertIn("hash survives", " | ".join(report.problems))


if __name__ == "__main__":
    unittest.main()
