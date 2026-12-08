"""Creating sources and memories, and managing their evidence bridges.
"""

from __future__ import annotations

from typing import Optional, Sequence, Tuple

from ... import schema
from ...errors import (
    ConflictError,
    NotFoundError,
    ValidationError,
)
from ...models import (
    ActorContext,
    MutationReceipt,
)
from ..common import (
    _BRIDGE_SNAPSHOT_FIELDS,
    _pick,
    _require_reason,
)
from ..guards import (
    _OWNER_OR_SYSTEM,
    _WRITERS,
    _guard_agent_active,
    _guard_agent_new_memory_scope,
    _guard_agent_own_id,
    _guard_agent_visible,
)


class WritesMixin:
    """Create sources and memories, and manage evidence bridges.
    """

    def create_source(
        self,
        actor: ActorContext,
        command_id: str,
        *,
        source_type: str,
        speaker_role: str,
        content: str,
        channel: Optional[str] = None,
        agent_id: Optional[str] = None,
        conversation_id: Optional[str] = None,
        occurred_at=None,
        source_reference: Optional[str] = None,
        metadata: Optional[dict] = None,
    ) -> MutationReceipt:
        """Store one piece of original evidence. Creates no memory by itself."""
        schema.validate_enum(source_type, schema.SOURCE_TYPES, "source_type")
        schema.validate_enum(speaker_role, schema.SPEAKER_ROLES, "speaker_role")
        schema.validate_optional_channel(channel)
        schema.validate_optional_identifier(agent_id, "agent_id")
        schema.validate_optional_slug_identifier(conversation_id, "conversation_id")
        schema.validate_optional_source_reference(source_reference)
        normalized_content = schema.normalize_text(content)
        if not normalized_content:
            raise ValidationError("source content must not be empty")
        occurred_norm = None if occurred_at is None else schema.normalize_timestamp(occurred_at)
        metadata_text = schema.validate_metadata_json(metadata)

        payload = {
            "source_type": source_type, "speaker_role": speaker_role,
            "content": normalized_content, "channel": channel, "agent_id": agent_id,
            "conversation_id": conversation_id, "occurred_at": occurred_norm,
            "source_reference": source_reference, "metadata_json": metadata_text,
        }

        def _run(txn: "_Txn") -> None:
            _guard_agent_own_id(txn.actor, agent_id, "source agent_id")
            source_id = schema.validate_uuid(self._uuid(), "source_id")
            txn.execute(
                "INSERT INTO sources (id, source_type, channel, agent_id, "
                "conversation_id, speaker_role, occurred_at, ingested_at, content, "
                "content_hash, source_reference, metadata_json) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (source_id, source_type, channel, agent_id, conversation_id,
                 speaker_role, occurred_norm, txn.now, normalized_content,
                 schema.hash_text(normalized_content), source_reference, metadata_text),
            )
            txn.audit("create", "source", source_id,
                      after=self._source_snapshot_by_id(txn, source_id))

        return self._mutate("create_source", payload, actor, command_id,
                            _WRITERS, _run)

    def create_memory(
        self,
        actor: ActorContext,
        command_id: str,
        *,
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
    ) -> MutationReceipt:
        """Create one canonical memory with at least one primary evidence bridge.

        Procedural memories always begin approval_state='pending'; all others
        are 'not_required'. Approval is a separate owner-only operation.
        """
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
        payload["evidence"] = [list(pair) for pair in evidence_list]

        def _run(txn: "_Txn") -> None:
            _guard_agent_new_memory_scope(txn.actor, fields)
            memory_id = self._insert_memory(txn, fields)
            self._insert_evidence(txn, memory_id, evidence_list)

        return self._mutate("create_memory", payload, actor, command_id,
                            _WRITERS, _run)

    def add_memory_source(
        self,
        actor: ActorContext,
        command_id: str,
        *,
        memory_id: str,
        source_id: str,
        evidence_role: str,
        expected_version: int,
    ) -> MutationReceipt:
        memory_id = schema.validate_uuid(memory_id, "memory_id")
        source_id = schema.validate_uuid(source_id, "source_id")
        schema.validate_enum(evidence_role, schema.EVIDENCE_ROLES, "evidence_role")
        payload = {"memory_id": memory_id, "source_id": source_id,
                   "evidence_role": evidence_role, "expected_version": expected_version}

        def _run(txn: "_Txn") -> None:
            row = self._check_version(txn, memory_id, expected_version)
            _guard_agent_visible(txn.actor, row)
            _guard_agent_active(txn.actor, row,
                                pending=self._has_pending_request(memory_id))
            source = txn.query_one("SELECT agent_id FROM sources WHERE id = ?",
                                   (source_id,))
            if source is None:
                raise NotFoundError(f"source {source_id} does not exist")
            _guard_agent_own_id(txn.actor, source["agent_id"], "evidence source")
            if txn.query_one(
                "SELECT 1 FROM memory_sources WHERE memory_id = ? AND source_id = ?",
                (memory_id, source_id),
            ) is not None:
                raise ConflictError(
                    f"memory {memory_id} already links source {source_id}"
                )
            bridge_id = schema.validate_uuid(self._uuid(), "bridge_id")
            txn.execute(
                "INSERT INTO memory_sources (id, memory_id, source_id, evidence_role, "
                "created_at) VALUES (?, ?, ?, ?, ?)",
                (bridge_id, memory_id, source_id, evidence_role, txn.now),
            )
            txn.audit("create", "memory_source", bridge_id,
                      after={"memory_id": memory_id, "source_id": source_id,
                             "evidence_role": evidence_role, "created_at": txn.now})
            self._bump_memory(txn, memory_id, row, "update_metadata")

        return self._mutate("add_memory_source", payload, actor, command_id,
                            _WRITERS, _run)

    def change_evidence_role(
        self,
        actor: ActorContext,
        command_id: str,
        *,
        memory_id: str,
        source_id: str,
        new_role: str,
        expected_version: int,
        reason: Optional[str] = None,
    ) -> MutationReceipt:
        memory_id = schema.validate_uuid(memory_id, "memory_id")
        source_id = schema.validate_uuid(source_id, "source_id")
        schema.validate_enum(new_role, schema.EVIDENCE_ROLES, "new_role")
        payload = {"memory_id": memory_id, "source_id": source_id,
                   "new_role": new_role, "expected_version": expected_version,
                   "reason": reason}

        def _run(txn: "_Txn") -> None:
            row = self._check_version(txn, memory_id, expected_version)
            bridge = txn.query_one(
                "SELECT * FROM memory_sources WHERE memory_id = ? AND source_id = ?",
                (memory_id, source_id),
            )
            if bridge is None:
                raise NotFoundError(
                    f"memory {memory_id} has no evidence bridge to source {source_id}"
                )
            old_role = bridge["evidence_role"]
            if old_role == new_role:
                raise ConflictError("evidence role is already " + new_role)
            if old_role == "primary" and new_role != "primary":
                self._require_other_primary(txn, memory_id, exclude_bridge=bridge["id"])
            txn.execute(
                "UPDATE memory_sources SET evidence_role = ? WHERE id = ?",
                (new_role, bridge["id"]),
            )
            txn.audit("update_metadata", "memory_source", bridge["id"], reason=reason,
                      before={"evidence_role": old_role},
                      after={"evidence_role": new_role})
            self._bump_memory(txn, memory_id, row, "update_metadata")

        return self._mutate("change_evidence_role", payload, actor, command_id,
                            _OWNER_OR_SYSTEM, _run)

    def remove_memory_source(
        self,
        actor: ActorContext,
        command_id: str,
        *,
        memory_id: str,
        source_id: str,
        expected_version: int,
        reason: str,
    ) -> MutationReceipt:
        memory_id = schema.validate_uuid(memory_id, "memory_id")
        source_id = schema.validate_uuid(source_id, "source_id")
        _require_reason(reason)
        payload = {"memory_id": memory_id, "source_id": source_id,
                   "expected_version": expected_version, "reason": reason}

        def _run(txn: "_Txn") -> None:
            row = self._check_version(txn, memory_id, expected_version)
            bridge = txn.query_one(
                "SELECT * FROM memory_sources WHERE memory_id = ? AND source_id = ?",
                (memory_id, source_id),
            )
            if bridge is None:
                raise NotFoundError(
                    f"memory {memory_id} has no evidence bridge to source {source_id}"
                )
            if bridge["evidence_role"] == "primary":
                self._require_other_primary(txn, memory_id, exclude_bridge=bridge["id"])
            txn.execute("DELETE FROM memory_sources WHERE id = ?", (bridge["id"],))
            txn.audit("hard_delete", "memory_source", bridge["id"], reason=reason,
                      before=_pick(bridge, _BRIDGE_SNAPSHOT_FIELDS))
            self._bump_memory(txn, memory_id, row, "update_metadata")

        return self._mutate("remove_memory_source", payload, actor, command_id,
                            _OWNER_OR_SYSTEM, _run)

    # -- shared memory-row helpers (also used by links and edits) --

    def _validate_memory_fields(self, *, text, memory_type, subject_type, subject_id,
                                attributed_to, scope_type, agent_id, content_mode,
                                epistemic_status, event_status, extraction_confidence,
                                event_at, event_end_at, event_time_precision,
                                valid_from, valid_until, expires_at, metadata) -> dict:
        normalized_text = schema.normalize_text(text)
        if not normalized_text:
            raise ValidationError("memory text must not be empty")
        schema.validate_enum(memory_type, schema.MEMORY_TYPES, "memory_type")
        schema.validate_enum(subject_type, schema.SUBJECT_TYPES, "subject_type")
        schema.validate_slug_identifier(subject_id, "subject_id")
        schema.validate_enum(attributed_to, schema.ATTRIBUTED_TO, "attributed_to")
        schema.validate_enum(scope_type, schema.SCOPE_TYPES, "scope_type")
        schema.validate_enum(content_mode, schema.CONTENT_MODES, "content_mode")
        schema.validate_enum(epistemic_status, schema.EPISTEMIC_STATUSES, "epistemic_status")
        schema.validate_enum(event_status, schema.EVENT_STATUSES, "event_status")
        schema.validate_optional_enum(event_time_precision, schema.EVENT_TIME_PRECISIONS,
                                      "event_time_precision")
        confidence = schema.validate_confidence(extraction_confidence)

        if scope_type == "shared" and agent_id is not None:
            raise ValidationError("shared memories must not carry an agent_id")
        if scope_type == "agent_private":
            schema.validate_identifier(agent_id, "agent_id")

        def _opt_ts(value):
            return None if value is None else schema.normalize_timestamp(value)

        event_at_n = _opt_ts(event_at)
        event_end_n = _opt_ts(event_end_at)
        valid_from_n = _opt_ts(valid_from)
        valid_until_n = _opt_ts(valid_until)
        expires_n = _opt_ts(expires_at)

        if event_at_n and event_end_n and event_end_n < event_at_n:
            raise ValidationError("event_end_at cannot precede event_at")
        if valid_from_n and valid_until_n and valid_until_n < valid_from_n:
            raise ValidationError("valid_until cannot precede valid_from")
        if event_time_precision not in (None, "unknown") and event_at_n is None:
            raise ValidationError(
                "event_time_precision with a concrete precision requires event_at"
            )

        return {
            "text": normalized_text, "memory_type": memory_type,
            "subject_type": subject_type, "subject_id": subject_id,
            "attributed_to": attributed_to, "scope_type": scope_type,
            "agent_id": agent_id, "content_mode": content_mode,
            "epistemic_status": epistemic_status, "event_status": event_status,
            "extraction_confidence": confidence, "event_at": event_at_n,
            "event_end_at": event_end_n, "event_time_precision": event_time_precision,
            "valid_from": valid_from_n, "valid_until": valid_until_n,
            "expires_at": expires_n,
            "metadata_json": schema.validate_metadata_json(metadata),
        }

    def _insert_memory(self, txn: "_Txn", fields: dict) -> str:
        memory_id = schema.validate_uuid(self._uuid(), "memory_id")
        approval_state = ("pending" if fields["memory_type"] == "procedural"
                          else "not_required")
        if fields["expires_at"] is not None and fields["expires_at"] < txn.now:
            raise ValidationError("expires_at cannot precede creation time")
        txn.execute(
            "INSERT INTO memories (id, text, memory_type, content_hash, subject_type, "
            "subject_id, attributed_to, scope_type, agent_id, content_mode, "
            "epistemic_status, event_status, extraction_confidence, event_at, "
            "event_end_at, event_time_precision, valid_from, valid_until, created_at, "
            "updated_at, expires_at, approval_state, approved_by, approved_at, "
            "archived_at, deleted_at, row_version, metadata_json) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, "
            "NULL, NULL, NULL, NULL, 1, ?)",
            (
                memory_id, fields["text"], fields["memory_type"],
                schema.hash_text(fields["text"]), fields["subject_type"],
                fields["subject_id"], fields["attributed_to"], fields["scope_type"],
                fields["agent_id"], fields["content_mode"], fields["epistemic_status"],
                fields["event_status"], fields["extraction_confidence"],
                fields["event_at"], fields["event_end_at"],
                fields["event_time_precision"], fields["valid_from"],
                fields["valid_until"], txn.now, txn.now, fields["expires_at"],
                approval_state, fields["metadata_json"],
            ),
        )
        txn.audit("create", "memory", memory_id,
                  after=self._memory_snapshot_by_id(txn, memory_id),
                  row_version=1)
        return memory_id
