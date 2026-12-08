"""Deletion requests: agents ask, the owner decides.
"""

from __future__ import annotations

from typing import Optional, Tuple

from ... import schema
from ...errors import (
    AuthorizationError,
    ConflictError,
    NotFoundError,
    ValidationError,
)
from ...models import (
    ActorContext,
    DeletionRequestRecord,
    HardDeletePlan,
    MutationReceipt,
)
from ..common import (
    _REQUEST_SNAPSHOT_FIELDS,
    _pick,
    _request_record,
    _require_reason,
    _validate_command_id,
    _validate_request_reason,
)
from ..guards import (
    _OWNER_ONLY,
    _WRITERS,
    _guard_agent_reason,
    _guard_agent_visible,
    _validate_actor,
)


class DeletionRequestsMixin:
    """Agents request deletion; the owner approves or rejects.
    A pending request hides its memory from ordinary reads.
    """

    def get_deletion_request(self, request_id: str) -> DeletionRequestRecord:
        conn = self._require_open()
        request_id = schema.validate_uuid(request_id, "request_id")
        row = conn.execute("SELECT * FROM deletion_requests WHERE id = ?",
                           (request_id,)).fetchone()
        if row is None:
            raise NotFoundError(f"deletion request {request_id} does not exist")
        return _request_record(row)

    def list_deletion_requests(
        self,
        *,
        status: Optional[str] = None,
        requested_by_id: Optional[str] = None,
        target_memory_id: Optional[str] = None,
        limit: int = 200,
    ) -> Tuple[DeletionRequestRecord, ...]:
        """The owner's review inbox (e.g. status='pending'), oldest first."""
        conn = self._require_open()
        clauses, params = [], []
        if status is not None:
            schema.validate_enum(status, schema.DELETION_REQUEST_STATUSES, "status")
            clauses.append("status = ?")
            params.append(status)
        if requested_by_id is not None:
            clauses.append("requested_by_id = ?")
            params.append(requested_by_id)
        if target_memory_id is not None:
            clauses.append("target_memory_id = ?")
            params.append(schema.validate_uuid(target_memory_id, "target_memory_id"))
        if not isinstance(limit, int) or limit < 1:
            raise ValidationError("limit must be a positive integer")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = conn.execute(
            f"SELECT * FROM deletion_requests {where} ORDER BY created_at, id LIMIT ?",
            (*params, limit),
        ).fetchall()
        return tuple(_request_record(r) for r in rows)

    def request_deletion(
        self,
        actor: ActorContext,
        command_id: str,
        *,
        memory_id: str,
        action: str,
        reason: str,
    ) -> DeletionRequestRecord:
        """File a request to soft- or hard-delete a memory.

        The memory is hidden from ordinary reads while the request is pending;
        nothing is deleted until the owner approves. If the same actor already
        has an identical pending request, that request is returned and nothing
        new is written; if another actor does, a ConflictError reveals neither
        who filed it nor why. Returns the request record (not a receipt).
        """
        _validate_actor(actor, _WRITERS)
        _validate_command_id(command_id)
        memory_id = schema.validate_uuid(memory_id, "memory_id")
        schema.validate_enum(action, schema.DELETION_REQUEST_ACTIONS, "action")
        _guard_agent_reason(actor, reason, required=True)
        reason = _validate_request_reason(reason)
        conn = self._require_open()
        row = self._fetch_memory_row(memory_id)
        _guard_agent_visible(actor, row)
        existing = conn.execute(
            "SELECT * FROM deletion_requests WHERE target_memory_id = ? AND action = ? "
            "AND status = 'pending'", (memory_id, action),
        ).fetchone()
        if existing is not None:
            # Return the existing request only to the actor who filed it; another
            # actor learns only that a request exists (never who filed it or why).
            if (existing["requested_by_type"], existing["requested_by_id"]) == (
                    actor.actor_type, actor.actor_id):
                return _request_record(existing)
            raise ConflictError(
                f"a pending {action} request already exists for memory {memory_id}"
            )

        payload = {"memory_id": memory_id, "action": action, "reason": reason}

        def _run(txn: "_Txn") -> None:
            current = txn.query_one("SELECT * FROM memories WHERE id = ?", (memory_id,))
            if current is None:
                raise NotFoundError(f"memory {memory_id} does not exist")
            _guard_agent_visible(txn.actor, current)
            if current["deleted_at"] is not None:
                raise ConflictError(f"memory {memory_id} is already soft-deleted")
            # Re-check under the write lock (a concurrent identical request may
            # have committed after the pre-check above).
            if txn.query_one(
                "SELECT 1 FROM deletion_requests WHERE target_memory_id = ? "
                "AND action = ? AND status = 'pending'", (memory_id, action),
            ) is not None:
                raise ConflictError(
                    f"a pending {action} request already exists for memory {memory_id}"
                )
            request_id = schema.validate_uuid(self._uuid(), "request_id")
            txn.execute(
                "INSERT INTO deletion_requests (id, action, target_memory_id, "
                "target_row_version, requested_by_type, requested_by_id, reason, "
                "status, created_at, resolved_at, resolved_by) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?, NULL, NULL)",
                (request_id, action, memory_id, current["row_version"],
                 txn.actor.actor_type, txn.actor.actor_id, reason, txn.now),
            )
            txn.audit("request_delete", "deletion_request", request_id,
                      after=self._request_snapshot(txn, request_id))

        receipt = self._mutate("request_deletion", payload, actor, command_id,
                               _WRITERS, _run)
        return self.get_deletion_request(receipt.outcome_ids("deletion_request")[0])

    def withdraw_deletion_request(
        self,
        actor: ActorContext,
        command_id: str,
        *,
        request_id: str,
        reason: Optional[str] = None,
    ) -> MutationReceipt:
        """The requester cancels its own pending request; visibility returns."""
        request_id = schema.validate_uuid(request_id, "request_id")
        payload = {"request_id": request_id, "reason": reason}

        def _run(txn: "_Txn") -> None:
            _guard_agent_reason(txn.actor, reason)
            req = self._pending_request_row(txn, request_id)
            if (req["requested_by_type"], req["requested_by_id"]) != (
                    txn.actor.actor_type, txn.actor.actor_id):
                raise AuthorizationError("only the requester may withdraw a request")
            self._set_request_status(txn, req, "withdrawn", "withdraw_request", reason)

        return self._mutate("withdraw_deletion_request", payload, actor, command_id,
                            _WRITERS, _run)

    def reject_deletion_request(
        self,
        actor: ActorContext,
        command_id: str,
        *,
        request_id: str,
        reason: Optional[str] = None,
    ) -> MutationReceipt:
        """Owner keeps the memory; it becomes visible again."""
        request_id = schema.validate_uuid(request_id, "request_id")
        payload = {"request_id": request_id, "reason": reason}

        def _run(txn: "_Txn") -> None:
            req = self._pending_request_row(txn, request_id)
            self._set_request_status(txn, req, "rejected", "reject_request", reason)

        return self._mutate("reject_deletion_request", payload, actor, command_id,
                            _OWNER_ONLY, _run)

    def reject_pending_requests_from(
        self,
        actor: ActorContext,
        command_id: str,
        *,
        requested_by_id: str,
        reason: Optional[str] = None,
    ) -> MutationReceipt:
        """Owner bulk action: reject every pending request filed by one actor
        (defence against a manipulated agent hiding many memories)."""
        schema.validate_identifier(requested_by_id, "requested_by_id")
        payload = {"requested_by_id": requested_by_id, "reason": reason}

        def _run(txn: "_Txn") -> None:
            rows = txn.conn.execute(
                "SELECT * FROM deletion_requests WHERE requested_by_id = ? "
                "AND status = 'pending' ORDER BY created_at, id", (requested_by_id,),
            ).fetchall()
            if not rows:
                raise ConflictError(f"no pending requests from {requested_by_id!r}")
            for req in rows:
                self._set_request_status(txn, req, "rejected", "reject_request", reason)

        return self._mutate("reject_pending_requests_from", payload, actor, command_id,
                            _OWNER_ONLY, _run)

    def approve_deletion_request(
        self,
        actor: ActorContext,
        command_id: str,
        *,
        request_id: str,
        expected_version: int,
        reason: str,
        plan: Optional[HardDeletePlan] = None,
    ) -> MutationReceipt:
        """Owner approves: the deletion runs and the request resolves together.

        expected_version is the memory's row_version the owner reviewed. If the
        memory changed since the request (target_row_version differs), the
        review UI shows it; approving with a stale view raises StaleWriteError.
        A hard_delete request also needs the HardDeletePlan the owner previewed
        (recomputed before commit). reason is the owner's own reason; the
        requester's free text never enters the audit ledger.
        """
        request_id = schema.validate_uuid(request_id, "request_id")
        _require_reason(reason)
        if plan is not None and not isinstance(plan, HardDeletePlan):
            raise ValidationError("plan must be a HardDeletePlan from inspect_hard_delete")
        payload = {"request_id": request_id, "expected_version": expected_version,
                   "reason": reason,
                   "plan_fingerprint": None if plan is None else plan.plan_fingerprint}

        def _run(txn: "_Txn") -> None:
            req = self._pending_request_row(txn, request_id)
            memory_id = req["target_memory_id"]
            row = self._check_version(txn, memory_id, expected_version)
            if req["action"] == "soft_delete":
                if row["deleted_at"] is not None:
                    raise ConflictError(f"memory {memory_id} is already soft-deleted")
                txn.execute(
                    "UPDATE memories SET deleted_at = ?, updated_at = ?, "
                    "row_version = row_version + 1 WHERE id = ?",
                    (txn.now, txn.now, memory_id),
                )
                txn.audit("soft_delete", "memory", memory_id, reason=reason,
                          before={"deleted_at": None},
                          after={"deleted_at": txn.now,
                                 "row_version": row["row_version"] + 1},
                          row_version=row["row_version"] + 1)
                self._set_request_status(txn, req, "approved", "approve_request", reason)
                return
            # hard_delete
            if plan is None or plan.memory_id != memory_id:
                raise ValidationError(
                    "approving a hard_delete request needs the HardDeletePlan from "
                    "inspect_hard_delete for its target memory"
                )
            group, bridge_ids, link_ids, _ = self._deletion_group(memory_id)
            current = self._group_fingerprint("hard_delete", group, bridge_ids, link_ids)
            if current != plan.plan_fingerprint:
                raise ConflictError(
                    "dependency plan changed since preview; re-run inspect_hard_delete "
                    "and confirm the new plan"
                )
            # Tombstone audit for the approval; _delete_group then removes this and
            # every other request row of the group, so no reason text survives.
            txn.audit("approve_request", "deletion_request", request_id, reason=reason,
                      before={"status": "pending"},
                      after={"status": "approved", "resolved_by": txn.actor.actor_id})
            self._delete_group(txn, group, bridge_ids, link_ids, reason)

        receipt = self._mutate("approve_deletion_request", payload, actor, command_id,
                               _OWNER_ONLY, _run)
        if receipt.outcome_ids("memory", "hard_delete"):
            self._flush_wal_after_erasure()
        return receipt

    def _has_pending_request(self, memory_id: str) -> bool:
        return self._require_open().execute(
            "SELECT 1 FROM deletion_requests WHERE target_memory_id = ? "
            "AND status = 'pending'", (memory_id,),
        ).fetchone() is not None

    def _request_snapshot(self, txn: "_Txn", request_id: str) -> dict:
        row = txn.query_one("SELECT * FROM deletion_requests WHERE id = ?", (request_id,))
        return _pick(row, _REQUEST_SNAPSHOT_FIELDS)

    def _pending_request_row(self, txn: "_Txn", request_id: str):
        req = txn.query_one("SELECT * FROM deletion_requests WHERE id = ?", (request_id,))
        if req is None:
            raise NotFoundError(f"deletion request {request_id} does not exist")
        if req["status"] != "pending":
            raise ConflictError(
                f"deletion request {request_id} is already {req['status']}"
            )
        return req

    def _set_request_status(self, txn: "_Txn", req, status: str, action_type: str,
                            reason) -> None:
        txn.execute(
            "UPDATE deletion_requests SET status = ?, resolved_at = ?, resolved_by = ? "
            "WHERE id = ?", (status, txn.now, txn.actor.actor_id, req["id"]),
        )
        txn.audit(action_type, "deletion_request", req["id"], reason=reason,
                  before={"status": req["status"]},
                  after={"status": status, "resolved_by": txn.actor.actor_id})

    def _resolve_pending_requests(self, txn: "_Txn", memory_id: str, status: str, *,
                                  action: str) -> None:
        for req in txn.conn.execute(
            "SELECT * FROM deletion_requests WHERE target_memory_id = ? AND action = ? "
            "AND status = 'pending'", (memory_id, action),
        ).fetchall():
            self._set_request_status(txn, req, status, "reject_request",
                                     "resolved: memory already soft-deleted")
