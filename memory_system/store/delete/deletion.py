"""Owner-only hard deletion and privacy-source erasure (preview first).
"""

from __future__ import annotations

import json

from typing import Optional

from ... import schema
from ...errors import (
    ConflictError,
    NotFoundError,
    ValidationError,
)
from ...models import (
    ActorContext,
    HardDeletePlan,
    MutationReceipt,
    SourceErasurePlan,
)
from ..common import (
    _require_reason,
)
from ..guards import (
    _OWNER_ONLY,
)


class DeletionMixin:
    """Owner-only, preview-then-confirm hard deletion and privacy-source
    erasure, leaving only text-free tombstones.
    """

    def inspect_hard_delete(self, memory_id: str) -> HardDeletePlan:
        """Compute the deletion plan: the target plus its transitive
        derived_from dependents, every bridge/link touching that group, and
        the evidence sources that will survive."""
        conn = self._require_open()
        memory_id = schema.validate_uuid(memory_id, "memory_id")
        self._fetch_memory_row(memory_id)
        group, bridge_ids, link_ids, retained = self._deletion_group(memory_id)
        return HardDeletePlan(
            memory_id=memory_id,
            memory_group=group,
            bridge_ids=bridge_ids,
            link_ids=link_ids,
            retained_source_ids=retained,
            computed_at=self._now(),
            plan_fingerprint=self._group_fingerprint("hard_delete", group,
                                                     bridge_ids, link_ids),
            archived_older_ids=self._older_versions_to_archive(group),
        )

    def hard_delete_memory(
        self,
        actor: ActorContext,
        command_id: str,
        *,
        plan: HardDeletePlan,
        reason: str,
    ) -> MutationReceipt:
        """Irreversibly delete the previewed dependency group.

        The dependency plan is recomputed immediately before commit; any
        change raises ConflictError instead of deleting against stale
        approval. Sources are retained (memory deletion is not source
        erasure); the audit ledger keeps only non-sensitive tombstones.
        """
        if not isinstance(plan, HardDeletePlan):
            raise ValidationError("plan must be a HardDeletePlan from inspect_hard_delete")
        _require_reason(reason)
        payload = {"memory_id": plan.memory_id,
                   "plan_fingerprint": plan.plan_fingerprint, "reason": reason}

        def _run(txn: "_Txn") -> None:
            if txn.query_one("SELECT 1 FROM memories WHERE id = ?",
                             (plan.memory_id,)) is None:
                raise NotFoundError(f"memory {plan.memory_id} does not exist")
            group, bridge_ids, link_ids, _ = self._deletion_group(plan.memory_id)
            current = self._group_fingerprint("hard_delete", group, bridge_ids, link_ids)
            if current != plan.plan_fingerprint:
                raise ConflictError(
                    "dependency plan changed since preview; re-run inspect_hard_delete "
                    "and confirm the new plan"
                )
            self._delete_group(txn, group, bridge_ids, link_ids, reason)

        receipt = self._mutate("hard_delete_memory", payload, actor, command_id,
                               _OWNER_ONLY, _run)
        self._flush_wal_after_erasure()
        return receipt

    def inspect_source_erasure(self, source_id: str) -> SourceErasurePlan:
        """Compute the erasure plan: the source, every memory bridged to it,
        their transitive derived_from dependents, and all bridges/links of
        that memory group."""
        conn = self._require_open()
        source_id = schema.validate_uuid(source_id, "source_id")
        self.get_source(source_id)
        group, bridge_ids, link_ids = self._erasure_group(source_id)
        return SourceErasurePlan(
            source_id=source_id,
            memory_group=group,
            bridge_ids=bridge_ids,
            link_ids=link_ids,
            computed_at=self._now(),
            plan_fingerprint=self._group_fingerprint("erase_source", group,
                                                     bridge_ids, link_ids,
                                                     extra=source_id),
            archived_older_ids=self._older_versions_to_archive(group),
        )

    def erase_source(
        self,
        actor: ActorContext,
        command_id: str,
        *,
        plan: SourceErasurePlan,
        reason: str,
    ) -> MutationReceipt:
        """Privacy erasure: irreversibly remove the original source AND the
        approved dependency closure (all memories bridged to it plus their
        derived dependents, with their bridges and links)."""
        if not isinstance(plan, SourceErasurePlan):
            raise ValidationError("plan must be a SourceErasurePlan from inspect_source_erasure")
        _require_reason(reason)
        payload = {"source_id": plan.source_id,
                   "plan_fingerprint": plan.plan_fingerprint, "reason": reason}

        def _run(txn: "_Txn") -> None:
            if txn.query_one("SELECT 1 FROM sources WHERE id = ?",
                             (plan.source_id,)) is None:
                raise NotFoundError(f"source {plan.source_id} does not exist")
            group, bridge_ids, link_ids = self._erasure_group(plan.source_id)
            current = self._group_fingerprint("erase_source", group, bridge_ids,
                                              link_ids, extra=plan.source_id)
            if current != plan.plan_fingerprint:
                raise ConflictError(
                    "erasure plan changed since preview; re-run inspect_source_erasure "
                    "and confirm the new plan"
                )
            self._delete_group(txn, group, bridge_ids, link_ids, reason,
                               extra_target_ids=(plan.source_id,))
            txn.execute("DELETE FROM sources WHERE id = ?", (plan.source_id,))
            txn.audit("hard_delete", "source", plan.source_id, reason=reason)

        receipt = self._mutate("erase_source", payload, actor, command_id,
                               _OWNER_ONLY, _run)
        self._flush_wal_after_erasure()
        return receipt

    def _derived_dependents(self, memory_id: str) -> list:
        """Transitive closure of memories derived from this one."""
        conn = self._require_open()
        seen, frontier = set(), [memory_id]
        while frontier:
            current = frontier.pop()
            rows = conn.execute(
                "SELECT from_memory_id FROM memory_links "
                "WHERE to_memory_id = ? AND link_type = 'derived_from'",
                (current,),
            ).fetchall()
            for (dependent,) in rows:
                if dependent not in seen:
                    seen.add(dependent)
                    frontier.append(dependent)
        return sorted(seen)

    def _deletion_group(self, memory_id: str):
        """Group for hard deletion: target + derived dependents, plus every
        bridge and link touching the group and the sources that survive."""
        conn = self._require_open()
        group = tuple(sorted({memory_id, *self._derived_dependents(memory_id)}))
        marks = ",".join("?" for _ in group)
        bridges = conn.execute(
            f"SELECT id, source_id FROM memory_sources WHERE memory_id IN ({marks}) "
            "ORDER BY id", group,
        ).fetchall()
        links = conn.execute(
            f"SELECT id FROM memory_links WHERE from_memory_id IN ({marks}) "
            f"OR to_memory_id IN ({marks}) ORDER BY id", (*group, *group),
        ).fetchall()
        bridge_ids = tuple(r[0] for r in bridges)
        retained_sources = tuple(sorted({r[1] for r in bridges}))
        link_ids = tuple(r[0] for r in links)
        return group, bridge_ids, link_ids, retained_sources

    def _erasure_group(self, source_id: str):
        """Group for privacy erasure: memories bridged to the source plus
        their derived dependents, and every bridge/link of that group."""
        conn = self._require_open()
        direct = [r[0] for r in conn.execute(
            "SELECT memory_id FROM memory_sources WHERE source_id = ?", (source_id,),
        ).fetchall()]
        members = set(direct)
        for mid in direct:
            members.update(self._derived_dependents(mid))
        group = tuple(sorted(members))
        if not group:
            return (), (), ()
        marks = ",".join("?" for _ in group)
        bridge_ids = tuple(r[0] for r in conn.execute(
            f"SELECT id FROM memory_sources WHERE memory_id IN ({marks}) ORDER BY id",
            group,
        ).fetchall())
        link_ids = tuple(r[0] for r in conn.execute(
            f"SELECT id FROM memory_links WHERE from_memory_id IN ({marks}) "
            f"OR to_memory_id IN ({marks}) ORDER BY id", (*group, *group),
        ).fetchall())
        return group, bridge_ids, link_ids

    def _group_fingerprint(self, kind: str, group, bridge_ids, link_ids,
                           extra: Optional[str] = None) -> str:
        """Fingerprint of the exact dependency state a preview approved.

        Includes row versions so ANY change to a group member invalidates
        the stale plan.
        """
        conn = self._require_open()
        versions = {}
        for mid in group:
            row = conn.execute(
                "SELECT row_version FROM memories WHERE id = ?", (mid,)
            ).fetchone()
            versions[mid] = None if row is None else row[0]
        return schema.hash_text(schema.canonical_json({
            "kind": kind, "extra": extra, "memory_versions": versions,
            "bridge_ids": sorted(bridge_ids), "link_ids": sorted(link_ids),
            "archived_older_ids": list(self._older_versions_to_archive(group)),
        }))

    def _older_versions_to_archive(self, group) -> tuple:
        """Memories outside the group that only the group supersedes and
        that are not current now.

        Deleting their superseding memory would silently make them current
        again (the Stage 0 contract forbids that), so they are archived in the
        same transaction. Already archived/deleted ones, ones still superseded
        by a surviving memory, and ones that are already current (their
        replacement in the group was rejected, withdrawn or expired; review
        R1) are left alone.
        """
        if not group:
            return ()
        conn = self._require_open()
        marks = ",".join("?" for _ in group)
        current, current_params = self._current_sql()
        rows = conn.execute(
            f"SELECT DISTINCT l.to_memory_id FROM memory_links l "
            f"JOIN memories ON memories.id = l.to_memory_id "
            f"WHERE l.link_type = 'supersedes' AND l.from_memory_id IN ({marks}) "
            f"AND l.to_memory_id NOT IN ({marks}) "
            f"AND memories.archived_at IS NULL AND memories.deleted_at IS NULL "
            f"AND NOT EXISTS (SELECT 1 FROM memory_links s WHERE "
            f"s.link_type = 'supersedes' AND s.to_memory_id = l.to_memory_id "
            f"AND s.from_memory_id NOT IN ({marks})) "
            f"AND NOT {current} "
            f"ORDER BY l.to_memory_id",
            (*group, *group, *group, *current_params),
        ).fetchall()
        return tuple(r[0] for r in rows)

    def _delete_group(self, txn: "_Txn", group, bridge_ids, link_ids,
                      reason: str, *, extra_target_ids=()) -> None:
        """Delete requests, links, bridges, then memory rows; tombstone-only audit.

        First blanks the reason of every earlier operation about these records
        (the one deliberate exception to append-only), so no reason text that
        might quote deleted content survives. Tombstones written now keep the
        owner's deletion reason.
        """
        request_ids = [r[0] for memory_id in group for r in txn.conn.execute(
            "SELECT id FROM deletion_requests WHERE target_memory_id = ?", (memory_id,))]
        blanked = self._blank_earlier_reasons(
            txn, [*group, *bridge_ids, *link_ids, *request_ids, *extra_target_ids],
            referenced_memory_ids=group)
        redacted = self._redact_earlier_hashes(
            txn, [*group, *(extra_target_ids or ())])
        for older_id in self._older_versions_to_archive(group):
            row = txn.query_one("SELECT row_version FROM memories WHERE id = ?",
                                (older_id,))
            txn.execute(
                "UPDATE memories SET archived_at = ?, updated_at = ?, "
                "row_version = row_version + 1 WHERE id = ?",
                (txn.now, txn.now, older_id))
            txn.audit("archive", "memory", older_id,
                      before={"archived_at": None},
                      after={"archived_at": txn.now, "row_version": row[0] + 1},
                      metadata={"cause": "superseding_memory_hard_deleted"},
                      row_version=row[0] + 1)
        for memory_id in group:
            for (request_id,) in txn.conn.execute(
                "SELECT id FROM deletion_requests WHERE target_memory_id = ? "
                "ORDER BY created_at, id", (memory_id,),
            ).fetchall():
                txn.execute("DELETE FROM deletion_requests WHERE id = ?", (request_id,))
                txn.audit("hard_delete", "deletion_request", request_id, reason=reason)
        for link_id in link_ids:
            txn.execute("DELETE FROM memory_links WHERE id = ?", (link_id,))
        for bridge_id in bridge_ids:
            txn.execute("DELETE FROM memory_sources WHERE id = ?", (bridge_id,))
        # Derived vectors go in the same transaction (Stage 4, review M2).
        self._purge_embeddings(txn, group)
        for memory_id in group:
            txn.execute("DELETE FROM memories WHERE id = ?", (memory_id,))
            # Non-sensitive tombstone: ids/actor/time/reason only, never text.
            txn.audit("hard_delete", "memory", memory_id, reason=reason,
                      metadata={"bridges_removed": len(bridge_ids),
                                "links_removed": len(link_ids),
                                "group_size": len(group),
                                "reasons_blanked": blanked,
                                "fingerprints_redacted": redacted})

    def _redact_earlier_hashes(self, txn: "_Txn", deleted_ids) -> int:
        """Drop hashes, identifiers and fingerprints that could reveal deleted text.

        Earlier operations targeting the deleted records lose ``content_hash``,
        ``subject_id``, ``conversation_id`` and ``source_reference`` from their
        snapshots, and every transaction that touched them gets the
        constant REDACTED_FINGERPRINT (on all its rows, so one transaction
        keeps one fingerprint). Rows of the current transaction are untouched.
        Returns the number of rows whose fingerprint was redacted.
        """
        deleted_ids = list(dict.fromkeys(deleted_ids))
        if not deleted_ids:
            return 0
        marks = ",".join("?" for _ in deleted_ids)
        for op_id, before, after in txn.conn.execute(
                f"SELECT id, before_json, after_json FROM operations "
                f"WHERE transaction_id != ? AND target_id IN ({marks})",
                (txn.transaction_id, *deleted_ids)).fetchall():
            txn.execute("UPDATE operations SET before_json = ?, after_json = ? "
                        "WHERE id = ?",
                        (_redacted_snapshot(before), _redacted_snapshot(after), op_id))
        transactions = [r[0] for r in txn.conn.execute(
            f"SELECT DISTINCT transaction_id FROM operations "
            f"WHERE transaction_id != ? AND target_id IN ({marks})",
            (txn.transaction_id, *deleted_ids)).fetchall()]
        redacted = 0
        for transaction_id in transactions:
            redacted += txn.conn.execute(
                "UPDATE operations SET command_fingerprint = ? "
                "WHERE transaction_id = ? AND command_fingerprint != ?",
                (schema.REDACTED_FINGERPRINT, transaction_id,
                 schema.REDACTED_FINGERPRINT)).rowcount
        return redacted

    def _blank_earlier_reasons(self, txn: "_Txn", target_ids, *,
                               referenced_memory_ids=()) -> int:
        """NULL the reason of earlier operations that target these ids or whose
        snapshots reference the deleted memories. Rows of the current
        transaction (the deletion itself) are left alone. Returns the count."""
        blanked = 0
        for target_id in dict.fromkeys(target_ids):
            blanked += txn.conn.execute(
                "UPDATE operations SET reason = NULL WHERE reason IS NOT NULL "
                "AND transaction_id != ? AND target_id = ?",
                (txn.transaction_id, target_id)).rowcount
        for memory_id in referenced_memory_ids:
            pattern = f"%{memory_id}%"  # UUIDs contain no LIKE wildcards
            blanked += txn.conn.execute(
                "UPDATE operations SET reason = NULL WHERE reason IS NOT NULL "
                "AND transaction_id != ? AND (before_json LIKE ? OR after_json LIKE ? "
                "OR metadata_json LIKE ?)",
                (txn.transaction_id, pattern, pattern, pattern)).rowcount
        return blanked


# Snapshot keys that could carry or confirm private text of a deleted record:
# the content hash (guessable, M3) and identifier fields an agent can choose (R1).
_REDACTED_SNAPSHOT_KEYS = ("content_hash", "subject_id", "conversation_id",
                           "source_reference")


def _redacted_snapshot(blob):
    """Canonical JSON snapshot without its redacted keys (None stays None)."""
    if not blob:
        return blob
    data = json.loads(blob)
    for key in _REDACTED_SNAPSHOT_KEYS:
        data.pop(key, None)
    return schema.canonical_json(data)
