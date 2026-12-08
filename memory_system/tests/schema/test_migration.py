"""Database creation (0 -> 1, then every upgrade step) and reopening (test family 1).

Covers: atomic construction, exact inventory, metadata singleton, migration
audit, safe rerun, reopening, rejection of newer/unknown/partial schemas,
and forced mid-migration rollback with file cleanup.

Run (from the folder that contains memory_system/):
    python -m unittest discover -s memory_system/tests -t . -v
"""

import os
import sqlite3
import tempfile
import unittest
from unittest import mock

from memory_system import (
    MemoryStore,
    SchemaVersionError,
    StorageError,
    initialize_database,
)
from memory_system import schema
from memory_system.lifecycle import migrations
from memory_system.tests.testkit import FixedClock, SequentialUuids


class MigrationTestBase(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory(prefix="memory_v2_migration_")
        self.addCleanup(self.tmpdir.cleanup)
        self.db_path = os.path.join(self.tmpdir.name, "synthetic.sqlite3")
        self.clock = FixedClock()
        self.uuids = SequentialUuids()

    def initialize(self):
        return initialize_database(self.db_path, clock=self.clock,
                                   uuid_factory=self.uuids)


class FreshMigrationTests(MigrationTestBase):
    def test_creates_exactly_eight_application_tables(self):
        self.initialize()
        conn = sqlite3.connect(self.db_path)
        try:
            tables = {
                name for (name,) in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                ) if not name.startswith("sqlite_")
            }
        finally:
            conn.close()
        self.assertEqual(tables, set(schema.TABLES_V2))
        self.assertEqual(len(tables), 8)

    def test_creates_expected_columns_and_indexes(self):
        self.initialize()
        conn = sqlite3.connect(self.db_path)
        try:
            for table, expected in schema.EXPECTED_COLUMNS_V2.items():
                actual = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
                self.assertEqual(actual, set(expected), f"columns of {table}")
            indexes = {
                name for (name,) in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'index'"
                ) if name.startswith("idx_")
            }
            self.assertEqual(indexes, set(schema.CREATE_INDEX_STATEMENTS_V2))
        finally:
            conn.close()

    def test_metadata_singleton_row(self):
        info = self.initialize()
        self.assertEqual(info.schema_version, schema.SCHEMA_VERSION)
        self.assertEqual(info.schema_version, 2)
        conn = sqlite3.connect(self.db_path)
        try:
            rows = conn.execute("SELECT singleton_key, database_id, schema_version "
                                "FROM database_metadata").fetchall()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0][0], 1)
            self.assertEqual(rows[0][1], info.database_id)
            self.assertEqual(rows[0][2], 2)
            # A second metadata row is impossible.
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO database_metadata (singleton_key, database_id, "
                    "schema_version, created_at, updated_at) VALUES "
                    "(2, 'x', 1, '2030-01-01T12:00:00.000000Z', "
                    "'2030-01-01T12:00:00.000000Z')"
                )
        finally:
            conn.close()

    def test_migration_audit_operation_written(self):
        info = self.initialize()
        conn = sqlite3.connect(self.db_path)
        try:
            rows = conn.execute(
                "SELECT actor_type, actor_id, action_type, target_type, target_id, "
                "before_json FROM operations"
            ).fetchall()
        finally:
            conn.close()
        # One audited row per step: the 0 -> 1 recipe, then 1 -> 2.
        self.assertEqual(len(rows), 2)
        actor_type, actor_id, action, target_type, target_id, before = rows[0]
        self.assertEqual(actor_type, "migration")
        self.assertEqual(actor_id, "migration_0_to_1")
        self.assertEqual(action, "migrate")
        self.assertEqual(target_type, "database")
        self.assertEqual(target_id, info.database_id)
        self.assertIsNone(before)
        self.assertEqual(rows[1][:5], ("migration", "migration_1_to_2", "migrate",
                                       "database", info.database_id))

    def test_rerun_on_valid_v1_is_safe_noop(self):
        first = self.initialize()
        conn = sqlite3.connect(self.db_path)
        ops_before = conn.execute("SELECT COUNT(*) FROM operations").fetchone()[0]
        conn.close()

        second = initialize_database(self.db_path, clock=self.clock,
                                     uuid_factory=SequentialUuids(prefix="99999999-0000-4000-8000"))
        self.assertEqual(second.database_id, first.database_id)
        self.assertEqual(second.created_at, first.created_at)

        conn = sqlite3.connect(self.db_path)
        ops_after = conn.execute("SELECT COUNT(*) FROM operations").fetchone()[0]
        conn.close()
        self.assertEqual(ops_before, ops_after)

    def test_store_reopens_completed_database(self):
        info = self.initialize()
        store = MemoryStore(self.db_path).open()
        try:
            self.assertTrue(store.health_check())
            self.assertEqual(store.get_database_info().database_id, info.database_id)
        finally:
            store.close()


class RejectionTests(MigrationTestBase):
    def test_newer_schema_version_rejected(self):
        self.initialize()
        conn = sqlite3.connect(self.db_path)
        conn.execute("UPDATE database_metadata SET schema_version = 99")
        conn.commit()
        conn.close()
        with self.assertRaises(SchemaVersionError):
            self.initialize()
        with self.assertRaises(SchemaVersionError):
            MemoryStore(self.db_path).open()

    def test_unknown_non_empty_sqlite_database_rejected(self):
        conn = sqlite3.connect(self.db_path)
        conn.execute("CREATE TABLE strangers (id INTEGER PRIMARY KEY)")
        conn.commit()
        conn.close()
        with self.assertRaises(StorageError):
            self.initialize()

    def test_non_sqlite_file_rejected_and_preserved(self):
        with open(self.db_path, "w", encoding="utf-8") as fh:
            fh.write("this is not a database, do not delete me")
        with self.assertRaises(StorageError):
            self.initialize()
        self.assertTrue(os.path.exists(self.db_path))
        with open(self.db_path, encoding="utf-8") as fh:
            self.assertIn("do not delete me", fh.read())

    def test_partial_memory_v2_schema_rejected(self):
        conn = sqlite3.connect(self.db_path)
        conn.execute(schema.CREATE_TABLE_STATEMENTS_V1["database_metadata"])
        conn.execute(schema.CREATE_TABLE_STATEMENTS_V1["sources"])
        conn.commit()
        conn.close()
        with self.assertRaises(StorageError):
            self.initialize()

    def test_open_without_initialization_rejected(self):
        with self.assertRaises(StorageError):
            MemoryStore(self.db_path).open()


class MidMigrationFailureTests(MigrationTestBase):
    def test_failure_rolls_back_and_removes_new_file(self):
        def explode():
            raise RuntimeError("simulated construction failure after tables")

        migrations._post_table_creation_hook = explode
        self.addCleanup(setattr, migrations, "_post_table_creation_hook", None)

        with self.assertRaises(RuntimeError):
            self.initialize()

        # No partial "version 0.5" file may remain on disk.
        self.assertFalse(os.path.exists(self.db_path))

        # After removing the failure, the same path initializes cleanly.
        migrations._post_table_creation_hook = None
        info = self.initialize()
        self.assertEqual(info.schema_version, schema.SCHEMA_VERSION)

    def test_failed_upgrade_step_during_creation_removes_new_file(self):
        def failing_step(conn):
            raise RuntimeError("simulated failure in step 1 -> 2")

        with mock.patch.dict(migrations.UPGRADE_STEPS, {1: failing_step}):
            with self.assertRaises(RuntimeError):
                self.initialize()
        self.assertFalse(os.path.exists(self.db_path))

    def test_failure_on_preexisting_empty_file_preserves_file(self):
        # An existing empty file is a valid version-0 database; a failed
        # migration must roll back but NOT delete a file we did not create.
        open(self.db_path, "wb").close()

        def explode():
            raise RuntimeError("simulated failure")

        migrations._post_table_creation_hook = explode
        self.addCleanup(setattr, migrations, "_post_table_creation_hook", None)

        with self.assertRaises(RuntimeError):
            self.initialize()
        self.assertTrue(os.path.exists(self.db_path))

        conn = sqlite3.connect(self.db_path)
        try:
            tables = conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        finally:
            conn.close()
        self.assertEqual(tables, [])  # rollback left version 0


class ForeignKeyEnforcementTests(MigrationTestBase):
    def test_foreign_keys_enforced_on_store_connections(self):
        self.initialize()
        store = MemoryStore(self.db_path).open()
        try:
            enabled = store._conn.execute("PRAGMA foreign_keys").fetchone()[0]
            self.assertEqual(enabled, 1)
            with self.assertRaises(sqlite3.IntegrityError):
                store._conn.execute(
                    "INSERT INTO memory_sources (id, memory_id, source_id, "
                    "evidence_role, created_at) VALUES ('b', 'ghost-memory', "
                    "'ghost-source', 'primary', '2030-01-01T12:00:00.000000Z')"
                )
        finally:
            store.close()


if __name__ == "__main__":
    unittest.main()
