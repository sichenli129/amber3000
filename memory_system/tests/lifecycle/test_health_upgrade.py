"""Deep health check and the migration (upgrade) runner (Stage 2).

The health tests corrupt a database *behind the store's back* (raw SQL, as a
broken tool or a person editing the file might) and prove verify_invariants
reports each problem. The upgrade tests use a fictional 2 -> 3 step on top
of the current version 2 to prove the runner's mechanics: backup first,
audited steps, rollback on failure. The released 1 -> 2 step has its own
tests in test_upgrade_1_to_2.py.

Run (from the folder that contains memory_system/):
    python -m unittest discover -s memory_system/tests -t . -v
"""

import os
import sqlite3
import unittest
from unittest import mock

from memory_system import (
    SchemaVersionError,
    StorageError,
    schema,
    upgrade_database,
)
from memory_system.lifecycle import migrations
from memory_system.lifecycle.backup import list_backups
from memory_system.tests.testkit import AGENT_A, OWNER, MemoryV2Fixture, command_id


class HealthTestBase(unittest.TestCase):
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

    def raw(self, sql, params=(), foreign_keys=True):
        conn = sqlite3.connect(self.fx.db_path)
        try:
            if not foreign_keys:
                conn.execute("PRAGMA foreign_keys = OFF")
            conn.execute(sql, params)
            conn.commit()
        finally:
            conn.close()

    def problems(self):
        report = self.store.verify_invariants()
        self.assertEqual(report.ok, not report.problems)
        return " | ".join(report.problems)


class HealthyDatabaseTests(HealthTestBase):
    def test_busy_but_correct_database_is_healthy(self):
        old = self.memory("Old synthetic plan.")
        keep = self.memory("Synthetic fact to keep.")
        gone = self.memory("Synthetic fact to erase.")
        src = self.fx.make_source(self.cmd(), content="New synthetic plan.")
        self.store.supersede_memory(
            OWNER, self.cmd(), old_memory_id=old, expected_old_version=1,
            text="New synthetic plan.", memory_type="semantic", subject_type="user",
            subject_id="test-owner", attributed_to="user", scope_type="shared",
            content_mode="factual", epistemic_status="asserted",
            event_status="planned", evidence=[(src, "primary")])
        self.store.update_memory_metadata(
            OWNER, self.cmd(), memory_id=keep, expected_version=1,
            changes={"epistemic_status": "verified", "metadata_json": {"topic": "x"}})
        req = self.store.request_deletion(AGENT_A, self.cmd(), memory_id=gone,
                                          action="hard_delete", reason="owner_request")
        self.store.approve_deletion_request(
            OWNER, self.cmd(), request_id=req.id, expected_version=1,
            reason="owner confirmed", plan=self.store.inspect_hard_delete(gone))

        before_ops = len(self.store.list_operations(limit=10_000))
        report = self.store.verify_invariants()
        self.assertTrue(report.ok, report.problems)
        self.assertEqual(report.count("memories"), 3)
        self.assertEqual(report.count("pending_deletion_requests"), 0)
        # A check-up is read-only.
        self.assertEqual(len(self.store.list_operations(limit=10_000)), before_ops)

    def test_empty_database_is_healthy(self):
        report = self.store.verify_invariants()
        self.assertTrue(report.ok, report.problems)
        self.assertEqual(report.count("memories"), 0)


class CorruptionDetectionTests(HealthTestBase):
    def test_memory_without_primary_evidence(self):
        mem = self.memory("Synthetic fact.")
        self.raw("DELETE FROM memory_sources WHERE memory_id = ?", (mem,))
        self.assertIn("without primary evidence", self.problems())
        self.assertIn(mem, self.problems())

    def test_supersedes_cycle(self):
        a, b = self.memory("Fact A."), self.memory("Fact B.")
        for i, (src, dst) in enumerate(((a, b), (b, a))):
            self.raw("INSERT INTO memory_links (id, from_memory_id, to_memory_id, "
                     "link_type, created_at) VALUES (?, ?, ?, 'supersedes', ?)",
                     (self.fx.uuids(), src, dst, "2030-01-01T12:00:00.000000Z"))
        self.assertIn("supersedes cycle", self.problems())

    def test_text_leaked_into_audit_snapshot(self):
        self.memory("Synthetic fact.")
        self.raw("UPDATE operations SET after_json = '{\"text\": \"leak\"}' "
                 "WHERE rowid = (SELECT max(rowid) FROM operations)")
        self.assertIn("audit snapshots containing text", self.problems())

    def test_mixed_fingerprints_in_one_transaction(self):
        self.memory("Synthetic fact.")  # create_memory writes several audit rows
        self.raw("UPDATE operations SET command_fingerprint = ? "
                 "WHERE rowid = (SELECT max(rowid) FROM operations)", ("f" * 64,))
        self.assertIn("mixed fingerprints", self.problems())

    def test_foreign_key_violation(self):
        self.memory("Synthetic fact.")
        self.raw("INSERT INTO memory_sources (id, memory_id, source_id, evidence_role, "
                 "created_at) VALUES (?, ?, ?, 'supporting', ?)",
                 (self.fx.uuids(), self.fx.uuids(), self.fx.uuids(),
                  "2030-01-01T12:00:00.000000Z"), foreign_keys=False)
        self.assertIn("foreign_key_check", self.problems())

    def test_pending_soft_request_on_deleted_memory(self):
        mem = self.memory("Synthetic fact.")
        self.store.request_deletion(AGENT_A, self.cmd(), memory_id=mem,
                                    action="soft_delete", reason="owner_request")
        self.raw("UPDATE memories SET deleted_at = '2030-01-01T12:00:00.000000Z' "
                 "WHERE id = ?", (mem,))
        self.assertIn("pending soft_delete requests", self.problems())


def _fake_step_2_to_3(conn):
    conn.execute("CREATE TABLE upgrade_probe (id TEXT PRIMARY KEY)")


def _failing_step(conn):
    conn.execute("CREATE TABLE upgrade_probe (id TEXT PRIMARY KEY)")
    raise RuntimeError("synthetic failure mid-upgrade")


class UpgradeRunnerTests(HealthTestBase):
    def setUp(self):
        super().setUp()
        self.store.close()  # the runner works on a closed database file
        self.backup_dir = os.path.join(self.fx.tmpdir.name, "backups")

    def version_and_tables(self):
        conn = sqlite3.connect(self.fx.db_path)
        try:
            version = conn.execute("SELECT schema_version FROM database_metadata").fetchone()[0]
            tables = {r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'")}
            return version, tables
        finally:
            conn.close()

    def test_current_version_is_a_no_op_without_backup(self):
        info, backup = upgrade_database(self.fx.db_path, backup_dir=self.backup_dir)
        self.assertEqual(info.schema_version, schema.SCHEMA_VERSION)
        self.assertIsNone(backup)
        self.assertEqual(list_backups(self.backup_dir, self.fx.db_path), ())

    def test_upgrade_backs_up_first_then_applies_audited_step(self):
        with mock.patch.object(schema, "SCHEMA_VERSION", 3), \
             mock.patch.dict(migrations.UPGRADE_STEPS, {2: _fake_step_2_to_3}), \
             mock.patch.object(migrations, "_verify_version_structure", lambda c, v: None), \
             mock.patch.object(migrations, "_verify_current_structure", lambda c: None):
            info, backup = upgrade_database(self.fx.db_path, backup_dir=self.backup_dir,
                                            clock=self.fx.clock, uuid_factory=self.fx.uuids)
        self.assertEqual(info.schema_version, 3)
        version, tables = self.version_and_tables()
        self.assertEqual(version, 3)
        self.assertIn("upgrade_probe", tables)
        self.assertEqual(backup.label, "pre-migration")
        conn = sqlite3.connect(backup.path)
        try:  # the backup is the untouched version-2 database
            self.assertEqual(conn.execute(
                "SELECT schema_version FROM database_metadata").fetchone()[0], 2)
        finally:
            conn.close()
        conn = sqlite3.connect(self.fx.db_path)
        try:
            actor = conn.execute(
                "SELECT actor_id FROM operations WHERE action_type = 'migrate' "
                "ORDER BY rowid DESC LIMIT 1").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(actor, "migration_2_to_3")

    def test_failed_step_rolls_back_and_keeps_backup(self):
        with mock.patch.object(schema, "SCHEMA_VERSION", 3), \
             mock.patch.dict(migrations.UPGRADE_STEPS, {2: _failing_step}):
            with self.assertRaises(RuntimeError):
                upgrade_database(self.fx.db_path, backup_dir=self.backup_dir,
                                 clock=self.fx.clock)
        version, tables = self.version_and_tables()
        self.assertEqual(version, 2)
        self.assertNotIn("upgrade_probe", tables)
        self.assertEqual(len(list_backups(self.backup_dir, self.fx.db_path)), 1)

    def test_missing_step_refuses_before_any_backup(self):
        with mock.patch.object(schema, "SCHEMA_VERSION", 4), \
             mock.patch.dict(migrations.UPGRADE_STEPS, {2: _fake_step_2_to_3}):
            with self.assertRaises(SchemaVersionError):
                upgrade_database(self.fx.db_path, backup_dir=self.backup_dir)
        self.assertEqual(list_backups(self.backup_dir, self.fx.db_path), ())
        self.assertEqual(self.version_and_tables()[0], 2)

    def test_newer_database_and_missing_file_are_refused(self):
        with mock.patch.object(schema, "SCHEMA_VERSION", 0):
            with self.assertRaises(SchemaVersionError):
                upgrade_database(self.fx.db_path, backup_dir=self.backup_dir)
        with self.assertRaises(StorageError):
            upgrade_database(os.path.join(self.fx.tmpdir.name, "absent.sqlite3"),
                             backup_dir=self.backup_dir)

    def test_the_released_steps_are_exactly_1_to_2(self):
        self.assertEqual(sorted(migrations.UPGRADE_STEPS), [1])
        self.assertEqual(schema.SCHEMA_VERSION, 2)


if __name__ == "__main__":
    unittest.main()
