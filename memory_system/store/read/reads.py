"""Structured reads over the memory database (not semantic search).
"""

from __future__ import annotations

from typing import Optional, Tuple

from ... import schema
from ...errors import (
    NotFoundError,
    ValidationError,
)
from ...models import (
    DependencyReport,
    MemoryLinkRecord,
    MemoryRecord,
    MemorySourceRecord,
    OperationRecord,
    SourceRecord,
    SupersessionRecord,
)
from ..common import (
    _bridge_record,
    _link_record,
    _memory_record,
    _operation_record,
    _source_record,
)
from .filters import _memory_field_filters


class ReadsMixin:
    """Structured reads (not semantic search). Ordinary reads hide
    soft-deleted, archived, expired, superseded, unapproved, and
    pending-deletion records unless the caller opts in.
    """

    def get_source(self, source_id: str) -> SourceRecord:
        conn = self._require_open()
        source_id = schema.validate_uuid(source_id, "source_id")
        row = conn.execute("SELECT * FROM sources WHERE id = ?", (source_id,)).fetchone()
        if row is None:
            raise NotFoundError(f"source {source_id} does not exist")
        return _source_record(row)

    def get_memory(self, memory_id: str, *, include_hidden: bool = False) -> MemoryRecord:
        """Fetch one memory. Ordinary reads hide soft-deleted records and
        records with a pending deletion request (include_hidden shows both)."""
        conn = self._require_open()
        memory_id = schema.validate_uuid(memory_id, "memory_id")
        row = conn.execute("SELECT * FROM memories WHERE id = ?", (memory_id,)).fetchone()
        if row is None:
            raise NotFoundError(f"memory {memory_id} does not exist")
        if not include_hidden and (
            row["deleted_at"] is not None or self._has_pending_request(memory_id)
        ):
            raise NotFoundError(f"memory {memory_id} is not visible to ordinary reads")
        return _memory_record(row)

    def list_memories(
        self,
        *,
        subject_type: Optional[str] = None,
        subject_id: Optional[str] = None,
        memory_type: Optional[str] = None,
        scope_type: Optional[str] = None,
        agent_id: Optional[str] = None,
        epistemic_status: Optional[str] = None,
        event_status: Optional[str] = None,
        created_after: Optional[str] = None,
        created_before: Optional[str] = None,
        valid_at: Optional[str] = None,
        event_after: Optional[str] = None,
        event_before: Optional[str] = None,
        include_deleted: bool = False,
        include_archived: bool = False,
        include_expired: bool = False,
        include_superseded: bool = False,
        include_unapproved: bool = False,
        include_pending_deletion: bool = False,
        limit: int = 200,
    ) -> Tuple[MemoryRecord, ...]:
        """Structured (non-semantic) listing with derived-active filtering.

        By default hides soft-deleted, archived, expired, superseded,
        unapproved-procedure, and pending-deletion-request records.
        Administrative callers opt in explicitly.
        """
        conn = self._require_open()
        clauses, params = _memory_field_filters(
            subject_type=subject_type, subject_id=subject_id,
            memory_type=memory_type, scope_type=scope_type, agent_id=agent_id,
            epistemic_status=epistemic_status, event_status=event_status,
            created_after=created_after, created_before=created_before,
            valid_at=valid_at, event_after=event_after, event_before=event_before,
            live_chain=self._live_chain_sql)

        hidden_clauses, hidden_params = self._visibility_filter(
            include_deleted=include_deleted, include_archived=include_archived,
            include_expired=include_expired, include_superseded=include_superseded,
            include_unapproved=include_unapproved,
            include_pending_deletion=include_pending_deletion)
        clauses += hidden_clauses
        params += hidden_params

        if not isinstance(limit, int) or limit < 1:
            raise ValidationError("limit must be a positive integer")

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = conn.execute(
            f"SELECT * FROM memories {where} ORDER BY created_at, id LIMIT ?",
            (*params, limit),
        ).fetchall()
        return tuple(_memory_record(r) for r in rows)

    def list_agent_supersessions(self, *, limit: int = 50) -> Tuple[SupersessionRecord, ...]:
        """Recent supersessions made by agents, newest first, for owner review.

        Agents may replace a shared memory with a shared one (an audited,
        recoverable edit); this list keeps such edits visible to the owner.
        """
        if not isinstance(limit, int) or limit < 1:
            raise ValidationError("limit must be a positive integer")
        rows = self._require_open().execute(
            "SELECT l.to_memory_id, l.from_memory_id, o.actor_id, o.occurred_at "
            "FROM memory_links l JOIN operations o ON o.target_id = l.id "
            "AND o.action_type = 'create_link' AND o.actor_type = 'agent' "
            "WHERE l.link_type = 'supersedes' "
            "ORDER BY o.occurred_at DESC, o.rowid DESC LIMIT ?", (limit,),
        ).fetchall()
        return tuple(SupersessionRecord(*row) for row in rows)

    def count_memories(self) -> Tuple[int, int]:
        """Return ``(stored, current)``: all memory rows, and the rows
        ordinary reads show (not soft-deleted, archived, expired,
        superseded, unapproved, or pending deletion). Counts in SQL."""
        conn = self._require_open()
        stored = conn.execute("SELECT count(*) FROM memories").fetchone()[0]
        clauses, params = self._visibility_filter()
        current = conn.execute(
            f"SELECT count(*) FROM memories WHERE {' AND '.join(clauses)}", params
        ).fetchone()[0]
        return stored, current

    def list_memory_sources(self, memory_id: str) -> Tuple[MemorySourceRecord, ...]:
        """Evidence bridges of one memory (provenance inspection; not hidden)."""
        conn = self._require_open()
        memory_id = schema.validate_uuid(memory_id, "memory_id")
        self._fetch_memory_row(memory_id)
        rows = conn.execute(
            "SELECT * FROM memory_sources WHERE memory_id = ? ORDER BY created_at, id",
            (memory_id,),
        ).fetchall()
        return tuple(_bridge_record(r) for r in rows)

    def list_source_memories(self, source_id: str) -> Tuple[MemoryRecord, ...]:
        """All memories supported by one source, regardless of visibility.

        This is provenance/deletion-impact navigation, not retrieval.
        """
        conn = self._require_open()
        source_id = schema.validate_uuid(source_id, "source_id")
        self.get_source(source_id)
        rows = conn.execute(
            "SELECT m.* FROM memories m "
            "JOIN memory_sources ms ON ms.memory_id = m.id "
            "WHERE ms.source_id = ? ORDER BY m.created_at, m.id",
            (source_id,),
        ).fetchall()
        return tuple(_memory_record(r) for r in rows)

    def list_memory_links(
        self, memory_id: str, *, direction: str = "both"
    ) -> Tuple[MemoryLinkRecord, ...]:
        conn = self._require_open()
        memory_id = schema.validate_uuid(memory_id, "memory_id")
        if direction not in ("both", "outgoing", "incoming"):
            raise ValidationError("direction must be 'both', 'outgoing' or 'incoming'")
        if direction == "outgoing":
            where, params = "from_memory_id = ?", (memory_id,)
        elif direction == "incoming":
            where, params = "to_memory_id = ?", (memory_id,)
        else:
            where, params = "(from_memory_id = ? OR to_memory_id = ?)", (memory_id, memory_id)
        rows = conn.execute(
            f"SELECT * FROM memory_links WHERE {where} ORDER BY created_at, id", params
        ).fetchall()
        return tuple(_link_record(r) for r in rows)

    def list_operations(
        self,
        *,
        transaction_id: Optional[str] = None,
        target_type: Optional[str] = None,
        target_id: Optional[str] = None,
        action_type: Optional[str] = None,
        limit: int = 200,
    ) -> Tuple[OperationRecord, ...]:
        conn = self._require_open()
        clauses, params = [], []
        if transaction_id is not None:
            clauses.append("transaction_id = ?")
            params.append(transaction_id)
        if target_type is not None:
            schema.validate_enum(target_type, schema.TARGET_TYPES, "target_type")
            clauses.append("target_type = ?")
            params.append(target_type)
        if target_id is not None:
            clauses.append("target_id = ?")
            params.append(target_id)
        if action_type is not None:
            schema.validate_enum(action_type, schema.ACTION_TYPES, "action_type")
            clauses.append("action_type = ?")
            params.append(action_type)
        if not isinstance(limit, int) or limit < 1:
            raise ValidationError("limit must be a positive integer")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = conn.execute(
            f"SELECT * FROM operations {where} ORDER BY rowid LIMIT ?",
            (*params, limit),
        ).fetchall()
        return tuple(_operation_record(r) for r in rows)

    def inspect_dependencies(self, memory_id: str) -> DependencyReport:
        """Structural neighborhood of one memory (any visibility)."""
        conn = self._require_open()
        memory_id = schema.validate_uuid(memory_id, "memory_id")
        self._fetch_memory_row(memory_id)
        bridges = tuple(
            _bridge_record(r) for r in conn.execute(
                "SELECT * FROM memory_sources WHERE memory_id = ? ORDER BY created_at, id",
                (memory_id,),
            )
        )
        outgoing = tuple(
            _link_record(r) for r in conn.execute(
                "SELECT * FROM memory_links WHERE from_memory_id = ? ORDER BY created_at, id",
                (memory_id,),
            )
        )
        incoming = tuple(
            _link_record(r) for r in conn.execute(
                "SELECT * FROM memory_links WHERE to_memory_id = ? ORDER BY created_at, id",
                (memory_id,),
            )
        )
        superseded_by = tuple(l.from_memory_id for l in incoming if l.link_type == "supersedes")
        return DependencyReport(
            memory_id=memory_id,
            evidence_bridges=bridges,
            outgoing_links=outgoing,
            incoming_links=incoming,
            dependent_memory_ids=tuple(self._derived_dependents(memory_id)),
            superseded_by=superseded_by,
        )
