"""Derived vectors: keep memory_embeddings in step with memory text (Stage 4).

Vectors are derived data. They are made only from ``memories.text`` (never
sources, chat logs, or legacy files), by the embedder the host gave the
store, and can always be dropped and rebuilt. They are not canonical, so
writing them is not an audited mutation.

What may be sent to the embedder (which may be a remote API): only memories
that are not deleted, archived, expired, rejected, or awaiting a deletion
decision. Text the owner is hiding or deleting is never sent.

When vectors go away:
- a text correction deletes the memory's vectors in the same transaction
  (they describe the old text; the next sync re-embeds the new text);
- hard deletion and source erasure delete them in the deletion transaction
  (deletion.py; the RESTRICT foreign key makes a forgotten path fail);
- ``drop_embeddings(key)`` removes one embedder's vectors (switching models).
Soft deletion, archiving and pending requests keep the vector (it stays on
this computer and is hidden by the read rules), so a restore needs no
re-embedding.

These methods are for the owner and trusted host code. Never give them to an
LLM tool: an agent's tool holds only ``agent_view(...)``.
"""

from __future__ import annotations

import sqlite3
from typing import Optional

from ...retrieval import vectors
from ...errors import StorageError, ValidationError
from ...models import EmbeddingStatus, EmbeddingSyncReport
from ..common import _NO_PENDING_REQUEST_SQL

# Memories whose text may be sent to the embedder. Pending procedures are
# included (they become visible when approved); superseded versions too
# (history search).
_ELIGIBLE_SQL = (
    "memories.deleted_at IS NULL AND memories.archived_at IS NULL "
    "AND memories.approval_state != 'rejected' "
    "AND (memories.expires_at IS NULL OR memories.expires_at > ?) "
    f"AND {_NO_PENDING_REQUEST_SQL}"
)
# A vector made from the memory's current text by this embedder.
_FRESH_VECTOR_SQL = (
    "EXISTS (SELECT 1 FROM memory_embeddings e WHERE e.memory_id = memories.id "
    "AND e.embedder_key = ? AND e.dimensions = ? "
    "AND e.content_hash = memories.content_hash)"
)
MAX_SYNC_BATCH = 256


class EmbeddingsMixin:
    """Builds, reports on, and removes the derived vectors."""

    def embedding_status(self) -> EmbeddingStatus:
        """Coverage for the store's embedder (counts only when none is set)."""
        conn = self._require_open()
        now = self._now()
        eligible = conn.execute(
            f"SELECT count(*) FROM memories WHERE {_ELIGIBLE_SQL}", (now,)).fetchone()[0]
        by_key = tuple((k, n) for k, n in conn.execute(
            "SELECT embedder_key, count(*) FROM memory_embeddings "
            "GROUP BY embedder_key ORDER BY embedder_key"))
        if self._embedder is None:
            return EmbeddingStatus(None, eligible, 0, eligible, by_key)
        key, dims = self._embedder_key, self._embedder.dimensions
        embedded = conn.execute(
            f"SELECT count(*) FROM memories WHERE {_ELIGIBLE_SQL} "
            f"AND {_FRESH_VECTOR_SQL}", (now, key, dims)).fetchone()[0]
        return EmbeddingStatus(key, eligible, embedded, eligible - embedded, by_key)

    def sync_embeddings(self, *, batch_size: int = 32,
                        limit: Optional[int] = None) -> EmbeddingSyncReport:
        """Embed every eligible memory that has no vector for its current text
        (oldest first, ``batch_size`` texts per embedder call, at most
        ``limit`` memories). Network calls happen outside any transaction;
        each batch is written in its own short transaction, and only for
        memories whose text and eligibility did not change meanwhile.
        Raises EmbedderError if the embedder fails (batches already written
        stay; a rerun continues)."""
        embedder = self._require_embedder()
        if (not isinstance(batch_size, int) or isinstance(batch_size, bool)
                or not 1 <= batch_size <= MAX_SYNC_BATCH):
            raise ValidationError(f"batch_size must be 1..{MAX_SYNC_BATCH}")
        if limit is not None and (not isinstance(limit, int) or isinstance(limit, bool)
                                  or limit < 1):
            raise ValidationError("limit must be a positive integer or None")
        conn = self._require_open()
        key, dims = self._embedder_key, embedder.dimensions
        todo = [r[0] for r in conn.execute(
            f"SELECT id FROM memories WHERE {_ELIGIBLE_SQL} "
            f"AND NOT {_FRESH_VECTOR_SQL} ORDER BY created_at, id"
            + (" LIMIT ?" if limit else ""),
            (self._now(), key, dims, *((limit,) if limit else ())))]
        embedded = skipped = 0
        for start in range(0, len(todo), batch_size):
            batch_ids = todo[start:start + batch_size]
            marks = ",".join("?" * len(batch_ids))
            rows = conn.execute(
                f"SELECT id, text, content_hash FROM memories WHERE id IN ({marks}) "
                f"AND {_ELIGIBLE_SQL} ORDER BY created_at, id",
                (*batch_ids, self._now())).fetchall()
            skipped += len(batch_ids) - len(rows)
            if not rows:
                continue
            unit = vectors.embed_documents(embedder, [r["text"] for r in rows])
            written = self._write_vectors(rows, unit, key, dims)
            embedded += written
            skipped += len(rows) - written
        return EmbeddingSyncReport(embedder_key=key, embedded=embedded, skipped=skipped)

    def drop_embeddings(self, embedder_key: str) -> int:
        """Delete every vector of ``embedder_key`` (for example after
        switching models); returns how many. Rebuildable with a sync."""
        if not isinstance(embedder_key, str) or not embedder_key:
            raise ValidationError("embedder_key must be a non-empty string")
        conn = self._require_open()
        try:
            conn.execute("BEGIN IMMEDIATE")
            try:
                count = conn.execute("DELETE FROM memory_embeddings WHERE embedder_key = ?",
                                     (embedder_key,)).rowcount
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise
        except sqlite3.Error as exc:
            raise StorageError(f"could not drop vectors: {exc}") from exc
        self._flush_wal_after_erasure()
        return count

    def _write_vectors(self, rows, unit_vectors, key: str, dims: int) -> int:
        """Insert or replace vectors, each only if its memory still has the
        text that was embedded and is still eligible (a deletion or correction
        during the embedder call wins). Returns how many were written."""
        conn = self._require_open()
        written = 0
        try:
            conn.execute("BEGIN IMMEDIATE")
            try:
                now = self._now()
                for row, unit in zip(rows, unit_vectors):
                    written += conn.execute(
                        "INSERT INTO memory_embeddings (memory_id, embedder_key, "
                        "dimensions, content_hash, vector, created_at) "
                        "SELECT id, ?, ?, content_hash, ?, ? FROM memories "
                        f"WHERE id = ? AND content_hash = ? AND {_ELIGIBLE_SQL} "
                        "ON CONFLICT (memory_id, embedder_key) DO UPDATE SET "
                        "dimensions = excluded.dimensions, "
                        "content_hash = excluded.content_hash, "
                        "vector = excluded.vector, created_at = excluded.created_at",
                        (key, dims, vectors.to_blob(unit), now, row["id"],
                         row["content_hash"], now),
                    ).rowcount
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise
        except sqlite3.Error as exc:
            raise StorageError(f"could not store vectors: {exc}") from exc
        return written

    def _purge_embeddings(self, txn, memory_ids) -> int:
        """Delete every vector of these memories inside a mutation's
        transaction (correction, hard deletion, erasure)."""
        removed = 0
        for memory_id in memory_ids:
            removed += txn.conn.execute(
                "DELETE FROM memory_embeddings WHERE memory_id = ?", (memory_id,)).rowcount
        return removed

    def _require_embedder(self):
        if self._embedder is None:
            raise ValidationError(
                "this store has no embedder; open it with MemoryStore(path, embedder=...)")
        return self._embedder
