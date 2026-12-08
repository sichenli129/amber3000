"""Reviewed, deterministic schema migrations.

Released migrations are immutable historical upgrade recipes: migration 0 -> 1
below must never be edited to change history. Future schema changes are added
as new ordered migrations (1 -> 2, 2 -> 3, ...).

Database version 0 means "no initialized Memory v2 schema". Migration 0 -> 1
atomically constructs the seven approved tables, constraints, ordinary indexes,
the singleton metadata row, and a sanitized migration audit operation. Any
failure rolls back the whole unit; there is no accepted partial version.
"""

from __future__ import annotations

import os
import sqlite3
from datetime import datetime, timezone
from typing import Callable, Optional, Tuple

from .. import schema
from .backup import BackupInfo, backup_database
from ..errors import SchemaVersionError, StorageError
from ..models import DatabaseInfo
from ..schema.upgrade_steps import UPGRADE_STEPS

# Ordered upgrade steps: UPGRADE_STEPS[n] upgrades version n to n + 1 (the
# released steps live in upgrade_steps.py). Version 0 -> 1 is initialization,
# not an upgrade. A new database is built by 0 -> 1 followed by every step, so
# a fresh database and an upgraded one have exactly the same structure. A step
# receives a connection inside an exclusive transaction and changes structure
# only; the runner records the new schema_version and the audit row.

# Test-only failure-injection hook, called inside the migration transaction
# after tables are created. Production code never sets this.
_post_table_creation_hook: Optional[Callable[[], None]] = None


def _default_clock() -> datetime:
    return datetime.now(timezone.utc)


def _connect(path: str) -> sqlite3.Connection:
    # isolation_level=None -> explicit BEGIN/COMMIT/ROLLBACK under our control.
    conn = sqlite3.connect(path, isolation_level=None)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    # Upgrade steps may rebuild tables; freed pages must not keep old text.
    conn.execute("PRAGMA secure_delete = ON")
    return conn


def inspect_schema_version(conn: sqlite3.Connection) -> int:
    """Return the schema version of an existing database.

    0   -> completely empty database (no tables at all).
    n   -> version recorded in database_metadata.
    Raises StorageError for unknown or partial structures. Never repairs.
    """
    try:
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        ).fetchall()
    except sqlite3.DatabaseError as exc:
        raise StorageError(f"file is not a readable SQLite database: {exc}") from exc

    tables = {name for (name,) in rows if not name.startswith("sqlite_")}
    if not tables:
        return 0
    if "database_metadata" not in tables:
        raise StorageError(
            "non-empty SQLite database without database_metadata; refusing to "
            f"treat unknown database as Memory v2 (tables: {sorted(tables)})"
        )
    missing = set(schema.TABLES_V1) - tables
    if missing:
        raise StorageError(
            f"partial/inconsistent Memory v2 schema; missing tables {sorted(missing)}. "
            "Refusing to guess or silently repair."
        )
    row = conn.execute(
        "SELECT schema_version FROM database_metadata WHERE singleton_key = 1"
    ).fetchone()
    if row is None:
        raise StorageError("database_metadata exists but contains no metadata row")
    return int(row[0])


def _run_migration_0_to_1(
    conn: sqlite3.Connection,
    clock: Callable[[], datetime],
    uuid_factory: Callable[[], str],
) -> None:
    """The immutable 0 -> 1 recipe. Runs inside an exclusive transaction."""
    now = schema.format_timestamp(clock())
    database_id = schema.validate_uuid(uuid_factory(), "database_id")

    conn.execute("BEGIN EXCLUSIVE")
    try:
        for statement in schema.CREATE_TABLE_STATEMENTS_V1.values():
            conn.execute(statement)

        if _post_table_creation_hook is not None:
            _post_table_creation_hook()

        for statement in schema.CREATE_INDEX_STATEMENTS_V1.values():
            conn.execute(statement)

        conn.execute(
            "INSERT INTO database_metadata "
            "(singleton_key, database_id, schema_version, created_at, updated_at) "
            "VALUES (1, ?, ?, ?, ?)",
            # Literal 1: this recipe builds version 1 only, whatever the
            # current version is; later versions come from UPGRADE_STEPS.
            (database_id, 1, now, now),
        )

        # Sanitized migration audit operation, committed with the structure.
        command_payload = schema.canonical_json({
            "command": "migrate",
            "payload": {"from_version": 0, "to_version": 1, "database_id": database_id},
        })
        fingerprint = schema.hash_text(command_payload)
        conn.execute(
            "INSERT INTO operations "
            "(id, transaction_id, command_fingerprint, actor_type, actor_id, "
            " action_type, target_type, target_id, occurred_at, reason, "
            " before_json, after_json, metadata_json) "
            "VALUES (?, ?, ?, 'migration', 'migration_0_to_1', 'migrate', "
            "        'database', ?, ?, ?, NULL, ?, '{}')",
            (
                schema.validate_uuid(uuid_factory(), "operation_id"),
                schema.validate_uuid(uuid_factory(), "transaction_id"),
                fingerprint,
                database_id,
                now,
                "initialize Memory v2 schema version 1",
                schema.canonical_json({"schema_version": 1}),
            ),
        )

        # Verify the constructed structure BEFORE accepting it.
        schema.verify_structure_v1(conn)
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def initialize_database(
    path: str,
    *,
    clock: Optional[Callable[[], datetime]] = None,
    uuid_factory: Optional[Callable[[], str]] = None,
) -> DatabaseInfo:
    """Create or validate a Memory v2 database at ``path``.

    - No file / empty database  -> migration 0 -> 1, then every upgrade step
      up to the current version (no backup: there is nothing to back up).
    - Valid current database    -> validate structure; change nothing (no-op).
    - Older schema version      -> SchemaVersionError (use upgrade_database).
    - Newer schema version      -> SchemaVersionError.
    - Unknown or partial file   -> StorageError. Never guessed at or repaired.

    If creating a brand-new file fails, the unusable file is removed after
    rollback so no half-constructed database remains on disk.
    """
    return _create_at_version(path, schema.SCHEMA_VERSION, clock=clock,
                              uuid_factory=uuid_factory)


def _create_at_version(path, target_version, *, clock=None, uuid_factory=None):
    """initialize_database stopping at ``target_version``. Tests use it to
    build an older database for upgrade tests; production always passes the
    current version."""
    clock = clock or _default_clock
    uuid_factory = uuid_factory or schema.new_uuid

    file_existed_before = os.path.exists(path)

    conn = _connect(path)
    try:
        current = inspect_schema_version(conn)

        if current == 0:
            try:
                _run_migration_0_to_1(conn, clock, uuid_factory)
                _apply_upgrade_steps(conn, 1, target_version, clock, uuid_factory)
            except BaseException:
                conn.close()
                if not file_existed_before and os.path.exists(path):
                    os.remove(path)
                raise
        elif current == target_version:
            schema.verify_structure(conn, current)  # validate, mutate nothing
        elif current > schema.SCHEMA_VERSION:
            raise SchemaVersionError(
                f"database schema version {current} is newer than supported "
                f"version {schema.SCHEMA_VERSION}; upgrade the code, not the data"
            )
        else:
            raise SchemaVersionError(
                f"database schema version {current} is not version {target_version}; "
                "an existing database changes only through upgrade_database"
            )
        return _read_info(conn, path)
    finally:
        conn.close()


def _verify_current_structure(conn: sqlite3.Connection) -> None:
    """Structural check for the current schema version (patched in tests)."""
    schema.verify_current_structure(conn)


def _verify_version_structure(conn: sqlite3.Connection, version: int) -> None:
    """Structural check after one upgrade step, before it commits (patched in
    tests that use fake steps)."""
    schema.verify_structure(conn, version)


def _read_info(conn: sqlite3.Connection, path: str) -> DatabaseInfo:
    row = conn.execute(
        "SELECT database_id, schema_version, created_at, updated_at "
        "FROM database_metadata WHERE singleton_key = 1"
    ).fetchone()
    return DatabaseInfo(database_id=row[0], schema_version=int(row[1]),
                        created_at=row[2], updated_at=row[3],
                        path=os.path.abspath(path))


def upgrade_database(
    path: str,
    *,
    backup_dir: str,
    clock: Optional[Callable[[], datetime]] = None,
    uuid_factory: Optional[Callable[[], str]] = None,
) -> Tuple[DatabaseInfo, Optional[BackupInfo]]:
    """Bring an existing database up to the current schema version.

    - current version -> validate, change nothing, no backup;
    - newer version   -> SchemaVersionError (upgrade the code, not the data);
    - not launched    -> StorageError (use lifecycle.launch_database);
    - older version   -> verify every needed step exists, take a verified
      ``pre-migration`` backup, then apply each step in its own exclusive,
      audited transaction. A failed step rolls back that step; the backup stays.

    Returns ``(database_info, backup_info_or_None)``.
    """
    clock = clock or _default_clock
    uuid_factory = uuid_factory or schema.new_uuid
    if not os.path.exists(path):
        raise StorageError(f"no database at {path!r}; launch it first")

    conn = _connect(path)
    try:
        version = inspect_schema_version(conn)
        if version == 0:
            raise StorageError("database is not initialized; use launch_database")
        if version > schema.SCHEMA_VERSION:
            raise SchemaVersionError(
                f"database schema version {version} is newer than supported "
                f"version {schema.SCHEMA_VERSION}; upgrade the code, not the data")
        if version == schema.SCHEMA_VERSION:
            _verify_current_structure(conn)
            return _read_info(conn, path), None
        missing = [v for v in range(version, schema.SCHEMA_VERSION) if v not in UPGRADE_STEPS]
        if missing:
            raise SchemaVersionError(
                f"no reviewed upgrade step for version(s) {missing}; refusing to guess")
    finally:
        conn.close()

    backup = backup_database(path, backup_dir, label="pre-migration", clock=clock)

    conn = _connect(path)
    try:
        _apply_upgrade_steps(conn, version, schema.SCHEMA_VERSION, clock, uuid_factory)
        _verify_current_structure(conn)
        return _read_info(conn, path), backup
    finally:
        conn.close()


def _apply_upgrade_steps(conn, from_version, to_version, clock, uuid_factory) -> None:
    """Apply UPGRADE_STEPS[from_version .. to_version - 1], each in its own
    exclusive transaction with its audit row. Each step's structure is
    verified before it commits; a failure rolls back that step only."""
    for step_from in range(from_version, to_version):
        step_to = step_from + 1
        now = schema.format_timestamp(clock())
        conn.execute("BEGIN EXCLUSIVE")
        try:
            UPGRADE_STEPS[step_from](conn)
            conn.execute(
                "UPDATE database_metadata SET schema_version = ?, updated_at = ? "
                "WHERE singleton_key = 1", (step_to, now))
            database_id = conn.execute(
                "SELECT database_id FROM database_metadata WHERE singleton_key = 1"
            ).fetchone()[0]
            fingerprint = schema.hash_text(schema.canonical_json({
                "command": "migrate",
                "payload": {"from_version": step_from, "to_version": step_to,
                            "database_id": database_id},
            }))
            conn.execute(
                "INSERT INTO operations "
                "(id, transaction_id, command_fingerprint, actor_type, actor_id, "
                " action_type, target_type, target_id, occurred_at, reason, "
                " before_json, after_json, metadata_json) "
                "VALUES (?, ?, ?, 'migration', ?, 'migrate', 'database', ?, ?, ?, "
                "        ?, ?, '{}')",
                (schema.validate_uuid(uuid_factory(), "operation_id"),
                 schema.validate_uuid(uuid_factory(), "transaction_id"),
                 fingerprint, f"migration_{step_from}_to_{step_to}", database_id,
                 now, f"upgrade schema version {step_from} to {step_to}",
                 schema.canonical_json({"schema_version": step_from}),
                 schema.canonical_json({"schema_version": step_to})),
            )
            _verify_version_structure(conn, step_to)
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
