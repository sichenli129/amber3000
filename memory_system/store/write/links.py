"""Typed links between memories and supersession of changed facts.
"""

from __future__ import annotations

from typing import Optional, Sequence, Tuple

from ... import schema
from ...errors import (
    AuthorizationError,
    ConflictError,
    DependencyError,
    NotFoundError,
    ValidationError,
)
from ...models import (
    ActorContext,
    MutationReceipt,
)
from ..common import (
    _LINK_SNAPSHOT_FIELDS,
    _pick,
    _require_reason,
)
from ..guards import (
    _OWNER_OR_SYSTEM,
    _WRITERS,
    _guard_agent_active,
    _guard_agent_new_memory_scope,
    _guard_agent_reason,
    _guard_agent_same_scope,
    _guard_agent_visible,
)


class LinksMixin:
    """Typed history links and supersession (a changed fact is a new
    memory that supersedes the old one; history is never rewritten).
    """

    def create_memory_link(
        self,
        actor: ActorContext,
        command_id: str,
        *,
        from_memory_id: str,
        to_memory_id: str,
        link_type: str,
    ) -> MutationReceipt:
        from_id = schema.validate_uuid(from_memory_id, "from_memory_id")
        to_id = schema.validate_uuid(to_memory_id, "to_memory_id")
        schema.validate_enum(link_type, schema.LINK_TYPES, "link_type")
        payload = {"from_memory_id": from_id, "to_memory_id": to_id,
                   "link_type": link_type}

        def _run(txn: "_Txn") -> None:
            if txn.actor.actor_type == "agent":
                if link_type == "supersedes":
                    raise AuthorizationError(
                        "agents record a changed fact with supersede_memory, not a "
                        "bare supersedes link"
                    )
                for mid in (from_id, to_id):
                    row = txn.query_one(
                        "SELECT scope_type, agent_id, deleted_at, archived_at "
                        "FROM memories WHERE id = ?", (mid,))
                    if row is None:
                        raise NotFoundError(f"memory {mid} does not exist")
                    _guard_agent_visible(txn.actor, row)
                    _guard_agent_active(txn.actor, row,
                                        pending=self._has_pending_request(mid))
            self._create_link_in_txn(txn, from_id, to_id, link_type)

        return self._mutate("create_memory_link", payload, actor, command_id,
                            _WRITERS, _run)

    def remove_memory_link(
        self,
        actor: ActorContext,
        command_id: str,
        *,
        link_id: str,
        reason: str,
    ) -> MutationReceipt:
        link_id = schema.validate_uuid(link_id, "link_id")
        _require_reason(reason)
        payload = {"link_id": link_id, "reason": reason}

        def _run(txn: "_Txn") -> None:
            link = txn.query_one("SELECT * FROM memory_links WHERE id = ?", (link_id,))
            if link is None:
                raise NotFoundError(f"memory link {link_id} does not exist")
            txn.execute("DELETE FROM memory_links WHERE id = ?", (link_id,))
            txn.audit("remove_link", "memory_link", link_id, reason=reason,
                      before=_pick(link, _LINK_SNAPSHOT_FIELDS))

        return self._mutate("remove_memory_link", payload, actor, command_id,
                            _OWNER_OR_SYSTEM, _run)

    def supersede_memory(
        self,
        actor: ActorContext,
        command_id: str,
        *,
        old_memory_id: str,
        expected_old_version: int,
        text: str,
        memory_type: str,
        subject_type: str,
        subject_id: str,
        attributed_to: str,
        scope_type: str,
        content_mode: str,
        epistemic_status: str,
        event_status: str,
        evidence: Sequence[Tuple[str, str]],
        agent_id: Optional[str] = None,
        extraction_confidence=None,
        event_at=None,
        event_end_at=None,
        event_time_precision: Optional[str] = None,
        valid_from=None,
        valid_until=None,
        expires_at=None,
        metadata: Optional[dict] = None,
        reason: Optional[str] = None,
    ) -> MutationReceipt:
        """Atomically create the replacement memory, its primary evidence,
        and the new->old supersedes link. The old record remains historical."""
        old_id = schema.validate_uuid(old_memory_id, "old_memory_id")
        fields = self._validate_memory_fields(
            text=text, memory_type=memory_type, subject_type=subject_type,
            subject_id=subject_id, attributed_to=attributed_to, scope_type=scope_type,
            agent_id=agent_id, content_mode=content_mode,
            epistemic_status=epistemic_status, event_status=event_status,
            extraction_confidence=extraction_confidence, event_at=event_at,
            event_end_at=event_end_at, event_time_precision=event_time_precision,
            valid_from=valid_from, valid_until=valid_until, expires_at=expires_at,
            metadata=metadata,
        )
        evidence_list = self._validate_evidence_shape(evidence)
        payload = dict(fields)
        payload.update({
            "old_memory_id": old_id, "expected_old_version": expected_old_version,
            "evidence": [list(pair) for pair in evidence_list], "reason": reason,
        })

        def _run(txn: "_Txn") -> None:
            old_row = self._check_version(txn, old_id, expected_old_version)
            _guard_agent_visible(txn.actor, old_row)
            _guard_agent_active(txn.actor, old_row,
                                pending=self._has_pending_request(old_id))
            _guard_agent_new_memory_scope(txn.actor, fields)
            _guard_agent_same_scope(txn.actor, old_row, fields)
            _guard_agent_reason(txn.actor, reason)
            if old_row["deleted_at"] is not None:
                raise ConflictError(f"cannot supersede soft-deleted memory {old_id}")
            new_id = self._insert_memory(txn, fields)
            self._insert_evidence(txn, new_id, evidence_list)
            self._create_link_in_txn(txn, new_id, old_id, "supersedes")
            # Bump the old record so concurrent stale supersessions fail fast.
            self._bump_memory(txn, old_id, old_row, "update_metadata",
                              reason=reason,
                              metadata={"superseded_by": new_id})

        return self._mutate("supersede_memory", payload, actor, command_id,
                            _WRITERS, _run)

    def _create_link_in_txn(self, txn: "_Txn", from_id: str, to_id: str,
                            link_type: str) -> str:
        if from_id == to_id:
            raise ValidationError("a memory cannot link to itself")
        for mid in (from_id, to_id):
            row = txn.query_one("SELECT deleted_at FROM memories WHERE id = ?", (mid,))
            if row is None:
                raise NotFoundError(f"memory {mid} does not exist")
            if row["deleted_at"] is not None:
                raise ConflictError(f"memory {mid} is soft-deleted; restore it first")
        if link_type == "contradicts" and from_id > to_id:
            # Symmetric contradiction: store once in canonical UUID order.
            from_id, to_id = to_id, from_id
        if txn.query_one(
            "SELECT 1 FROM memory_links WHERE from_memory_id = ? AND to_memory_id = ? "
            "AND link_type = ?", (from_id, to_id, link_type),
        ) is not None:
            raise ConflictError(
                f"{link_type} link {from_id} -> {to_id} already exists"
            )
        if link_type in schema.ACYCLIC_LINK_TYPES:
            self._reject_cycle(txn, from_id, to_id, link_type)
        link_id = schema.validate_uuid(self._uuid(), "link_id")
        txn.execute(
            "INSERT INTO memory_links (id, from_memory_id, to_memory_id, link_type, "
            "created_at) VALUES (?, ?, ?, ?, ?)",
            (link_id, from_id, to_id, link_type, txn.now),
        )
        txn.audit("create_link", "memory_link", link_id,
                  after={"from_memory_id": from_id, "to_memory_id": to_id,
                         "link_type": link_type, "created_at": txn.now})
        return link_id

    def _reject_cycle(self, txn: "_Txn", from_id: str, to_id: str,
                      link_type: str) -> None:
        """Adding from_id -> to_id must not make from_id reachable from to_id."""
        seen, frontier = set(), [to_id]
        while frontier:
            current = frontier.pop()
            if current == from_id:
                raise DependencyError(
                    f"link {from_id} -> {to_id} would create a {link_type} cycle"
                )
            if current in seen:
                continue
            seen.add(current)
            rows = txn.conn.execute(
                "SELECT to_memory_id FROM memory_links "
                "WHERE from_memory_id = ? AND link_type = ?",
                (current, link_type),
            ).fetchall()
            frontier.extend(r[0] for r in rows)
