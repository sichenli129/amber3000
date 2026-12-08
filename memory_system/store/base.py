"""Store foundation: connection lifecycle, atomic audited mutations, shared row helpers.
"""

from __future__ import annotations

import os
import sqlite3
from datetime import datetime
from typing import Callable, Optional, Tuple

from .. import schema
from ..errors import (
    DuplicateCommandError,
    NotFoundError,
    SchemaVersionError,
    StaleWriteError,
    StorageError,
    ValidationError,
)
from ..models import (
    ActorContext,
    DatabaseInfo,
    MutationReceipt,
)
from .common import (
    _MEMORY_SNAPSHOT_FIELDS,
    _SOURCE_SNAPSHOT_FIELDS,
    _Txn,
    _default_clock,
    _pick,
    _receipt_from_rows,
    _validate_command_id,
)
from .guards import (
    _guard_agent_own_id,
    _validate_actor,
)


class StoreBase:
    """Connection lifecycle, the atomic mutation framework, and the shared
    row helpers every mixin builds on.
    """

    def __init__(
        self,
        path: str,
        *,
        clock: Optional[Callable[[], datetime]] = None,
        uuid_factory: Optional[Callable[[], str]] = None,
        embedder=None,
    ) -> None:
        """``embedder`` (optional) is the host's embedding model for meaning
        search; see memory_system.retrieval.vectors for the contract."""
        self._path = path
        self._clock = clock or _default_clock
        self._uuid = uuid_factory or schema.new_uuid
        self._conn: Optional[sqlite3.Connection] = None
        self._embedder = embedder
        self._embedder_key = None
        if embedder is not None:
            from ..retrieval.vectors import check_embedder
            self._embedder_key, _ = check_embedder(embedder)

    def open(self) -> "MemoryStore":
        """Connect and verify compatibility. Never silently migrates."""
        if self._conn is not None:
            return self
        if not os.path.exists(self._path):
            raise StorageError(
                f"no database at {self._path!r}; run migrations.initialize_database first"
            )
        conn = sqlite3.connect(self._path, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            schema.apply_connection_settings(conn)
            from ..lifecycle.migrations import inspect_schema_version
            version = inspect_schema_version(conn)
            if version != schema.SCHEMA_VERSION:
                raise SchemaVersionError(
                    f"database schema version {version} is not supported version "
                    f"{schema.SCHEMA_VERSION}; run the reviewed migration explicitly"
                )
            schema.verify_current_structure(conn)
        except BaseException:
            conn.close()
            raise
        self._conn = conn
        return self

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def __enter__(self) -> "MemoryStore":
        return self.open()

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def get_database_info(self) -> DatabaseInfo:
        conn = self._require_open()
        row = conn.execute(
            "SELECT database_id, schema_version, created_at, updated_at "
            "FROM database_metadata WHERE singleton_key = 1"
        ).fetchone()
        return DatabaseInfo(
            database_id=row["database_id"],
            schema_version=int(row["schema_version"]),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            path=os.path.abspath(self._path),
        )

    def health_check(self) -> bool:
        """Quick structural check. Returns True or raises StorageError.
        For the full check-up use verify_invariants()."""
        conn = self._require_open()
        schema.verify_current_structure(conn)
        return True

    def _mutate(self, command: str, payload: dict, actor: ActorContext,
                command_id: str, allowed_actor_types: tuple,
                body: Callable[["_Txn"], None]) -> MutationReceipt:
        conn = self._require_open()
        _validate_command_id(command_id)
        # Actor check precedes the replay lookup so a known command_id cannot
        # be used as an existence oracle by an unauthorized caller.
        _validate_actor(actor, allowed_actor_types)
        # The actor is part of the fingerprint: reusing another actor's
        # command_id (even with an identical payload) is a conflicting reuse,
        # so one agent cannot replay another agent's command for its receipt.
        fingerprint = schema.hash_text(schema.canonical_json({
            "command": command, "payload": payload,
            "actor": [actor.actor_type, actor.actor_id],
        }))

        now = self._now()
        txn = _Txn(self, conn, now=now, transaction_id=command_id,
                   fingerprint=fingerprint, actor=actor)
        # Idempotency is checked INSIDE BEGIN IMMEDIATE so two writers with
        # the same command_id serialize: the second sees the committed rows
        # rather than both inserting. operations.transaction_id is not unique
        # (one transaction writes several audit rows), so the lock is the
        # uniqueness mechanism.
        conn.execute("BEGIN IMMEDIATE")
        try:
            existing = conn.execute(
                "SELECT * FROM operations WHERE transaction_id = ? ORDER BY rowid",
                (command_id,),
            ).fetchall()
            if existing:
                if existing[0]["command_fingerprint"] != fingerprint:
                    raise DuplicateCommandError(
                        f"command_id {command_id!r} was already used for a different command"
                    )
                conn.execute("ROLLBACK")
                return _receipt_from_rows(existing)
            body(txn)
            if not txn.outcomes:
                raise StorageError(f"{command} committed no operations")  # defensive
            conn.execute("COMMIT")
        except BaseException as exc:
            conn.execute("ROLLBACK")
            if isinstance(exc, sqlite3.IntegrityError):
                raise ValidationError(f"database constraint rejected {command}: {exc}") from exc
            if isinstance(exc, sqlite3.Error):
                raise StorageError(f"storage failure during {command}: {exc}") from exc
            raise
        return MutationReceipt(
            transaction_id=command_id,
            command_fingerprint=fingerprint,
            committed_at=now,
            outcomes=tuple(txn.outcomes),
        )

    def _now(self) -> str:
        return schema.format_timestamp(self._clock())

    def _flush_wal_after_erasure(self) -> None:
        """After a permanent deletion, move the WAL into the main file (where
        secure_delete has zeroed the freed pages) and truncate the WAL, so the
        deleted text does not linger in the -wal side file. Best effort: if
        another connection is reading, SQLite finishes the checkpoint later."""
        try:
            self._require_open().execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
        except sqlite3.Error:
            pass

    def _require_open(self) -> sqlite3.Connection:
        if self._conn is None:
            raise StorageError("store is not open; call open() first")
        return self._conn

    def _insert_operation(self, txn: "_Txn", action_type: str, target_type: str,
                          target_id: str, *, reason=None, before=None, after=None,
                          metadata=None) -> None:
        """Append one audit row. The ONLY writer of the operations table."""
        txn.conn.execute(
            "INSERT INTO operations (id, transaction_id, command_fingerprint, "
            "actor_type, actor_id, action_type, target_type, target_id, occurred_at, "
            "reason, before_json, after_json, metadata_json) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                schema.validate_uuid(self._uuid(), "operation_id"),
                txn.transaction_id,
                txn.fingerprint,
                txn.actor.actor_type,
                txn.actor.actor_id,
                action_type,
                target_type,
                target_id,
                txn.now,
                reason,
                None if before is None else schema.canonical_json(before),
                None if after is None else schema.canonical_json(after),
                schema.canonical_json(metadata or {}),
            ),
        )

    def _validate_evidence_shape(self, evidence) -> Tuple[Tuple[str, str], ...]:
        if not isinstance(evidence, (list, tuple)) or not evidence:
            raise ValidationError("evidence must be a non-empty sequence of "
                                  "(source_id, evidence_role) pairs")
        seen, pairs = set(), []
        for item in evidence:
            if not isinstance(item, (list, tuple)) or len(item) != 2:
                raise ValidationError("each evidence item must be (source_id, evidence_role)")
            source_id = schema.validate_uuid(item[0], "evidence source_id")
            role = schema.validate_enum(item[1], schema.EVIDENCE_ROLES, "evidence_role")
            if source_id in seen:
                raise ValidationError(f"duplicate evidence source {source_id}")
            seen.add(source_id)
            pairs.append((source_id, role))
        if not any(role == "primary" for _, role in pairs):
            raise ValidationError("every canonical memory requires at least one "
                                  "primary evidence source")
        return tuple(pairs)

    def _insert_evidence(self, txn: "_Txn", memory_id: str,
                         evidence: Tuple[Tuple[str, str], ...]) -> None:
        for source_id, role in evidence:
            source = txn.query_one("SELECT agent_id FROM sources WHERE id = ?",
                                   (source_id,))
            if source is None:
                raise NotFoundError(f"evidence source {source_id} does not exist")
            _guard_agent_own_id(txn.actor, source["agent_id"], "evidence source")
            bridge_id = schema.validate_uuid(self._uuid(), "bridge_id")
            txn.execute(
                "INSERT INTO memory_sources (id, memory_id, source_id, evidence_role, "
                "created_at) VALUES (?, ?, ?, ?, ?)",
                (bridge_id, memory_id, source_id, role, txn.now),
            )
            txn.audit("create", "memory_source", bridge_id,
                      after={"memory_id": memory_id, "source_id": source_id,
                             "evidence_role": role, "created_at": txn.now})

    def _fetch_memory_row(self, memory_id: str):
        conn = self._require_open()
        row = conn.execute("SELECT * FROM memories WHERE id = ?", (memory_id,)).fetchone()
        if row is None:
            raise NotFoundError(f"memory {memory_id} does not exist")
        return row

    def _check_version(self, txn: "_Txn", memory_id: str, expected_version):
        if not isinstance(expected_version, int) or expected_version < 1:
            raise ValidationError("expected_version must be a positive integer")
        row = txn.query_one("SELECT * FROM memories WHERE id = ?", (memory_id,))
        if row is None:
            raise NotFoundError(f"memory {memory_id} does not exist")
        if row["row_version"] != expected_version:
            raise StaleWriteError(
                f"memory {memory_id} is at row_version {row['row_version']}, "
                f"caller expected {expected_version}; reload before mutating"
            )
        return row

    def _require_other_primary(self, txn: "_Txn", memory_id: str,
                               exclude_bridge: str) -> None:
        other = txn.query_one(
            "SELECT 1 FROM memory_sources WHERE memory_id = ? AND evidence_role = "
            "'primary' AND id != ?", (memory_id, exclude_bridge),
        )
        if other is None:
            raise ValidationError(
                f"memory {memory_id} would lose its final primary evidence; "
                "attach another primary source first or delete the memory"
            )

    def _bump_memory(self, txn: "_Txn", memory_id: str, row, action: str,
                     *, reason=None, metadata=None) -> None:
        """Increment row_version/updated_at and audit the bump."""
        txn.execute(
            "UPDATE memories SET updated_at = ?, row_version = row_version + 1 "
            "WHERE id = ?", (txn.now, memory_id),
        )
        txn.audit(action, "memory", memory_id, reason=reason,
                  before={"row_version": row["row_version"]},
                  after={"row_version": row["row_version"] + 1},
                  metadata=metadata,
                  row_version=row["row_version"] + 1)

    def _memory_snapshot_by_id(self, txn: "_Txn", memory_id: str) -> dict:
        row = txn.query_one("SELECT * FROM memories WHERE id = ?", (memory_id,))
        return _pick(row, _MEMORY_SNAPSHOT_FIELDS)

    def _source_snapshot_by_id(self, txn: "_Txn", source_id: str) -> dict:
        row = txn.query_one("SELECT * FROM sources WHERE id = ?", (source_id,))
        return _pick(row, _SOURCE_SNAPSHOT_FIELDS)
