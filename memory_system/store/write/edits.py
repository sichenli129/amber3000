"""Controlled edits and lifecycle changes to existing memories.
"""

from __future__ import annotations

from typing import Optional

from ... import schema
from ...errors import (
    ConflictError,
    ValidationError,
)
from ...models import (
    ActorContext,
    MutationReceipt,
)
from ..common import (
    _MEMORY_SNAPSHOT_FIELDS,
    _UPDATABLE_MEMORY_FIELDS,
    _pick,
    _require_reason,
)
from ..guards import (
    _OWNER_ONLY,
    _OWNER_OR_SYSTEM,
)


class EditsMixin:
    """Controlled changes to existing memories: typo correction,
    metadata, expiration, procedure approval, archive, soft delete, restore.
    """

    def correct_memory_text(
        self,
        actor: ActorContext,
        command_id: str,
        *,
        memory_id: str,
        new_text: str,
        expected_version: int,
        reason: str,
    ) -> MutationReceipt:
        """Meaning-preserving in-place correction (e.g. a typo).

        Meaningful factual/plan changes must use supersede_memory instead.
        """
        memory_id = schema.validate_uuid(memory_id, "memory_id")
        _require_reason(reason)
        normalized = schema.normalize_text(new_text)
        if not normalized:
            raise ValidationError("corrected text must not be empty")
        payload = {"memory_id": memory_id, "new_text": normalized,
                   "expected_version": expected_version, "reason": reason}

        def _run(txn: "_Txn") -> None:
            row = self._check_version(txn, memory_id, expected_version)
            if row["deleted_at"] is not None:
                raise ConflictError(f"cannot correct soft-deleted memory {memory_id}")
            new_hash = schema.hash_text(normalized)
            before = {"content_hash": row["content_hash"], "row_version": row["row_version"]}
            txn.execute(
                "UPDATE memories SET text = ?, content_hash = ?, updated_at = ?, "
                "row_version = row_version + 1 WHERE id = ?",
                (normalized, new_hash, txn.now, memory_id),
            )
            # Vectors of the old text go with it (Stage 4); a sync re-embeds.
            self._purge_embeddings(txn, [memory_id])
            txn.audit("correct", "memory", memory_id, reason=reason, before=before,
                      after={"content_hash": new_hash,
                             "row_version": row["row_version"] + 1},
                      row_version=row["row_version"] + 1)

        return self._mutate("correct_memory_text", payload, actor, command_id,
                            _OWNER_OR_SYSTEM, _run)

    def update_memory_metadata(
        self,
        actor: ActorContext,
        command_id: str,
        *,
        memory_id: str,
        changes: dict,
        expected_version: int,
        reason: Optional[str] = None,
    ) -> MutationReceipt:
        """Audited correction of non-text fields (scope, statuses, times...).

        Only fields in the approved updatable set may change. The final state
        must satisfy every cross-field rule; history is never falsified.
        """
        memory_id = schema.validate_uuid(memory_id, "memory_id")
        if not isinstance(changes, dict) or not changes:
            raise ValidationError("changes must be a non-empty dict")
        unknown = set(changes) - _UPDATABLE_MEMORY_FIELDS
        if unknown:
            raise ValidationError(
                f"fields not correctable through update_memory_metadata: {sorted(unknown)}"
            )
        if "metadata_json" in changes:
            changes = dict(changes)
            changes["metadata_json"] = schema.validate_metadata_json(
                changes["metadata_json"], "metadata_json"
            )
        payload = {"memory_id": memory_id, "changes": changes,
                   "expected_version": expected_version, "reason": reason}

        def _run(txn: "_Txn") -> None:
            row = self._check_version(txn, memory_id, expected_version)
            current = dict(row)
            merged = dict(current)
            merged.update(changes)
            validated = self._validate_memory_fields(
                text=current["text"], memory_type=current["memory_type"],
                subject_type=current["subject_type"], subject_id=current["subject_id"],
                attributed_to=current["attributed_to"], scope_type=merged["scope_type"],
                agent_id=merged["agent_id"], content_mode=merged["content_mode"],
                epistemic_status=merged["epistemic_status"],
                event_status=merged["event_status"],
                extraction_confidence=merged["extraction_confidence"],
                event_at=merged["event_at"], event_end_at=merged["event_end_at"],
                event_time_precision=merged["event_time_precision"],
                valid_from=merged["valid_from"], valid_until=merged["valid_until"],
                expires_at=merged["expires_at"],
                metadata=None,
            )
            assignments = ", ".join(f"{k} = ?" for k in changes)
            # Bind normalized values (validated timestamps/enums), except
            # metadata_json which was canonicalized before payload capture.
            values = [changes[k] if k == "metadata_json" else validated[k]
                      for k in changes]
            txn.execute(
                f"UPDATE memories SET {assignments}, updated_at = ?, "
                "row_version = row_version + 1 WHERE id = ?",
                (*values, txn.now, memory_id),
            )
            txn.audit("update_metadata", "memory", memory_id, reason=reason,
                      before=_pick(current, _MEMORY_SNAPSHOT_FIELDS),
                      after=self._memory_snapshot_by_id(txn, memory_id),
                      row_version=row["row_version"] + 1)

        return self._mutate("update_memory_metadata", payload, actor, command_id,
                            _OWNER_OR_SYSTEM, _run)

    def set_expiration(
        self,
        actor: ActorContext,
        command_id: str,
        *,
        memory_id: str,
        expires_at,
        expected_version: int,
        reason: Optional[str] = None,
    ) -> MutationReceipt:
        """Set or clear ordinary-retrieval expiry. Expiry never erases history."""
        memory_id = schema.validate_uuid(memory_id, "memory_id")
        expires_norm = None if expires_at is None else schema.normalize_timestamp(expires_at)
        payload = {"memory_id": memory_id, "expires_at": expires_norm,
                   "expected_version": expected_version, "reason": reason}

        def _run(txn: "_Txn") -> None:
            row = self._check_version(txn, memory_id, expected_version)
            if expires_norm is not None and expires_norm < row["created_at"]:
                raise ValidationError("expires_at cannot precede created_at")
            txn.execute(
                "UPDATE memories SET expires_at = ?, updated_at = ?, "
                "row_version = row_version + 1 WHERE id = ?",
                (expires_norm, txn.now, memory_id),
            )
            txn.audit("expire", "memory", memory_id, reason=reason,
                      before={"expires_at": row["expires_at"]},
                      after={"expires_at": expires_norm,
                             "row_version": row["row_version"] + 1},
                      row_version=row["row_version"] + 1)

        return self._mutate("set_expiration", payload, actor, command_id,
                            _OWNER_OR_SYSTEM, _run)

    def approve_procedure(
        self,
        actor: ActorContext,
        command_id: str,
        *,
        memory_id: str,
        expected_version: int,
        reason: Optional[str] = None,
    ) -> MutationReceipt:
        return self._decide_procedure(actor, command_id, memory_id=memory_id,
                                      expected_version=expected_version,
                                      approve=True, reason=reason)

    def reject_procedure(
        self,
        actor: ActorContext,
        command_id: str,
        *,
        memory_id: str,
        expected_version: int,
        reason: Optional[str] = None,
    ) -> MutationReceipt:
        return self._decide_procedure(actor, command_id, memory_id=memory_id,
                                      expected_version=expected_version,
                                      approve=False, reason=reason)

    def _decide_procedure(self, actor, command_id, *, memory_id, expected_version,
                          approve: bool, reason) -> MutationReceipt:
        memory_id = schema.validate_uuid(memory_id, "memory_id")
        command = "approve_procedure" if approve else "reject_procedure"
        payload = {"memory_id": memory_id, "expected_version": expected_version,
                   "reason": reason}

        def _run(txn: "_Txn") -> None:
            row = self._check_version(txn, memory_id, expected_version)
            if row["memory_type"] != "procedural":
                raise ValidationError(
                    f"memory {memory_id} is not procedural; nothing to approve/reject"
                )
            if row["deleted_at"] is not None:
                raise ConflictError(f"memory {memory_id} is soft-deleted")
            if row["approval_state"] != "pending":
                raise ConflictError(
                    f"procedure approval_state is {row['approval_state']!r}, not 'pending'"
                )
            if approve:
                txn.execute(
                    "UPDATE memories SET approval_state = 'approved', approved_by = ?, "
                    "approved_at = ?, updated_at = ?, row_version = row_version + 1 "
                    "WHERE id = ?",
                    (actor.actor_id, txn.now, txn.now, memory_id),
                )
            else:
                txn.execute(
                    "UPDATE memories SET approval_state = 'rejected', updated_at = ?, "
                    "row_version = row_version + 1 WHERE id = ?",
                    (txn.now, memory_id),
                )
            txn.audit("approve" if approve else "reject", "memory", memory_id,
                      reason=reason,
                      before={"approval_state": "pending"},
                      after={"approval_state": "approved" if approve else "rejected",
                             "row_version": row["row_version"] + 1},
                      row_version=row["row_version"] + 1)

        return self._mutate(command, payload, actor, command_id, _OWNER_ONLY, _run)

    def archive_memory(self, actor, command_id, *, memory_id, expected_version,
                       reason: Optional[str] = None) -> MutationReceipt:
        return self._lifecycle(actor, command_id, memory_id, expected_version,
                               action="archive", column="archived_at",
                               set_value=True, reason=reason)

    def unarchive_memory(self, actor, command_id, *, memory_id, expected_version,
                         reason: Optional[str] = None) -> MutationReceipt:
        return self._lifecycle(actor, command_id, memory_id, expected_version,
                               action="unarchive", column="archived_at",
                               set_value=False, reason=reason)

    def soft_delete_memory(self, actor, command_id, *, memory_id, expected_version,
                           reason: str) -> MutationReceipt:
        _require_reason(reason)
        return self._lifecycle(actor, command_id, memory_id, expected_version,
                               action="soft_delete", column="deleted_at",
                               set_value=True, reason=reason)

    def restore_memory(self, actor, command_id, *, memory_id, expected_version,
                       reason: Optional[str] = None) -> MutationReceipt:
        return self._lifecycle(actor, command_id, memory_id, expected_version,
                               action="restore", column="deleted_at",
                               set_value=False, reason=reason)

    def _lifecycle(self, actor, command_id, memory_id, expected_version, *,
                   action: str, column: str, set_value: bool, reason) -> MutationReceipt:
        memory_id = schema.validate_uuid(memory_id, "memory_id")
        payload = {"memory_id": memory_id, "expected_version": expected_version,
                   "reason": reason}

        def _run(txn: "_Txn") -> None:
            row = self._check_version(txn, memory_id, expected_version)
            current = row[column]
            if set_value and current is not None:
                raise ConflictError(f"memory {memory_id} already has {column} set")
            if not set_value and current is None:
                raise ConflictError(f"memory {memory_id} has no {column} to clear")
            if action == "archive" and row["deleted_at"] is not None:
                raise ConflictError(f"memory {memory_id} is soft-deleted")
            new_value = txn.now if set_value else None
            txn.execute(
                f"UPDATE memories SET {column} = ?, updated_at = ?, "
                "row_version = row_version + 1 WHERE id = ?",
                (new_value, txn.now, memory_id),
            )
            txn.audit(action, "memory", memory_id, reason=reason,
                      before={column: current},
                      after={column: new_value, "row_version": row["row_version"] + 1},
                      row_version=row["row_version"] + 1)
            if action == "soft_delete":
                # A pending request to soft-delete is no longer needed.
                self._resolve_pending_requests(txn, memory_id, "stale",
                                               action="soft_delete")

        return self._mutate(action + "_memory", payload, actor, command_id,
                            _OWNER_OR_SYSTEM, _run)
