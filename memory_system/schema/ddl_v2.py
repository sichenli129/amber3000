"""Schema version 2 DDL (Stage 4): the derived vector table, and structural
verification for any released version.

Version 2 adds one table, ``memory_embeddings``: one vector per (memory,
embedder). It is derived data, rebuildable only from ``memories.text``, but it
lives in the canonical database so that a permanent deletion removes a
memory's vectors in the same transaction as the memory itself (the foreign
key is RESTRICT, so a deletion path that forgot the vectors fails instead of
leaving them behind). Version 1 tables are unchanged.

Part of the schema facade (`memory_system.schema`), which re-exports every
public name; callers keep using `schema.X`.
"""

from __future__ import annotations

from .ddl import (
    CREATE_INDEX_STATEMENTS_V1,
    EXPECTED_COLUMNS_V1,
    TABLES_V1,
    _ts_check,
)
from .vocabulary import MAX_EMBEDDER_KEY_LENGTH, MAX_EMBEDDING_DIMENSIONS


# content_hash records which text the vector was made from: a vector whose
# hash differs from its memory's current hash is stale and never used.
# The vector is little-endian float32, unit length, 4 bytes per dimension.
_CREATE_MEMORY_EMBEDDINGS = f"""
CREATE TABLE memory_embeddings (
    memory_id     TEXT NOT NULL REFERENCES memories(id) ON DELETE RESTRICT,
    embedder_key  TEXT NOT NULL CHECK (length(embedder_key) BETWEEN 1
                                       AND {MAX_EMBEDDER_KEY_LENGTH}),
    dimensions    INTEGER NOT NULL CHECK (dimensions BETWEEN 1
                                          AND {MAX_EMBEDDING_DIMENSIONS}),
    content_hash  TEXT NOT NULL CHECK (length(content_hash) = 64),
    vector        BLOB NOT NULL CHECK (typeof(vector) = 'blob'
                                       AND length(vector) = 4 * dimensions),
    created_at    TEXT NOT NULL CHECK {_ts_check("created_at")},
    PRIMARY KEY (memory_id, embedder_key)
)
"""

CREATE_TABLE_STATEMENTS_V2_ADDED = {"memory_embeddings": _CREATE_MEMORY_EMBEDDINGS}

CREATE_INDEX_STATEMENTS_V2_ADDED = {
    "idx_memory_embeddings_key":
        "CREATE INDEX idx_memory_embeddings_key ON memory_embeddings "
        "(embedder_key, dimensions)",
}

TABLES_V2 = (*TABLES_V1, "memory_embeddings")
CREATE_INDEX_STATEMENTS_V2 = {**CREATE_INDEX_STATEMENTS_V1,
                              **CREATE_INDEX_STATEMENTS_V2_ADDED}
EXPECTED_COLUMNS_V2 = {
    **EXPECTED_COLUMNS_V1,
    "memory_embeddings": ("memory_id", "embedder_key", "dimensions", "content_hash",
                          "vector", "created_at"),
}

# Structure of every released version: (tables, indexes, columns).
_STRUCTURES = {
    1: (TABLES_V1, CREATE_INDEX_STATEMENTS_V1, EXPECTED_COLUMNS_V1),
    2: (TABLES_V2, CREATE_INDEX_STATEMENTS_V2, EXPECTED_COLUMNS_V2),
}


def verify_structure_v2(conn) -> None:
    """Verify that the connected database matches schema version 2."""
    verify_structure(conn, 2)


def verify_structure(conn, version: int) -> None:
    """Verify that the connected database matches released schema ``version``.

    Raises StorageError on any structural mismatch, including any table the
    version does not define. Does not repair anything.
    """
    from ..errors import StorageError

    if version not in _STRUCTURES:
        raise StorageError(f"no released structure for schema version {version}")
    expected_tables, expected_indexes, expected_columns = _STRUCTURES[version]
    rows = conn.execute(
        "SELECT name, type FROM sqlite_master WHERE type IN ('table', 'index')"
    ).fetchall()
    tables = {name for name, kind in rows if kind == "table" and not name.startswith("sqlite_")}
    indexes = {name for name, kind in rows if kind == "index" and name.startswith("idx_")}

    missing_tables = set(expected_tables) - tables
    if missing_tables:
        raise StorageError(
            f"database is missing required tables: {sorted(missing_tables)}")
    unexpected_tables = tables - set(expected_tables)
    if unexpected_tables:
        raise StorageError(
            f"database contains unexpected tables: {sorted(unexpected_tables)}")
    missing_indexes = set(expected_indexes) - indexes
    if missing_indexes:
        raise StorageError(
            f"database is missing required indexes: {sorted(missing_indexes)}")
    for table, expected in expected_columns.items():
        info = conn.execute(f"PRAGMA table_info({table})").fetchall()
        actual = tuple(row[1] for row in info)
        if set(actual) != set(expected):
            raise StorageError(
                f"table {table!r} columns {sorted(actual)} do not match "
                f"expected {sorted(expected)}")

    metadata_rows = conn.execute(
        "SELECT singleton_key, schema_version FROM database_metadata").fetchall()
    if len(metadata_rows) != 1:
        raise StorageError(
            f"database_metadata must contain exactly one row, found {len(metadata_rows)}")
    integrity = conn.execute("PRAGMA integrity_check").fetchone()
    if integrity is None or integrity[0] != "ok":
        raise StorageError(f"SQLite integrity check failed: {integrity}")
