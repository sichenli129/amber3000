"""The released upgrade 1 -> 2 (Stage 4: the memory_embeddings table).

Builds a populated version-1 database on a temporary path (the version-1
store code path is the same code with SCHEMA_VERSION patched to 1), runs the
real upgrade, and proves: a verified pre-migration backup of the version-1
file, every canonical row unchanged, exactly one new table, one audited
migrate row, a healthy launch state, and a no-op rerun.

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
    inspect_launch,
    schema,
    upgrade_database,
)
from memory_system.lifecycle import migrations
from memory_system.lifecycle.backup import list_backups
from memory_system.lifecycle.launch import HEALTHY, NEEDS_UPGRADE, _write_certificate
from memory_system.tests.testkit import (
    AGENT_A,
    OWNER,
    FixedClock,
    SequentialUuids,
    command_id,
)


def _dump(path):
    """Every row of every version-1 table except the two the upgrade writes."""
    conn = sqlite3.connect(path)
    try:
        return {table: conn.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall()
                for table in schema.TABLES_V1
                if table not in ("database_metadata", "operations")}
    finally:
        conn.close()


class Upgrade1To2Tests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="memory_v2_upgrade12_")
        self.addCleanup(tmp.cleanup)
        self.db = os.path.join(tmp.name, "synthetic_v1.sqlite3")
        self.backups = os.path.join(tmp.name, "backups")
        self.clock = FixedClock()
        self.uuids = SequentialUuids()
        info = migrations._create_at_version(self.db, 1, clock=self.clock,
                                             uuid_factory=self.uuids)
        self.assertEqual(info.schema_version, 1)
        _write_certificate(self.db[:-len(".sqlite3")] + ".launch.json",
                           database_id=info.database_id, database_path=self.db,
                           created_at=info.created_at)
        self.database_id = info.database_id
        self._populate_as_version_1()

    def _populate_as_version_1(self):
        """Synthetic data written by the store while it believes version 1 is
        current: sources, memories, evidence, a supersession, a request."""
        n = iter(range(1, 100))
        with mock.patch.object(schema, "SCHEMA_VERSION", 1):
            with MemoryStore(self.db, clock=self.clock, uuid_factory=self.uuids) as store:
                src = store.create_source(
                    OWNER, command_id(next(n)), source_type="conversation",
                    speaker_role="user", content="Test-Owner moved to City B.",
                    channel="web").outcome_ids("source")[0]
                common = dict(memory_type="semantic", subject_type="user",
                              subject_id="test-owner", attributed_to="user",
                              scope_type="shared", content_mode="factual",
                              epistemic_status="asserted",
                              event_status="not_applicable",
                              evidence=[(src, "primary")])
                old = store.create_memory(OWNER, command_id(next(n)),
                                          text="Test-Owner lives in City A.",
                                          **common).outcome_ids("memory")[0]
                store.supersede_memory(OWNER, command_id(next(n)), old_memory_id=old,
                                       expected_old_version=1,
                                       text="Test-Owner lives in City B.", **common)
                other = store.create_memory(AGENT_A, command_id(next(n)),
                                            text="测试主人喜欢喝茶。",
                                            **common).outcome_ids("memory")[0]
                store.request_deletion(AGENT_A, command_id(next(n)), memory_id=other,
                                       action="soft_delete", reason="outdated")

    def test_version_1_database_needs_upgrade_and_store_refuses_it(self):
        self.assertEqual(inspect_launch(self.db).state, NEEDS_UPGRADE)
        with self.assertRaises(SchemaVersionError):
            MemoryStore(self.db).open()

    def test_upgrade_adds_only_the_vector_table_and_keeps_every_row(self):
        before = _dump(self.db)
        info, backup = upgrade_database(self.db, backup_dir=self.backups,
                                        clock=self.clock, uuid_factory=self.uuids)
        self.assertEqual(info.schema_version, 2)
        self.assertEqual(info.database_id, self.database_id)
        self.assertEqual(_dump(self.db), before)
        conn = sqlite3.connect(self.db)
        try:
            tables = {r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'")}
            self.assertEqual(tables, set(schema.TABLES_V2))
            self.assertEqual(conn.execute(
                "SELECT count(*) FROM memory_embeddings").fetchone()[0], 0)
            migrate_rows = conn.execute(
                "SELECT actor_id, before_json, after_json FROM operations "
                "WHERE action_type = 'migrate' ORDER BY rowid").fetchall()
        finally:
            conn.close()
        self.assertEqual([r[0] for r in migrate_rows],
                         ["migration_0_to_1", "migration_1_to_2"])
        self.assertEqual(migrate_rows[1][1:], ('{"schema_version":1}',
                                               '{"schema_version":2}'))

        # The backup is the untouched version-1 file, and it is verified.
        self.assertEqual(backup.label, "pre-migration")
        self.assertEqual(len(list_backups(self.backups, self.db)), 1)
        conn = sqlite3.connect(backup.path)
        try:
            self.assertEqual(conn.execute(
                "SELECT schema_version FROM database_metadata").fetchone()[0], 1)
            self.assertNotIn("memory_embeddings", {r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'")})
        finally:
            conn.close()

        self.assertEqual(inspect_launch(self.db).state, HEALTHY)
        with MemoryStore(self.db) as store:
            self.assertTrue(store.verify_invariants().ok)
            self.assertEqual(len(store.list_deletion_requests(status="pending")), 1)

    def test_rerun_after_upgrade_is_a_no_op(self):
        upgrade_database(self.db, backup_dir=self.backups, clock=self.clock,
                         uuid_factory=self.uuids)
        info, backup = upgrade_database(self.db, backup_dir=self.backups)
        self.assertIsNone(backup)
        self.assertEqual(info.schema_version, 2)
        self.assertEqual(len(list_backups(self.backups, self.db)), 1)

    def test_a_fresh_database_equals_an_upgraded_one(self):
        upgrade_database(self.db, backup_dir=self.backups, clock=self.clock,
                         uuid_factory=self.uuids)
        fresh = os.path.join(os.path.dirname(self.db), "fresh.sqlite3")
        migrations.initialize_database(fresh)

        def ddl(path):
            conn = sqlite3.connect(path)
            try:
                return sorted(conn.execute(
                    "SELECT type, name, sql FROM sqlite_master "
                    "WHERE name NOT LIKE 'sqlite_%'").fetchall())
            finally:
                conn.close()

        self.assertEqual(ddl(fresh), ddl(self.db))


if __name__ == "__main__":
    unittest.main()
