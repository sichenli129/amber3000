"""Derived vectors (Stage 4): the embedder contract, sync, purge, health.

Proves what is sent to the embedder (never text the owner is hiding or
deleting), that a correction or a permanent deletion removes the vectors in
the same transaction (and their bytes leave the database files), that a
change during an embedder call wins over the stale vector, and that embedder
failures write nothing.

Run (from the folder that contains memory_system/):
    python -m unittest discover -s memory_system/tests -t . -v
"""

import array
import math
import os
import sqlite3
import unittest

from memory_system import (
    EmbedderError,
    MemoryStore,
    ValidationError,
    vectors,
)
from memory_system.tests.fake_embedder import HashingEmbedder
from memory_system.tests.testkit import AGENT_A, OWNER, StoreTestBase


class EmbeddingTestBase(StoreTestBase):
    """A store opened with a fake embedder (the fixture's own store closed)."""

    def setUp(self):
        super().setUp()
        self.store.close()
        self.embedder = HashingEmbedder()
        self.store = self.open_store(self.embedder)

    def open_store(self, embedder):
        store = MemoryStore(self.fx.db_path, clock=self.fx.clock,
                            uuid_factory=self.fx.uuids, embedder=embedder).open()
        self.addCleanup(store.close)
        self.fx.store = store  # the fixture helpers write through it
        return store

    def memory(self, text, **kwargs):
        source = self.fx.make_source(self.cmd(), content=text)
        return self.fx.make_memory(self.cmd(), source, text=text, **kwargs)

    def version(self, memory_id):
        return self.store.get_memory(memory_id).row_version

    def vector_rows(self, memory_id=None):
        sql = "SELECT memory_id, embedder_key, content_hash, vector FROM memory_embeddings"
        params = ()
        if memory_id is not None:
            sql += " WHERE memory_id = ?"
            params = (memory_id,)
        return self.store._require_open().execute(sql, params).fetchall()


class EmbedderContractTests(unittest.TestCase):
    def test_bad_embedders_are_rejected(self):
        for key in ("", " lead", "x" * 101, "bad key", None, 5):
            with self.assertRaises(ValidationError):
                vectors.check_embedder(HashingEmbedder(key=key))
        for dims in (0, 4097, 1.5, True, None):
            with self.assertRaises(ValidationError):
                vectors.check_embedder(HashingEmbedder(dimensions=dims))

        class NoQuery:
            key, dimensions = "k", 3

            def embed_documents(self, texts):
                return []

        with self.assertRaises(ValidationError):
            vectors.check_embedder(NoQuery())

    def test_vectors_are_unit_float32_and_round_trip(self):
        unit = vectors.unit_vector([3, 4], 2)
        self.assertAlmostEqual(math.hypot(*unit), 1.0, places=6)
        self.assertEqual(vectors.from_blob(vectors.to_blob(unit)), unit)
        self.assertEqual(len(vectors.to_blob(unit)), 8)
        self.assertAlmostEqual(vectors.dot(unit, unit), 1.0, places=6)

    def test_bad_vectors_are_embedder_errors(self):
        for bad in ([1.0], [0.0, 0.0], [float("nan"), 1.0], [True, 1.0], ["1", 2],
                    [float("inf"), 1.0], 7):
            with self.assertRaises(EmbedderError):
                vectors.unit_vector(bad, 2)

    def test_store_rejects_a_bad_embedder_at_construction(self):
        with self.assertRaises(ValidationError):
            MemoryStore("unused.sqlite3", embedder=HashingEmbedder(key="has space"))


class SyncTests(EmbeddingTestBase):
    def test_sync_embeds_each_eligible_memory_once(self):
        a = self.memory("Test-Owner drinks tea every morning.")
        b = self.memory("测试主人住在新加坡。")
        status = self.store.embedding_status()
        self.assertEqual((status.eligible, status.embedded, status.missing), (2, 0, 2))

        report = self.store.sync_embeddings(batch_size=1)
        self.assertEqual((report.embedded, report.skipped), (2, 0))
        self.assertEqual({r[0] for r in self.vector_rows()}, {a, b})
        status = self.store.embedding_status()
        self.assertEqual((status.embedded, status.missing), (2, 0))
        self.assertEqual(status.by_key, (("test-hash:64", 2),))

        calls = len(self.embedder.documents_seen)
        self.assertEqual(self.store.sync_embeddings().embedded, 0)
        self.assertEqual(len(self.embedder.documents_seen), calls)  # nothing re-sent

    def test_limit_and_batch_size_are_validated(self):
        self.memory("One.")
        self.memory("Two.")
        self.assertEqual(self.store.sync_embeddings(limit=1).embedded, 1)
        for bad in (0, 257, True, "3"):
            with self.assertRaises(ValidationError):
                self.store.sync_embeddings(batch_size=bad)
        with self.assertRaises(ValidationError):
            self.store.sync_embeddings(limit=0)

    def test_hidden_text_is_never_sent_to_the_embedder(self):
        deleted = self.memory("SECRET-deleted plan.")
        archived = self.memory("SECRET-archived plan.")
        expiring = self.memory("SECRET-expired plan.")
        pending_request = self.memory("SECRET-pending-request plan.")
        rejected = self.memory("SECRET-rejected procedure.", memory_type="procedural")
        pending_procedure = self.memory("Visible-later procedure.", memory_type="procedural")
        self.store.soft_delete_memory(OWNER, self.cmd(), memory_id=deleted,
                                      expected_version=1, reason="test")
        self.store.archive_memory(OWNER, self.cmd(), memory_id=archived, expected_version=1)
        self.store.set_expiration(OWNER, self.cmd(), memory_id=expiring,
                                  expires_at="2030-01-01T12:00:30Z", expected_version=1)
        self.store.request_deletion(AGENT_A, self.cmd(), memory_id=pending_request,
                                    action="soft_delete", reason="outdated")
        self.store.reject_procedure(OWNER, self.cmd(), memory_id=rejected,
                                    expected_version=1)
        self.fx.clock.tick(60)

        self.store.sync_embeddings()
        self.assertEqual([r[0] for r in self.vector_rows()], [pending_procedure])
        self.assertFalse([t for t in self.embedder.documents_seen if "SECRET" in t])
        self.assertEqual(self.store.embedding_status().eligible, 1)

    def test_soft_delete_keeps_the_vector_so_restore_needs_no_api_call(self):
        mem = self.memory("Test-Owner owns a bicycle.")
        self.store.sync_embeddings()
        self.store.soft_delete_memory(OWNER, self.cmd(), memory_id=mem,
                                      expected_version=1, reason="test")
        self.assertEqual(len(self.vector_rows(mem)), 1)
        self.store.restore_memory(OWNER, self.cmd(), memory_id=mem,
                                  expected_version=2, reason="test")
        sent = len(self.embedder.documents_seen)
        self.assertEqual(self.store.sync_embeddings().embedded, 0)
        self.assertEqual(len(self.embedder.documents_seen), sent)

    def test_a_store_without_embedder_reports_but_cannot_sync(self):
        self.memory("Fact.")
        plain = MemoryStore(self.fx.db_path).open()
        self.addCleanup(plain.close)
        status = plain.embedding_status()
        self.assertIsNone(status.embedder_key)
        self.assertEqual((status.eligible, status.missing), (1, 1))
        with self.assertRaises(ValidationError):
            plain.sync_embeddings()


class PurgeTests(EmbeddingTestBase):
    MARKER_TEXT = "Test-Owner hides the spare key under flowerpot ZQX-7731."

    def file_bytes(self):
        data = b""
        for path in (self.fx.db_path, self.fx.db_path + "-wal"):
            if os.path.exists(path):
                with open(path, "rb") as fh:
                    data += fh.read()
        return data

    def embedded_marker(self):
        mem = self.memory(self.MARKER_TEXT)
        self.store.sync_embeddings()
        blob = self.vector_rows(mem)[0][3]
        self.store._require_open().execute("PRAGMA wal_checkpoint(TRUNCATE)")
        self.assertIn(blob, self.file_bytes())  # positive control
        return mem, blob

    def test_correction_removes_old_vectors_in_the_same_transaction(self):
        mem = self.memory("Test-Owner likes the colour bleu.")
        self.store.sync_embeddings()
        self.store.correct_memory_text(OWNER, self.cmd(), memory_id=mem,
                                       new_text="Test-Owner likes the colour blue.",
                                       expected_version=1, reason="typo")
        self.assertEqual(self.vector_rows(mem), [])
        self.assertEqual(self.store.embedding_status().missing, 1)
        self.store.sync_embeddings()
        self.assertEqual(self.embedder.documents_seen[-1], "Test-Owner likes the colour blue.")
        self.assertTrue(self.store.verify_invariants().ok)

    def test_hard_delete_removes_vector_bytes_from_the_files(self):
        mem, blob = self.embedded_marker()
        self.store.hard_delete_memory(OWNER, self.cmd(),
                                      plan=self.store.inspect_hard_delete(mem),
                                      reason="privacy")
        self.assertEqual(self.vector_rows(mem), [])
        self.assertNotIn(blob, self.file_bytes())

    def test_source_erasure_removes_vector_bytes_from_the_files(self):
        mem, blob = self.embedded_marker()
        source = self.store.list_memory_sources(mem)[0].source_id
        self.store.erase_source(OWNER, self.cmd(),
                                plan=self.store.inspect_source_erasure(source),
                                reason="privacy")
        self.assertEqual(self.vector_rows(), [])
        self.assertNotIn(blob, self.file_bytes())

    def test_approved_hard_delete_request_removes_vectors(self):
        mem, blob = self.embedded_marker()
        request = self.store.request_deletion(AGENT_A, self.cmd(), memory_id=mem,
                                              action="hard_delete", reason="incorrect")
        self.store.approve_deletion_request(
            OWNER, self.cmd(), request_id=request.id, expected_version=1,
            reason="approved", plan=self.store.inspect_hard_delete(mem))
        self.assertEqual(self.vector_rows(), [])
        self.assertNotIn(blob, self.file_bytes())

    def test_drop_embeddings_removes_one_key_only(self):
        self.memory("Fact one.")
        self.store.sync_embeddings()
        other = self.open_store(HashingEmbedder(key="other-model:32", dimensions=32))
        other.sync_embeddings()
        self.assertEqual(len(self.vector_rows()), 2)
        self.assertEqual(other.drop_embeddings("test-hash:64"), 1)
        self.assertEqual([r[1] for r in self.vector_rows()], ["other-model:32"])
        with self.assertRaises(ValidationError):
            other.drop_embeddings("")


class RaceAndFailureTests(EmbeddingTestBase):
    def test_correction_during_the_embedder_call_wins(self):
        mem = self.memory("Test-Owner's dog is called Bao.")

        def correct_meanwhile(texts):
            self.store.correct_memory_text(OWNER, self.cmd(), memory_id=mem,
                                           new_text="Test-Owner's dog is called Bo.",
                                           expected_version=1, reason="typo")
            return [self.embedder._vector(t) for t in texts]

        self.embedder.override = correct_meanwhile
        report = self.store.sync_embeddings()
        self.assertEqual((report.embedded, report.skipped), (0, 1))
        self.assertEqual(self.vector_rows(mem), [])

    def test_hard_delete_during_the_embedder_call_wins(self):
        mem = self.memory("A fact that will be erased mid-call.")

        def delete_meanwhile(texts):
            self.store.hard_delete_memory(OWNER, self.cmd(),
                                          plan=self.store.inspect_hard_delete(mem),
                                          reason="privacy")
            return [self.embedder._vector(t) for t in texts]

        self.embedder.override = delete_meanwhile
        report = self.store.sync_embeddings()
        self.assertEqual((report.embedded, report.skipped), (0, 1))
        self.assertEqual(self.vector_rows(), [])

    def test_embedder_outage_writes_nothing_and_a_rerun_continues(self):
        self.memory("First.")
        self.memory("Second.")
        self.store.sync_embeddings(limit=1)
        self.embedder.fail_with = ConnectionError("network unreachable")
        with self.assertRaises(EmbedderError):
            self.store.sync_embeddings()
        self.assertEqual(len(self.vector_rows()), 1)
        self.embedder.fail_with = None
        self.assertEqual(self.store.sync_embeddings().embedded, 1)

    def test_wrong_shaped_replies_are_embedder_errors(self):
        self.memory("Fact.")
        for reply in (lambda texts: [], lambda texts: [[1.0] * 3],
                      lambda texts: [[0.0] * 64], lambda texts: None):
            self.embedder.override = reply
            with self.assertRaises(EmbedderError):
                self.store.sync_embeddings()
        self.assertEqual(self.vector_rows(), [])


class HealthTests(EmbeddingTestBase):
    def test_a_vector_of_outdated_text_is_reported(self):
        mem = self.memory("Fact.")
        self.store.sync_embeddings()
        report = self.store.verify_invariants()
        self.assertTrue(report.ok)
        self.assertEqual(report.count("vectors"), 1)
        self.store._require_open().execute(
            "UPDATE memory_embeddings SET content_hash = ? WHERE memory_id = ?",
            ("f" * 64, mem))
        problems = self.store.verify_invariants().problems
        self.assertTrue(any("outdated text" in p and mem in p for p in problems))

    def test_the_table_rejects_a_vector_of_the_wrong_length(self):
        mem = self.memory("Fact.")
        with self.assertRaises(sqlite3.IntegrityError):
            self.store._require_open().execute(
                "INSERT INTO memory_embeddings VALUES (?, 'k', 2, ?, ?, "
                "'2030-01-01T12:00:00.000000Z')",
                (mem, "a" * 64, array.array("f", [1.0]).tobytes()))


if __name__ == "__main__":
    unittest.main()
