"""Backups and physical deletion privacy (Stage 2).

Proves:
- backups are verified, self-contained copies carrying the same database_id;
- backups never overwrite each other; listing and pruning work;
- after a privacy erasure, the deleted text is gone from the database file AND
  its WAL side file (secure_delete + WAL truncation), not just from queries.

Run (from the folder that contains memory_system/):
    python -m unittest discover -s memory_system/tests -t . -v
"""

import os
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

from memory_system import StorageError, ValidationError
from memory_system.lifecycle.backup import backup_database, list_backups, prune_backups
from memory_system.tests.testkit import OWNER, MemoryV2Fixture, command_id

MARKER = "Zeta-private-marker-9137"


def _clock_at(minute):
    return lambda: datetime(2030, 1, 1, 12, minute, 0, tzinfo=timezone.utc)


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.fx = MemoryV2Fixture()
        self.addCleanup(self.fx.close)
        self.backup_dir = os.path.join(self.fx.tmpdir.name, "backups")

    def test_backup_is_verified_copy_with_same_database_id(self):
        self.fx.make_source(command_id(1), content="Synthetic backed-up fact.")
        info = backup_database(self.fx.db_path, self.backup_dir, clock=_clock_at(0))
        self.assertEqual(info.database_id, self.fx.store.get_database_info().database_id)
        self.assertEqual(info.label, "manual")
        self.assertEqual(info.created_at, "20300101T120000Z")
        self.assertTrue(info.file_name.startswith("synthetic_memory-20300101T120000Z"))
        self.assertFalse(os.path.exists(info.path + "-wal"))
        conn = sqlite3.connect(info.path)
        try:
            self.assertEqual(conn.execute("SELECT count(*) FROM sources").fetchone()[0], 1)
        finally:
            conn.close()

    def test_backup_never_overwrites_and_rejects_bad_label(self):
        backup_database(self.fx.db_path, self.backup_dir, clock=_clock_at(0))
        with self.assertRaises(StorageError):
            backup_database(self.fx.db_path, self.backup_dir, clock=_clock_at(0))
        for label in ("Manual", "with space", "", "x" * 41):
            with self.assertRaises(ValidationError):
                backup_database(self.fx.db_path, self.backup_dir, label=label)

    def test_missing_source_is_an_error(self):
        with self.assertRaises(StorageError):
            backup_database(os.path.join(self.fx.tmpdir.name, "nope.sqlite3"),
                            self.backup_dir)

    def test_list_and_prune_keep_newest(self):
        for minute in range(4):
            backup_database(self.fx.db_path, self.backup_dir, clock=_clock_at(minute),
                            label="pre-migration" if minute == 3 else "manual")
        listed = list_backups(self.backup_dir, self.fx.db_path)
        self.assertEqual([b.created_at for b in listed],
                         ["20300101T120000Z", "20300101T120100Z",
                          "20300101T120200Z", "20300101T120300Z"])
        removed = prune_backups(self.backup_dir, self.fx.db_path, keep=2)
        self.assertEqual(len(removed), 2)
        remaining = list_backups(self.backup_dir, self.fx.db_path)
        self.assertEqual([b.label for b in remaining], ["manual", "pre-migration"])
        self.assertEqual(prune_backups(self.backup_dir, self.fx.db_path, keep=0),
                         tuple(b.file_name for b in remaining))
        self.assertEqual(list_backups(self.backup_dir, self.fx.db_path), ())
        with self.assertRaises(ValidationError):
            prune_backups(self.backup_dir, self.fx.db_path, keep=-1)


class BackupLineageTests(unittest.TestCase):
    """Review finding L1: pruning must only touch backups of the same database
    lineage (database_id), not every file with the same name stem."""

    def test_prune_keeps_backups_of_a_previous_database(self):
        tmp = tempfile.TemporaryDirectory(prefix="memory_v2_lineage_")
        self.addCleanup(tmp.cleanup)
        db = os.path.join(tmp.name, "memory.sqlite3")
        backups = os.path.join(tmp.name, "backups")
        from memory_system import initialize_database
        initialize_database(db)
        old = backup_database(db, backups, clock=_clock_at(0))
        os.remove(db)                     # e.g. after start-over + new init
        initialize_database(db)
        for minute in (1, 2):
            backup_database(db, backups, clock=_clock_at(minute))
        new_id = list_backups(backups, db)[-1].database_id
        self.assertNotEqual(old.database_id, new_id)
        removed = prune_backups(backups, db, keep=1, database_id=new_id)
        self.assertEqual(len(removed), 1)
        remaining = {b.file_name for b in list_backups(backups, db)}
        self.assertIn(old.file_name, remaining)  # the old lineage is untouched
        mine = list_backups(backups, db, database_id=new_id)
        self.assertEqual(len(mine), 1)


class MaintenanceConnectionPrivacyTests(unittest.TestCase):
    """Review finding L5: upgrade and backup connections must not carry freed
    (deleted) bytes either."""

    def test_migration_connections_use_secure_delete(self):
        from memory_system.lifecycle import migrations
        tmp = tempfile.TemporaryDirectory(prefix="memory_v2_l5_")
        self.addCleanup(tmp.cleanup)
        conn = migrations._connect(os.path.join(tmp.name, "x.sqlite3"))
        try:
            self.assertEqual(conn.execute("PRAGMA secure_delete").fetchone()[0], 1)
        finally:
            conn.close()

    def test_backup_never_copies_freed_residue(self):
        fx = MemoryV2Fixture()
        self.addCleanup(fx.close)
        fx.store.close()
        conn = sqlite3.connect(fx.db_path)  # a connection WITHOUT secure_delete
        try:
            conn.execute("PRAGMA secure_delete = OFF")
            conn.execute("CREATE TABLE residue (x TEXT)")
            conn.execute("INSERT INTO residue VALUES (?)", (MARKER * 50,))
            conn.commit()
            conn.execute("DROP TABLE residue")  # freed pages keep the bytes
            conn.commit()
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        finally:
            conn.close()
        info = backup_database(fx.db_path, os.path.join(fx.tmpdir.name, "b"))
        with open(info.path, "rb") as fh:
            self.assertFalse(MARKER.encode() in fh.read(),
                             "backup carried deleted bytes from free pages")


class PhysicalErasureTests(unittest.TestCase):
    def setUp(self):
        self.fx = MemoryV2Fixture()
        self.addCleanup(self.fx.close)

    def _file_bytes(self):
        data = b""
        for path in (self.fx.db_path, self.fx.db_path + "-wal"):
            if os.path.exists(path):
                with open(path, "rb") as fh:
                    data += fh.read()
        return data

    def test_erased_text_is_gone_from_database_and_wal_files(self):
        source = self.fx.make_source(command_id(1), content=f"Source says {MARKER}.")
        self.fx.make_memory(command_id(2), source, text=f"Memory about {MARKER}.")
        # Positive control: the marker really is on disk before erasure.
        self.assertTrue(MARKER.encode() in self._file_bytes(),
                        "positive control: marker should be on disk before erasure")

        store = self.fx.store
        store.erase_source(OWNER, command_id(3),
                           plan=store.inspect_source_erasure(source),
                           reason="privacy erasure")
        self.assertFalse(MARKER.encode() in self._file_bytes(),
                         "erased text still on disk while the store is open")
        store.close()
        self.assertFalse(MARKER.encode() in self._file_bytes(),
                         "erased text still on disk after close")


if __name__ == "__main__":
    unittest.main()
