"""Schema version 1 DDL: tables, indexes, expected columns, connection settings,
and structural verification.

Part of the schema facade (`memory_system.schema`), which re-exports every
public name; callers keep using `schema.X`.
"""

from __future__ import annotations

from .vocabulary import (
    ACTION_TYPES,
    ACTOR_TYPES,
    APPROVAL_STATES,
    ATTRIBUTED_TO,
    CONTENT_MODES,
    DELETION_REQUEST_ACTIONS,
    DELETION_REQUEST_STATUSES,
    EPISTEMIC_STATUSES,
    EVENT_STATUSES,
    EVENT_TIME_PRECISIONS,
    EVIDENCE_ROLES,
    LINK_TYPES,
    MAX_CHANNEL_LENGTH,
    MAX_REQUEST_REASON_LENGTH,
    MEMORY_TYPES,
    SCOPE_TYPES,
    SOURCE_TYPES,
    SPEAKER_ROLES,
    SUBJECT_TYPES,
    TARGET_TYPES,
)
from .validators import (
    TIMESTAMP_GLOB,
)


# ---------------------------------------------------------------------------
# Schema version 1 DDL
# ---------------------------------------------------------------------------

def _in_clause(values: tuple) -> str:
    return ", ".join(f"'{v}'" for v in values)


def _ts_check(column: str, *, optional: bool = False) -> str:
    check = f"{column} GLOB '{TIMESTAMP_GLOB}'"
    if optional:
        return f"({column} IS NULL OR {check})"
    return f"({check})"


TABLES_V1 = ("database_metadata", "sources", "memories", "memory_sources",
             "memory_links", "operations", "deletion_requests")

_CREATE_DATABASE_METADATA = f"""
CREATE TABLE database_metadata (
    singleton_key   INTEGER PRIMARY KEY CHECK (singleton_key = 1),
    database_id     TEXT NOT NULL,
    schema_version  INTEGER NOT NULL CHECK (schema_version >= 1),
    created_at      TEXT NOT NULL CHECK {_ts_check("created_at")},
    updated_at      TEXT NOT NULL CHECK {_ts_check("updated_at")}
)
"""

_CREATE_SOURCES = f"""
CREATE TABLE sources (
    id               TEXT PRIMARY KEY,
    source_type      TEXT NOT NULL CHECK (source_type IN ({_in_clause(SOURCE_TYPES)})),
    channel          TEXT CHECK (channel IS NULL OR (
                         length(channel) BETWEEN 1 AND {MAX_CHANNEL_LENGTH}
                         AND substr(channel, 1, 1) GLOB '[a-z0-9]'
                         AND channel NOT GLOB '*[^a-z0-9_.-]*')),
    agent_id         TEXT,
    conversation_id  TEXT,
    speaker_role     TEXT NOT NULL CHECK (speaker_role IN ({_in_clause(SPEAKER_ROLES)})),
    occurred_at      TEXT CHECK {_ts_check("occurred_at", optional=True)},
    ingested_at      TEXT NOT NULL CHECK {_ts_check("ingested_at")},
    content          TEXT NOT NULL CHECK (length(content) > 0),
    content_hash     TEXT NOT NULL CHECK (length(content_hash) = 64),
    source_reference TEXT,
    metadata_json    TEXT NOT NULL DEFAULT '{{}}'
)
"""

_CREATE_MEMORIES = f"""
CREATE TABLE memories (
    id                     TEXT PRIMARY KEY,
    text                   TEXT NOT NULL CHECK (length(text) > 0),
    memory_type            TEXT NOT NULL CHECK (memory_type IN ({_in_clause(MEMORY_TYPES)})),
    content_hash           TEXT NOT NULL CHECK (length(content_hash) = 64),
    subject_type           TEXT NOT NULL CHECK (subject_type IN ({_in_clause(SUBJECT_TYPES)})),
    subject_id             TEXT NOT NULL CHECK (length(subject_id) > 0),
    attributed_to          TEXT NOT NULL CHECK (attributed_to IN ({_in_clause(ATTRIBUTED_TO)})),
    scope_type             TEXT NOT NULL CHECK (scope_type IN ({_in_clause(SCOPE_TYPES)})),
    agent_id               TEXT,
    content_mode           TEXT NOT NULL CHECK (content_mode IN ({_in_clause(CONTENT_MODES)})),
    epistemic_status       TEXT NOT NULL CHECK (epistemic_status IN ({_in_clause(EPISTEMIC_STATUSES)})),
    event_status           TEXT NOT NULL CHECK (event_status IN ({_in_clause(EVENT_STATUSES)})),
    extraction_confidence  REAL CHECK (extraction_confidence IS NULL
                                       OR (extraction_confidence >= 0.0 AND extraction_confidence <= 1.0)),
    event_at               TEXT CHECK {_ts_check("event_at", optional=True)},
    event_end_at           TEXT CHECK {_ts_check("event_end_at", optional=True)},
    event_time_precision   TEXT CHECK (event_time_precision IS NULL
                                       OR event_time_precision IN ({_in_clause(EVENT_TIME_PRECISIONS)})),
    valid_from             TEXT CHECK {_ts_check("valid_from", optional=True)},
    valid_until            TEXT CHECK {_ts_check("valid_until", optional=True)},
    created_at             TEXT NOT NULL CHECK {_ts_check("created_at")},
    updated_at             TEXT NOT NULL CHECK {_ts_check("updated_at")},
    expires_at             TEXT CHECK {_ts_check("expires_at", optional=True)},
    approval_state         TEXT NOT NULL CHECK (approval_state IN ({_in_clause(APPROVAL_STATES)})),
    approved_by            TEXT,
    approved_at            TEXT CHECK {_ts_check("approved_at", optional=True)},
    archived_at            TEXT CHECK {_ts_check("archived_at", optional=True)},
    deleted_at             TEXT CHECK {_ts_check("deleted_at", optional=True)},
    row_version            INTEGER NOT NULL CHECK (row_version >= 1),
    metadata_json          TEXT NOT NULL DEFAULT '{{}}',

    CHECK ((scope_type = 'shared' AND agent_id IS NULL)
        OR (scope_type = 'agent_private' AND agent_id IS NOT NULL)),
    CHECK ((approval_state = 'approved' AND approved_by IS NOT NULL AND approved_at IS NOT NULL)
        OR (approval_state != 'approved' AND approved_by IS NULL AND approved_at IS NULL)),
    CHECK (event_at IS NULL OR event_end_at IS NULL OR event_end_at >= event_at),
    CHECK (valid_from IS NULL OR valid_until IS NULL OR valid_until >= valid_from),
    CHECK (expires_at IS NULL OR expires_at >= created_at),
    CHECK (updated_at >= created_at)
)
"""

_CREATE_MEMORY_SOURCES = f"""
CREATE TABLE memory_sources (
    id             TEXT PRIMARY KEY,
    memory_id      TEXT NOT NULL REFERENCES memories(id) ON DELETE RESTRICT,
    source_id      TEXT NOT NULL REFERENCES sources(id) ON DELETE RESTRICT,
    evidence_role  TEXT NOT NULL CHECK (evidence_role IN ({_in_clause(EVIDENCE_ROLES)})),
    created_at     TEXT NOT NULL CHECK {_ts_check("created_at")},
    UNIQUE (memory_id, source_id)
)
"""

_CREATE_MEMORY_LINKS = f"""
CREATE TABLE memory_links (
    id              TEXT PRIMARY KEY,
    from_memory_id  TEXT NOT NULL REFERENCES memories(id) ON DELETE RESTRICT,
    to_memory_id    TEXT NOT NULL REFERENCES memories(id) ON DELETE RESTRICT,
    link_type       TEXT NOT NULL CHECK (link_type IN ({_in_clause(LINK_TYPES)})),
    created_at      TEXT NOT NULL CHECK {_ts_check("created_at")},
    UNIQUE (from_memory_id, to_memory_id, link_type),
    CHECK (from_memory_id != to_memory_id),
    CHECK (link_type != 'contradicts' OR from_memory_id < to_memory_id)
)
"""

_CREATE_OPERATIONS = f"""
CREATE TABLE operations (
    id                   TEXT PRIMARY KEY,
    transaction_id       TEXT NOT NULL,
    command_fingerprint  TEXT NOT NULL CHECK (length(command_fingerprint) = 64),
    actor_type           TEXT NOT NULL CHECK (actor_type IN ({_in_clause(ACTOR_TYPES)})),
    actor_id             TEXT NOT NULL CHECK (length(actor_id) > 0),
    action_type          TEXT NOT NULL CHECK (action_type IN ({_in_clause(ACTION_TYPES)})),
    target_type          TEXT NOT NULL CHECK (target_type IN ({_in_clause(TARGET_TYPES)})),
    target_id            TEXT NOT NULL CHECK (length(target_id) > 0),
    occurred_at          TEXT NOT NULL CHECK {_ts_check("occurred_at")},
    reason               TEXT,
    before_json          TEXT,
    after_json           TEXT,
    metadata_json        TEXT NOT NULL DEFAULT '{{}}'
)
"""

# The one mutable inbox table: status moves pending -> approved/rejected/
# stale/withdrawn. Every transition is audited in operations (without text).
# Hard deletion of the target memory deletes its request rows explicitly
# (FK RESTRICT guarantees the cleanup happened), so no reason text survives.
_CREATE_DELETION_REQUESTS = f"""
CREATE TABLE deletion_requests (
    id                  TEXT PRIMARY KEY,
    action              TEXT NOT NULL CHECK (action IN ({_in_clause(DELETION_REQUEST_ACTIONS)})),
    target_memory_id    TEXT NOT NULL REFERENCES memories(id) ON DELETE RESTRICT,
    target_row_version  INTEGER NOT NULL CHECK (target_row_version >= 1),
    requested_by_type   TEXT NOT NULL CHECK (requested_by_type IN ({_in_clause(ACTOR_TYPES)})),
    requested_by_id     TEXT NOT NULL CHECK (length(requested_by_id) > 0),
    reason              TEXT CHECK (reason IS NULL OR length(reason) <= {MAX_REQUEST_REASON_LENGTH}),
    status              TEXT NOT NULL CHECK (status IN ({_in_clause(DELETION_REQUEST_STATUSES)})),
    created_at          TEXT NOT NULL CHECK {_ts_check("created_at")},
    resolved_at         TEXT CHECK {_ts_check("resolved_at", optional=True)},
    resolved_by         TEXT,
    CHECK ((status = 'pending' AND resolved_at IS NULL AND resolved_by IS NULL)
        OR (status != 'pending' AND resolved_at IS NOT NULL AND resolved_by IS NOT NULL))
)
"""

CREATE_TABLE_STATEMENTS_V1 = {
    "database_metadata": _CREATE_DATABASE_METADATA,
    "sources": _CREATE_SOURCES,
    "memories": _CREATE_MEMORIES,
    "memory_sources": _CREATE_MEMORY_SOURCES,
    "memory_links": _CREATE_MEMORY_LINKS,
    "operations": _CREATE_OPERATIONS,
    "deletion_requests": _CREATE_DELETION_REQUESTS,
}

# Ordinary structured indexes only. No FTS, embedding, vector, or graph index
# exists in schema version 1.
CREATE_INDEX_STATEMENTS_V1 = {
    "idx_sources_content_hash":
        "CREATE INDEX idx_sources_content_hash ON sources (content_hash)",
    "idx_sources_conversation":
        "CREATE INDEX idx_sources_conversation ON sources (conversation_id)",
    "idx_sources_ingested_at":
        "CREATE INDEX idx_sources_ingested_at ON sources (ingested_at)",
    "idx_memories_content_hash":
        "CREATE INDEX idx_memories_content_hash ON memories (content_hash)",
    "idx_memories_subject":
        "CREATE INDEX idx_memories_subject ON memories (subject_type, subject_id)",
    "idx_memories_scope":
        "CREATE INDEX idx_memories_scope ON memories (scope_type, agent_id)",
    "idx_memories_created_at":
        "CREATE INDEX idx_memories_created_at ON memories (created_at)",
    "idx_memories_event_at":
        "CREATE INDEX idx_memories_event_at ON memories (event_at)",
    "idx_memories_lifecycle":
        "CREATE INDEX idx_memories_lifecycle ON memories (deleted_at, archived_at)",
    "idx_memory_sources_source":
        "CREATE INDEX idx_memory_sources_source ON memory_sources (source_id)",
    "idx_memory_links_to":
        "CREATE INDEX idx_memory_links_to ON memory_links (to_memory_id, link_type)",
    "idx_operations_transaction":
        "CREATE INDEX idx_operations_transaction ON operations (transaction_id)",
    "idx_operations_target":
        "CREATE INDEX idx_operations_target ON operations (target_type, target_id)",
    "idx_operations_occurred_at":
        "CREATE INDEX idx_operations_occurred_at ON operations (occurred_at)",
    # At most one pending request per (memory, action); also serves the
    # hide-while-pending lookup.
    "idx_deletion_requests_pending":
        "CREATE UNIQUE INDEX idx_deletion_requests_pending ON deletion_requests "
        "(target_memory_id, action) WHERE status = 'pending'",
    "idx_deletion_requests_requester":
        "CREATE INDEX idx_deletion_requests_requester ON deletion_requests "
        "(requested_by_id, status)",
}

# Expected column names per table, used by structural verification.
EXPECTED_COLUMNS_V1 = {
    "database_metadata": (
        "singleton_key", "database_id", "schema_version", "created_at", "updated_at",
    ),
    "sources": (
        "id", "source_type", "channel", "agent_id", "conversation_id", "speaker_role",
        "occurred_at", "ingested_at", "content", "content_hash", "source_reference",
        "metadata_json",
    ),
    "memories": (
        "id", "text", "memory_type", "content_hash", "subject_type", "subject_id",
        "attributed_to", "scope_type", "agent_id", "content_mode", "epistemic_status",
        "event_status", "extraction_confidence", "event_at", "event_end_at",
        "event_time_precision", "valid_from", "valid_until", "created_at", "updated_at",
        "expires_at", "approval_state", "approved_by", "approved_at", "archived_at",
        "deleted_at", "row_version", "metadata_json",
    ),
    "memory_sources": ("id", "memory_id", "source_id", "evidence_role", "created_at"),
    "memory_links": ("id", "from_memory_id", "to_memory_id", "link_type", "created_at"),
    "operations": (
        "id", "transaction_id", "command_fingerprint", "actor_type", "actor_id",
        "action_type", "target_type", "target_id", "occurred_at", "reason",
        "before_json", "after_json", "metadata_json",
    ),
    "deletion_requests": (
        "id", "action", "target_memory_id", "target_row_version", "requested_by_type",
        "requested_by_id", "reason", "status", "created_at", "resolved_at",
        "resolved_by",
    ),
}


def apply_connection_settings(conn) -> None:
    """Approved per-connection SQLite settings.

    Foreign keys are OFF by default in SQLite and must be enabled on EVERY
    connection. WAL allows readers during one writer; the bounded busy
    timeout waits briefly for a lock instead of failing instantly.
    secure_delete overwrites freed pages with zeros, so hard-deleted text does
    not linger in the database file's free space.
    """
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA secure_delete = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA busy_timeout = 5000")


def verify_structure_v1(conn) -> None:
    """Verify that the connected database matches schema version 1.

    Raises StorageError on any structural mismatch. Does not repair anything.
    """
    from ..errors import StorageError

    rows = conn.execute(
        "SELECT name, type FROM sqlite_master WHERE type IN ('table', 'index')"
    ).fetchall()
    tables = {name for name, kind in rows if kind == "table" and not name.startswith("sqlite_")}
    indexes = {name for name, kind in rows if kind == "index" and name.startswith("idx_")}

    missing_tables = set(TABLES_V1) - tables
    if missing_tables:
        raise StorageError(
            f"database is missing required tables: {sorted(missing_tables)}"
        )
    unexpected_tables = tables - set(TABLES_V1)
    if unexpected_tables:
        raise StorageError(
            f"database contains unexpected tables: {sorted(unexpected_tables)}"
        )

    missing_indexes = set(CREATE_INDEX_STATEMENTS_V1) - indexes
    if missing_indexes:
        raise StorageError(
            f"database is missing required indexes: {sorted(missing_indexes)}"
        )

    for table, expected in EXPECTED_COLUMNS_V1.items():
        info = conn.execute(f"PRAGMA table_info({table})").fetchall()
        actual = tuple(row[1] for row in info)
        if set(actual) != set(expected):
            raise StorageError(
                f"table {table!r} columns {sorted(actual)} do not match "
                f"expected {sorted(expected)}"
            )

    metadata_rows = conn.execute(
        "SELECT singleton_key, schema_version FROM database_metadata"
    ).fetchall()
    if len(metadata_rows) != 1:
        raise StorageError(
            f"database_metadata must contain exactly one row, found {len(metadata_rows)}"
        )

    integrity = conn.execute("PRAGMA integrity_check").fetchone()
    if integrity is None or integrity[0] != "ok":
        raise StorageError(f"SQLite integrity check failed: {integrity}")
