"""Shared building blocks for the store mixins: audit snapshot whitelists,
the per-mutation transaction context, small validators, and record builders.
(Permission rules live in guards.py.)
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Optional

from .. import schema
from ..errors import (
    ValidationError,
)
if TYPE_CHECKING:  # type hints only; avoids an import cycle
    from .base import StoreBase

from ..models import (
    ActorContext,
    DeletionRequestRecord,
    MemoryLinkRecord,
    MemoryRecord,
    MemorySourceRecord,
    MutationReceipt,
    OperationOutcome,
    OperationRecord,
    SourceRecord,
    VisibleMemory,
)


# Whitelisted snapshot fields. Snapshots NEVER include raw text/content or
# metadata payloads, so a hard-deleted record leaves no private text in audit.
_MEMORY_SNAPSHOT_FIELDS = (
    "memory_type", "content_hash", "subject_type", "subject_id", "attributed_to",
    "scope_type", "agent_id", "content_mode", "epistemic_status", "event_status",
    "extraction_confidence", "event_at", "event_end_at", "event_time_precision",
    "valid_from", "valid_until", "created_at", "updated_at", "expires_at",
    "approval_state", "approved_by", "approved_at", "archived_at", "deleted_at",
    "row_version",
)


_SOURCE_SNAPSHOT_FIELDS = (
    "source_type", "channel", "agent_id", "conversation_id", "speaker_role",
    "occurred_at", "ingested_at", "content_hash",
)  # source_reference is free text, so it never enters audit snapshots (R1)


_BRIDGE_SNAPSHOT_FIELDS = ("memory_id", "source_id", "evidence_role", "created_at")


_LINK_SNAPSHOT_FIELDS = ("from_memory_id", "to_memory_id", "link_type", "created_at")


# Deletion-request snapshots never include the requester's free-text reason.
_REQUEST_SNAPSHOT_FIELDS = (
    "action", "target_memory_id", "target_row_version", "requested_by_type",
    "requested_by_id", "status", "created_at", "resolved_at", "resolved_by",
)


# Hide-while-pending: ordinary reads exclude memories with a pending request.
_NO_PENDING_REQUEST_SQL = (
    "NOT EXISTS (SELECT 1 FROM deletion_requests r "
    "WHERE r.target_memory_id = memories.id AND r.status = 'pending')"
)


# memory metadata fields correctable through update_memory_metadata
_UPDATABLE_MEMORY_FIELDS = frozenset({
    "scope_type", "agent_id", "content_mode", "epistemic_status", "event_status",
    "extraction_confidence", "event_at", "event_end_at", "event_time_precision",
    "valid_from", "valid_until", "metadata_json",
})


def _default_clock() -> datetime:
    return datetime.now(timezone.utc)


class _Txn:
    """Per-mutation context: shared timestamp, transaction id, fingerprint,
    actor, and the outcome list used to build the receipt."""

    def __init__(self, store: StoreBase, conn: sqlite3.Connection, *, now: str,
                 transaction_id: str, fingerprint: str, actor: ActorContext) -> None:
        self._store = store
        self.conn = conn
        self.now = now
        self.transaction_id = transaction_id
        self.fingerprint = fingerprint
        self.actor = actor
        self.outcomes = []

    def execute(self, sql: str, params=()) -> None:
        self.conn.execute(sql, params)

    def query_one(self, sql: str, params=()):
        return self.conn.execute(sql, params).fetchone()

    def audit(self, action_type: str, target_type: str, target_id: str, *,
              reason=None, before=None, after=None, metadata=None,
              row_version: Optional[int] = None) -> None:
        self._store._insert_operation(
            self, action_type, target_type, target_id,
            reason=reason, before=before, after=after, metadata=metadata,
        )
        self.outcomes.append(OperationOutcome(
            action_type=action_type, target_type=target_type,
            target_id=target_id, row_version=row_version,
        ))


def _validate_command_id(command_id: str) -> None:
    if not isinstance(command_id, str) or not command_id.strip():
        raise ValidationError("command_id must be a non-empty string")
    if len(command_id) > schema.MAX_COMMAND_ID_LENGTH:
        raise ValidationError(
            f"command_id exceeds {schema.MAX_COMMAND_ID_LENGTH} characters"
        )


def _require_reason(reason: str) -> None:
    if not isinstance(reason, str) or not reason.strip():
        raise ValidationError("destructive operations require an explicit reason")


def _pick(row, fields: tuple) -> dict:
    data = dict(row)
    return {k: data[k] for k in fields if k in data}


def _receipt_from_rows(rows) -> MutationReceipt:
    """Rebuild the committed receipt for an identical retried command."""
    import json as _json

    outcomes = []
    for row in rows:
        row_version = None
        if row["after_json"]:
            try:
                row_version = _json.loads(row["after_json"]).get("row_version")
            except (ValueError, AttributeError):
                row_version = None
        outcomes.append(OperationOutcome(
            action_type=row["action_type"], target_type=row["target_type"],
            target_id=row["target_id"], row_version=row_version,
        ))
    return MutationReceipt(
        transaction_id=rows[0]["transaction_id"],
        command_fingerprint=rows[0]["command_fingerprint"],
        committed_at=max(row["occurred_at"] for row in rows),
        outcomes=tuple(outcomes),
    )


def _source_record(row) -> SourceRecord:
    return SourceRecord(**{k: row[k] for k in row.keys()})


def _memory_record(row) -> MemoryRecord:
    return MemoryRecord(**{k: row[k] for k in row.keys()})


def _visible_memory(row, extra=()) -> VisibleMemory:
    """A memories row selected with an ``is_current`` column (and the
    ``extra`` columns, such as a search rank) as a VisibleMemory."""
    skip = ("is_current", *extra)
    fields = {k: row[k] for k in row.keys() if k not in skip}
    return VisibleMemory(record=_memory_record(fields), is_current=bool(row["is_current"]))


def _bridge_record(row) -> MemorySourceRecord:
    return MemorySourceRecord(**{k: row[k] for k in row.keys()})


def _link_record(row) -> MemoryLinkRecord:
    return MemoryLinkRecord(**{k: row[k] for k in row.keys()})


def _request_record(row) -> DeletionRequestRecord:
    return DeletionRequestRecord(**{k: row[k] for k in row.keys()})


def _validate_request_reason(reason) -> str:
    if not isinstance(reason, str) or not reason.strip():
        raise ValidationError("a deletion request needs a short reason")
    reason = reason.strip()
    if len(reason) > schema.MAX_REQUEST_REASON_LENGTH:
        raise ValidationError(
            f"reason exceeds {schema.MAX_REQUEST_REASON_LENGTH} characters"
        )
    return reason


def _operation_record(row) -> OperationRecord:
    return OperationRecord(**{k: row[k] for k in row.keys()})
