"""Online backups of a memory database (standard library only).

A backup is a complete, consistent copy made with SQLite's online backup API,
so it is safe even while the database is open. Every copy is verified
(integrity check) before it is reported as a backup.

Privacy note: a backup is a snapshot. A memory hard-deleted later still exists
inside older backups until those backups are pruned. Hosts should tell the
owner this when previewing a hard deletion (see INTEGRATION.md).
"""

import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Optional, Tuple

from ..errors import StorageError, ValidationError
from ..schema import CHANNEL_PATTERN

BACKUP_SUFFIX = ".sqlite3"


@dataclass(frozen=True)
class BackupInfo:
    path: str
    file_name: str
    created_at: str            # UTC, from the file name (YYYYMMDDTHHMMSSZ)
    label: str
    database_id: Optional[str]  # None if the source had no Memory v2 metadata
    size_bytes: int


def _default_clock() -> datetime:
    return datetime.now(timezone.utc)


def _stem(db_path: str) -> str:
    name = os.path.basename(db_path)
    return name[:-len(BACKUP_SUFFIX)] if name.endswith(BACKUP_SUFFIX) else name


def _read_database_id(conn: sqlite3.Connection) -> Optional[str]:
    try:
        row = conn.execute(
            "SELECT database_id FROM database_metadata WHERE singleton_key = 1"
        ).fetchone()
    except sqlite3.DatabaseError:
        return None
    return None if row is None else row[0]


def _quick_check(conn: sqlite3.Connection, what: str) -> None:
    try:
        result = conn.execute("PRAGMA quick_check").fetchone()[0]
    except sqlite3.DatabaseError as exc:
        raise StorageError(f"{what} is not a readable SQLite database: {exc}") from exc
    if result != "ok":
        raise StorageError(f"{what} failed integrity check: {result}")


def backup_database(
    db_path: str,
    backup_dir: str,
    *,
    label: str = "manual",
    clock: Optional[Callable[[], datetime]] = None,
) -> BackupInfo:
    """Copy ``db_path`` into ``backup_dir`` and verify the copy.

    The file name is ``<stem>-<UTC timestamp>-<label>.sqlite3``. ``label`` is a
    lowercase slug such as ``manual`` or ``pre-migration``. Never overwrites
    an existing backup.
    """
    if not isinstance(label, str) or not CHANNEL_PATTERN.fullmatch(label) or len(label) > 40:
        raise ValidationError("backup label must be a short lowercase slug")
    if not os.path.exists(db_path):
        raise StorageError(f"no database at {db_path!r} to back up")
    stamp = (clock or _default_clock)().astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    os.makedirs(backup_dir, exist_ok=True)
    file_name = f"{_stem(db_path)}-{stamp}-{label}{BACKUP_SUFFIX}"
    dest_path = os.path.join(backup_dir, file_name)
    if os.path.exists(dest_path):
        raise StorageError(f"backup {file_name} already exists; refusing to overwrite")

    src = sqlite3.connect(db_path)
    try:
        _quick_check(src, "source database")
        dest = sqlite3.connect(dest_path)
        try:
            src.backup(dest)
            # A backup is one self-contained file: no WAL side files.
            dest.execute("PRAGMA journal_mode = DELETE")
            # The online backup copies pages verbatim, including free pages that
            # may still hold deleted bytes; VACUUM rebuilds the copy without them.
            dest.execute("VACUUM")
            _quick_check(dest, "backup copy")
            database_id = _read_database_id(dest)
        finally:
            dest.close()
    except BaseException:
        if os.path.exists(dest_path):
            os.remove(dest_path)
        raise
    finally:
        src.close()

    return BackupInfo(
        path=os.path.abspath(dest_path), file_name=file_name,
        created_at=stamp, label=label, database_id=database_id,
        size_bytes=os.path.getsize(dest_path),
    )


def list_backups(backup_dir: str, db_path: str, *,
                 database_id: Optional[str] = None) -> Tuple[BackupInfo, ...]:
    """Backups of ``db_path`` in ``backup_dir``, oldest first.

    With ``database_id``, only backups of that database lineage are listed
    (after a start-over, older backups of the previous database share the
    same file name stem).
    """
    if not os.path.isdir(backup_dir):
        return ()
    prefix = _stem(db_path) + "-"
    found = []
    for name in sorted(os.listdir(backup_dir)):
        if not (name.startswith(prefix) and name.endswith(BACKUP_SUFFIX)):
            continue
        rest = name[len(prefix):-len(BACKUP_SUFFIX)]
        stamp, _, label = rest.partition("-")
        if len(stamp) != 16 or not label:
            continue
        path = os.path.join(backup_dir, name)
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            backup_database_id = _read_database_id(conn)
        finally:
            conn.close()
        if database_id is not None and backup_database_id != database_id:
            continue
        found.append(BackupInfo(
            path=os.path.abspath(path), file_name=name, created_at=stamp,
            label=label, database_id=backup_database_id,
            size_bytes=os.path.getsize(path),
        ))
    found.sort(key=lambda b: (b.created_at, b.file_name))
    return tuple(found)


def prune_backups(backup_dir: str, db_path: str, *, keep: int,
                  database_id: Optional[str] = None) -> Tuple[str, ...]:
    """Delete all but the newest ``keep`` backups. Returns the removed file names.

    ``keep=0`` removes every backup (for example after a privacy hard delete).
    With ``database_id``, only that lineage's backups are considered, so
    backups of a previous database (before a start-over) are never pruned.
    """
    if not isinstance(keep, int) or keep < 0:
        raise ValidationError("keep must be a non-negative integer")
    backups = list_backups(backup_dir, db_path, database_id=database_id)
    doomed = backups[:max(0, len(backups) - keep)]
    for backup in doomed:
        os.remove(backup.path)
    return tuple(b.file_name for b in doomed)
