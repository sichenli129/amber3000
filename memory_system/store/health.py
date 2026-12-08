"""Deep, read-only health check of the whole database.
"""

from __future__ import annotations

import json
from typing import Optional

from .. import schema
from ..errors import (
    StorageError,
)
from ..models import (
    HealthReport,
)


class HealthMixin:
    """The deep, read-only check-up (verify_invariants).
    """

    def verify_invariants(self) -> HealthReport:
        """Deep, read-only check-up of the whole database.

        Runs SQLite's own integrity and foreign-key checks, then the store's
        cross-row rules: one metadata row, primary evidence on every memory,
        no supersedes/derived_from cycles, one fingerprint per audit
        transaction, text-free audit snapshots, consistent deletion
        requests, and vectors that match their memory's current text.
        Never modifies anything; problems carry ids only.
        """
        conn = self._require_open()
        problems = []
        try:
            schema.verify_current_structure(conn)
        except StorageError as exc:
            return HealthReport(ok=False, problems=(f"structure: {exc}",), counts=())

        integrity = [row[0] for row in conn.execute("PRAGMA integrity_check")]
        if integrity != ["ok"]:
            problems.append("integrity_check: " + "; ".join(integrity[:5]))
        fk_violations = conn.execute("PRAGMA foreign_key_check").fetchall()
        if fk_violations:
            problems.append(f"foreign_key_check: {len(fk_violations)} violation(s)")

        meta_rows = conn.execute("SELECT count(*) FROM database_metadata").fetchone()[0]
        if meta_rows != 1:
            problems.append(f"database_metadata has {meta_rows} rows (expected 1)")

        no_primary = [r[0] for r in conn.execute(
            "SELECT id FROM memories m WHERE NOT EXISTS (SELECT 1 FROM memory_sources "
            "ms WHERE ms.memory_id = m.id AND ms.evidence_role = 'primary') "
            "ORDER BY id LIMIT 5")]
        if no_primary:
            problems.append("memories without primary evidence: " + ", ".join(no_primary))

        for link_type in schema.ACYCLIC_LINK_TYPES:
            cycle = _find_cycle(conn.execute(
                "SELECT from_memory_id, to_memory_id FROM memory_links WHERE link_type = ?",
                (link_type,)).fetchall())
            if cycle:
                problems.append(f"{link_type} cycle through memory {cycle}")

        mixed = [r[0] for r in conn.execute(
            "SELECT transaction_id FROM operations GROUP BY transaction_id "
            "HAVING count(DISTINCT command_fingerprint) > 1 LIMIT 5")]
        if mixed:
            problems.append("audit transactions with mixed fingerprints: " + ", ".join(mixed))

        leaky = []
        for op_id, before, after in conn.execute(
                "SELECT id, before_json, after_json FROM operations ORDER BY rowid"):
            for blob in (before, after):
                if blob and _AUDIT_TEXT_KEYS & set(json.loads(blob)):
                    leaky.append(op_id)
                    break
        if leaky:
            problems.append("audit snapshots containing text fields: " + ", ".join(leaky[:5]))

        surviving = _reasons_surviving_deletion(conn)
        if surviving:
            problems.append("reason text survives for permanently deleted records: "
                            + ", ".join(surviving[:5]))

        hashes, identifiers = _hashes_surviving_deletion(conn)
        if hashes:
            problems.append("content hash survives for permanently deleted records: "
                            + ", ".join(hashes[:5]))
        if identifiers:
            problems.append("identifier survives for permanently deleted records: "
                            + ", ".join(identifiers[:5]))

        stale_pending = [r[0] for r in conn.execute(
            "SELECT r.id FROM deletion_requests r JOIN memories m "
            "ON m.id = r.target_memory_id WHERE r.status = 'pending' "
            "AND r.action = 'soft_delete' AND m.deleted_at IS NOT NULL LIMIT 5")]
        if stale_pending:
            problems.append("pending soft_delete requests for already deleted memories: "
                            + ", ".join(stale_pending))

        # A vector must describe its memory's current text (a correction
        # deletes the old vectors in the same transaction).
        stale_vectors = [r[0] for r in conn.execute(
            "SELECT e.memory_id FROM memory_embeddings e JOIN memories m "
            "ON m.id = e.memory_id WHERE e.content_hash != m.content_hash LIMIT 5")]
        if stale_vectors:
            problems.append("vectors made from outdated text: " + ", ".join(stale_vectors))

        counts = tuple(
            (name, conn.execute(sql).fetchone()[0]) for name, sql in (
                ("memories", "SELECT count(*) FROM memories"),
                ("sources", "SELECT count(*) FROM sources"),
                ("operations", "SELECT count(*) FROM operations"),
                ("vectors", "SELECT count(*) FROM memory_embeddings"),
                ("pending_deletion_requests",
                 "SELECT count(*) FROM deletion_requests WHERE status = 'pending'"),
            )
        )
        return HealthReport(ok=not problems, problems=tuple(problems), counts=counts)

    def find_identifier_rule_violations(self) -> tuple:
        """Read-only pre-upgrade check: ``(table, id, field)`` for every stored
        subject_id / conversation_id that is not a short slug and every
        source_reference longer than the limit. Reports ids only, never the
        offending text, and changes nothing."""
        return _rule_violations(self._require_open())


# Keys that would mean private text leaked into an audit snapshot.
_AUDIT_TEXT_KEYS = frozenset({"text", "content", "reason", "metadata_json"})


def _find_cycle(edges) -> Optional[str]:
    """Return a memory id on a directed cycle, or None (iterative DFS)."""
    graph = {}
    for src, dst in edges:
        graph.setdefault(src, []).append(dst)
    WHITE, GREY, BLACK = 0, 1, 2
    color = {}
    for start in sorted(graph):
        if color.get(start, WHITE) != WHITE:
            continue
        stack = [(start, iter(graph.get(start, ())))]
        color[start] = GREY
        while stack:
            node, children = stack[-1]
            advanced = False
            for child in children:
                state = color.get(child, WHITE)
                if state == GREY:
                    return child
                if state == WHITE:
                    color[child] = GREY
                    stack.append((child, iter(graph.get(child, ()))))
                    advanced = True
                    break
            if not advanced:
                color[node] = BLACK
                stack.pop()
    return None


def _rule_violations(conn) -> tuple:
    """(table, id, field) for stored values the identifier rules would reject."""
    found = []
    for table, columns in (("sources", ("conversation_id", "source_reference")),
                           ("memories", ("subject_id",))):
        for row in conn.execute(f"SELECT id, {', '.join(columns)} FROM {table} "
                                "ORDER BY id"):
            for field, value in zip(columns, row[1:]):
                if value is None:
                    continue
                if field == "source_reference":
                    bad = len(value) > schema.MAX_SOURCE_REFERENCE_LENGTH
                else:
                    bad = not schema.is_slug_identifier(value)
                if bad:
                    found.append((table, row[0], field))
    return tuple(found)


_EXISTENCE_TABLES = {"memory": "memories", "source": "sources",
                     "deletion_request": "deletion_requests"}
_MEMORY_REFERENCE_KEYS = ("memory_id", "from_memory_id", "to_memory_id",
                          "target_memory_id", "superseded_by")


def _reasons_surviving_deletion(conn) -> list:
    """Operation ids that still carry a reason about a hard-deleted record.

    A reason is allowed to survive only on the deletion transaction itself
    (its tombstones carry the owner's deletion reason).
    """
    existing_memories = {r[0] for r in conn.execute("SELECT id FROM memories")}
    found = []
    for op_id, target_type, target_id, before, after, metadata in conn.execute(
            "SELECT o.id, o.target_type, o.target_id, o.before_json, o.after_json, "
            "o.metadata_json FROM operations o WHERE o.reason IS NOT NULL "
            "AND NOT EXISTS (SELECT 1 FROM operations t WHERE "
            "t.transaction_id = o.transaction_id AND t.action_type = 'hard_delete') "
            "ORDER BY o.rowid"):
        table = _EXISTENCE_TABLES.get(target_type)
        if table and conn.execute(f"SELECT 1 FROM {table} WHERE id = ?",
                                  (target_id,)).fetchone() is None:
            found.append(op_id)
            continue
        for blob in (before, after, metadata):
            data = json.loads(blob) if blob else {}
            if any(isinstance(data.get(k), str) and data[k] not in existing_memories
                   for k in _MEMORY_REFERENCE_KEYS):
                found.append(op_id)
                break
    return found


_IDENTIFIER_KEYS = ("subject_id", "conversation_id", "source_reference")


def _hashes_surviving_deletion(conn):
    """Operation ids about a hard-deleted memory/source that still carry
    (a) a content_hash or an unredacted fingerprint, or (b) an identifier
    field, outside the deletion transaction itself."""
    found, identifiers = [], []
    for op_id, target_type, target_id, fingerprint, before, after in conn.execute(
            "SELECT o.id, o.target_type, o.target_id, o.command_fingerprint, "
            "o.before_json, o.after_json FROM operations o "
            "WHERE o.target_type IN ('memory', 'source') "
            "AND NOT EXISTS (SELECT 1 FROM operations t WHERE "
            "t.transaction_id = o.transaction_id AND t.action_type = 'hard_delete') "
            "ORDER BY o.rowid"):
        table = _EXISTENCE_TABLES[target_type]
        if conn.execute(f"SELECT 1 FROM {table} WHERE id = ?", (target_id,)).fetchone():
            continue
        snapshots = [json.loads(blob) for blob in (before, after) if blob]
        if any("content_hash" in s for s in snapshots) or \
                fingerprint != schema.REDACTED_FINGERPRINT:
            found.append(op_id)
        if any(key in s for s in snapshots for key in _IDENTIFIER_KEYS):
            identifiers.append(op_id)
    return found, identifiers
