"""Launch lifecycle: birth certificate, states, safe init, start over (Stage 2).

Every state is produced on purpose in a temporary folder and checked:
not_born, healthy, damaged, missing, wrong_file, unregistered, needs_upgrade.

Run (from the folder that contains memory_system/):
    python -m unittest discover -s memory_system/tests -t . -v
"""

import json
import os
import sqlite3
import tempfile
import unittest
from unittest import mock

from memory_system import StorageError, ValidationError, initialize_database, schema
from memory_system.lifecycle import launch as lifecycle
from memory_system.lifecycle.launch import (
    DAMAGED,
    HEALTHY,
    MISSING,
    NEEDS_UPGRADE,
    NOT_BORN,
    UNREGISTERED,
    WRONG_FILE,
    certificate_path_for,
    inspect_launch,
    launch_database,
    start_over,
)
from memory_system.tests.testkit import FixedClock, SequentialUuids


class LifecycleTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="memory_v2_lifecycle_")
        self.addCleanup(self.tmp.cleanup)
        self.db = os.path.join(self.tmp.name, "home", "memory.sqlite3")
        self.cert = certificate_path_for(self.db)
        self.clock = FixedClock()
        self.uuids = SequentialUuids()

    def launch(self, path=None):
        return launch_database(path or self.db, clock=self.clock, uuid_factory=self.uuids)


class StateTests(LifecycleTestBase):
    def test_certificate_sits_next_to_database(self):
        self.assertEqual(os.path.basename(self.cert), "memory.launch.json")
        self.assertEqual(os.path.dirname(self.cert), os.path.dirname(self.db))

    def test_not_born_and_inspection_creates_nothing(self):
        state = inspect_launch(self.db)
        self.assertEqual(state.state, NOT_BORN)
        self.assertFalse(os.path.exists(self.db))
        self.assertFalse(os.path.exists(os.path.dirname(self.db)))

    def test_launch_creates_database_then_certificate(self):
        state = self.launch()
        self.assertEqual(state.state, HEALTHY)
        self.assertTrue(state.is_healthy)
        self.assertEqual(state.database_id, state.certificate_id)
        with open(self.cert, encoding="utf-8") as fh:
            cert = json.load(fh)
        self.assertEqual(cert["database_id"], state.database_id)
        self.assertEqual(cert["database_file"], "memory.sqlite3")
        # The certificate holds no memory content, only identity metadata.
        self.assertEqual(set(cert), {"format", "database_id", "database_file",
                                     "created_at", "note"})

    def test_launch_is_idempotent(self):
        first = self.launch()
        mtime = os.path.getmtime(self.cert)
        again = self.launch()
        self.assertEqual(again.database_id, first.database_id)
        self.assertEqual(os.path.getmtime(self.cert), mtime)

    def test_missing_database_is_detected_and_never_recreated(self):
        self.launch()
        os.remove(self.db)
        state = inspect_launch(self.db)
        self.assertEqual(state.state, MISSING)
        with self.assertRaises(StorageError):
            self.launch()
        self.assertFalse(os.path.exists(self.db))

    def test_wrong_file_is_detected_and_refused(self):
        self.launch()
        other = os.path.join(self.tmp.name, "other.sqlite3")
        initialize_database(other)  # a different database lineage
        os.replace(other, self.db)
        state = inspect_launch(self.db)
        self.assertEqual(state.state, WRONG_FILE)
        self.assertNotEqual(state.database_id, state.certificate_id)
        with self.assertRaises(StorageError):
            self.launch()

    def test_interrupted_launch_is_completed_by_running_launch_again(self):
        # Simulate a crash after the database was created but before the certificate.
        with mock.patch.object(lifecycle, "_write_certificate",
                               side_effect=OSError("power cut")):
            with self.assertRaises(OSError):
                self.launch()
        self.assertTrue(os.path.exists(self.db))
        self.assertEqual(inspect_launch(self.db).state, UNREGISTERED)
        state = self.launch()
        self.assertEqual(state.state, HEALTHY)

    def test_damaged_file_is_reported_not_repaired(self):
        os.makedirs(os.path.dirname(self.db))
        with open(self.db, "wb") as fh:
            fh.write(b"this is not a database at all" * 100)
        state = inspect_launch(self.db)
        self.assertEqual(state.state, DAMAGED)
        with self.assertRaises(StorageError):
            self.launch()
        with open(self.db, "rb") as fh:
            self.assertTrue(fh.read().startswith(b"this is not a database"))

    def test_empty_or_foreign_sqlite_file_is_damaged(self):
        os.makedirs(os.path.dirname(self.db))
        conn = sqlite3.connect(self.db)
        conn.execute("CREATE TABLE unrelated (x)")
        conn.close()
        self.assertEqual(inspect_launch(self.db).state, DAMAGED)

    def test_unreadable_certificate_is_damaged(self):
        self.launch()
        with open(self.cert, "w", encoding="utf-8") as fh:
            fh.write("{not json")
        self.assertEqual(inspect_launch(self.db).state, DAMAGED)

    def test_newer_schema_is_damaged_and_older_needs_upgrade(self):
        self.launch()
        conn = sqlite3.connect(self.db)
        conn.execute("UPDATE database_metadata SET schema_version = 99")
        conn.commit()
        conn.close()
        self.assertEqual(inspect_launch(self.db).state, DAMAGED)
        conn = sqlite3.connect(self.db)
        conn.execute("UPDATE database_metadata SET schema_version = 1")
        conn.commit()
        conn.close()
        with mock.patch.object(schema, "SCHEMA_VERSION", 2):
            self.assertEqual(inspect_launch(self.db).state, NEEDS_UPGRADE)


class StartOverTests(LifecycleTestBase):
    def test_requires_exact_confirmation(self):
        self.launch()
        for wrong in ("", "start over", "yes", None):
            with self.assertRaises(ValidationError):
                start_over(self.db, confirmation=wrong)
        self.assertEqual(inspect_launch(self.db).state, HEALTHY)

    def test_archives_instead_of_deleting_then_allows_fresh_launch(self):
        first = self.launch()
        archived = start_over(self.db, confirmation="START OVER", clock=self.clock)
        self.assertTrue(archived)
        for path in archived:
            self.assertTrue(os.path.exists(path), path)
            self.assertIn(".archived-", os.path.basename(path))
        self.assertEqual(inspect_launch(self.db).state, NOT_BORN)
        second = self.launch()
        self.assertEqual(second.state, HEALTHY)
        self.assertNotEqual(second.database_id, first.database_id)

    def test_failed_rename_rolls_back_everything(self):
        # Review finding L2: on Windows an open handle can block one rename;
        # start over must not leave the files split between names.
        self.launch()
        real_replace = os.replace
        calls = []

        def flaky_replace(src, dst):
            calls.append(src)
            if len(calls) == 2:
                raise PermissionError("file is in use")
            return real_replace(src, dst)

        with mock.patch.object(lifecycle.os, "replace", side_effect=flaky_replace):
            with self.assertRaises(StorageError):
                start_over(self.db, confirmation="START OVER", clock=self.clock)
        self.assertEqual(inspect_launch(self.db).state, HEALTHY)
        leftovers = [n for n in os.listdir(os.path.dirname(self.db)) if ".archived-" in n]
        self.assertEqual(leftovers, [])

    def test_start_over_checkpoints_the_wal_first(self):
        self.launch()
        with mock.patch.object(lifecycle, "_checkpoint") as checkpoint:
            start_over(self.db, confirmation="START OVER", clock=self.clock)
        checkpoint.assert_called_once()

    def test_nothing_to_start_over_from(self):
        with self.assertRaises(StorageError):
            start_over(self.db, confirmation="START OVER")


if __name__ == "__main__":
    unittest.main()
