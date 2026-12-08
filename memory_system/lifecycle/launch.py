"""Launch lifecycle of a memory database: birth certificate, states, safe init.

Problem this solves: "no database file" can mean "never launched" (fine) or
"launched, then the file was lost" (alarm). A small birth certificate written
next to the database at creation tells the two apart, and its database_id
catches a wrong file put in place of the real one.

Rules (docs/design/amber_memory_v2_schema.md, Stage 2 Lesson 1):
- the database is created only by an explicit ``launch_database`` call;
  inspecting or opening never creates anything;
- bad states stop and report; nothing is auto-repaired or auto-recreated;
- creation order is database first, certificate second, so an interrupted
  launch is completed by simply running ``launch_database`` again;
- starting over is a separate, explicitly confirmed call that archives
  (never deletes) the previous database and certificate.

The host supplies the database path; the certificate lives next to it as
``<stem>.launch.json`` and contains no private data.
"""

import json
import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Optional

from .. import schema
from ..errors import SchemaVersionError, StorageError, ValidationError
from .migrations import initialize_database, inspect_schema_version

# The five states from Lesson 1 plus two in-between states that the owner
# resolves with one explicit command.
NOT_BORN = "not_born"          # no file, no certificate -> launch allowed
HEALTHY = "healthy"            # file + matching certificate + checks pass
DAMAGED = "damaged"            # unreadable, partial, or unknown structure
MISSING = "missing"            # certificate says born, file is gone
WRONG_FILE = "wrong_file"      # file's database_id != certificate's
UNREGISTERED = "unregistered"  # valid database, no certificate (interrupted launch)
NEEDS_UPGRADE = "needs_upgrade"  # valid older schema; run the reviewed upgrade

STATES = (NOT_BORN, HEALTHY, DAMAGED, MISSING, WRONG_FILE, UNREGISTERED, NEEDS_UPGRADE)

START_OVER_CONFIRMATION = "START OVER"
CERTIFICATE_FORMAT = 1


@dataclass(frozen=True)
class LaunchState:
    state: str
    database_path: str
    certificate_path: str
    detail: str
    database_id: Optional[str] = None       # from the database file, when readable
    certificate_id: Optional[str] = None    # from the birth certificate, when present
    schema_version: Optional[int] = None

    @property
    def is_healthy(self) -> bool:
        return self.state == HEALTHY


def _default_clock() -> datetime:
    return datetime.now(timezone.utc)


def certificate_path_for(database_path: str) -> str:
    """``.../memory_v2.sqlite3`` -> ``.../memory_v2.launch.json``."""
    directory, name = os.path.split(os.path.abspath(database_path))
    stem = name[:-len(".sqlite3")] if name.endswith(".sqlite3") else name
    return os.path.join(directory, f"{stem}.launch.json")


def _read_certificate(path: str) -> dict:
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict) or not isinstance(data.get("database_id"), str):
        raise ValueError("certificate has no database_id")
    schema.validate_uuid(data["database_id"], "certificate database_id")
    return data


def _write_certificate(path: str, *, database_id: str, database_path: str,
                       created_at: str) -> None:
    payload = {
        "format": CERTIFICATE_FORMAT,
        "database_id": database_id,
        "database_file": os.path.basename(database_path),
        "created_at": created_at,
        "note": "Birth certificate of a memory_system database. Contains no "
                "memories. Do not delete: it lets the system notice a lost database.",
    }
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(payload, fh, indent=2, sort_keys=True)
        fh.write("\n")
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)  # atomic: a reader sees the old file or the new one


def _probe_database(path: str):
    """Return (database_id, schema_version) or raise StorageError/SchemaVersionError.

    Only called when the file exists, so connecting never creates a file.
    """
    conn = sqlite3.connect(path)
    try:
        version = inspect_schema_version(conn)
        if version == 0:
            raise StorageError("file exists but holds no Memory v2 database")
        row = conn.execute(
            "SELECT database_id FROM database_metadata WHERE singleton_key = 1"
        ).fetchone()
        if version == schema.SCHEMA_VERSION:
            schema.verify_current_structure(conn)
            check = conn.execute("PRAGMA quick_check").fetchone()[0]
            if check != "ok":
                raise StorageError(f"integrity quick_check failed: {check}")
        return row[0], version
    except sqlite3.DatabaseError as exc:
        raise StorageError(f"not a readable SQLite database: {exc}") from exc
    finally:
        conn.close()


def inspect_launch(database_path: str) -> LaunchState:
    """Determine the launch state. Read-only; never creates or repairs anything."""
    db_path = os.path.abspath(database_path)
    cert_path = certificate_path_for(db_path)

    def state(name, detail, **kw):
        return LaunchState(state=name, database_path=db_path,
                           certificate_path=cert_path, detail=detail, **kw)

    cert_id = None
    if os.path.exists(cert_path):
        try:
            cert_id = _read_certificate(cert_path)["database_id"]
        except (OSError, ValueError, ValidationError) as exc:
            return state(DAMAGED, f"birth certificate is unreadable: {exc}")

    if not os.path.exists(db_path):
        if cert_id is None:
            return state(NOT_BORN, "not launched yet; run the launch command when ready")
        return state(MISSING, "the birth certificate says a database was created here, "
                     "but the file is missing; restore it from a backup",
                     certificate_id=cert_id)

    try:
        db_id, version = _probe_database(db_path)
    except SchemaVersionError as exc:
        return state(DAMAGED, str(exc), certificate_id=cert_id)
    except StorageError as exc:
        return state(DAMAGED, str(exc), certificate_id=cert_id)

    common = dict(database_id=db_id, certificate_id=cert_id, schema_version=version)
    if version > schema.SCHEMA_VERSION:
        return state(DAMAGED, f"schema version {version} is newer than this code "
                     f"({schema.SCHEMA_VERSION}); upgrade the code", **common)
    if cert_id is not None and cert_id != db_id:
        return state(WRONG_FILE, "this database file is not the one named in the "
                     "birth certificate; it may be a test file or another "
                     "person's database", **common)
    if version < schema.SCHEMA_VERSION:
        return state(NEEDS_UPGRADE, f"schema version {version} is older than "
                     f"{schema.SCHEMA_VERSION}; run the reviewed upgrade", **common)
    if cert_id is None:
        return state(UNREGISTERED, "valid database without a birth certificate "
                     "(an interrupted launch); run the launch command to finish",
                     **common)
    return state(HEALTHY, "healthy", **common)


def launch_database(
    database_path: str,
    *,
    clock: Optional[Callable[[], datetime]] = None,
    uuid_factory: Optional[Callable[[], str]] = None,
) -> LaunchState:
    """The explicit, idempotent birth of a database.

    - not born     -> create the database (migration 0 -> 1), then the certificate;
    - unregistered -> write the missing certificate;
    - healthy      -> change nothing;
    - any other state -> StorageError explaining what the owner must do.
    """
    current = inspect_launch(database_path)
    if current.state == HEALTHY:
        return current
    if current.state == NOT_BORN:
        directory = os.path.dirname(current.database_path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        info = initialize_database(current.database_path, clock=clock,
                                   uuid_factory=uuid_factory)
        _write_certificate(current.certificate_path, database_id=info.database_id,
                           database_path=current.database_path,
                           created_at=info.created_at)
        return inspect_launch(database_path)
    if current.state == UNREGISTERED:
        stamp = schema.format_timestamp((clock or _default_clock)())
        _write_certificate(current.certificate_path, database_id=current.database_id,
                           database_path=current.database_path, created_at=stamp)
        return inspect_launch(database_path)
    raise StorageError(f"cannot launch: state is {current.state!r} ({current.detail})")


def start_over(
    database_path: str,
    *,
    confirmation: str,
    clock: Optional[Callable[[], datetime]] = None,
) -> tuple:
    """Archive the current database and certificate so a fresh launch is possible.

    Requires ``confirmation == "START OVER"``. Nothing is deleted: files are
    renamed to ``<name>.archived-<UTC timestamp><ext>``. Returns the archived
    paths. Afterwards the state is ``not_born``; run ``launch_database`` to
    create a new empty database.
    """
    if confirmation != START_OVER_CONFIRMATION:
        raise ValidationError(f'start over requires the confirmation "{START_OVER_CONFIRMATION}"')
    db_path = os.path.abspath(database_path)
    cert_path = certificate_path_for(db_path)
    stamp = (clock or _default_clock)().astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    if os.path.exists(db_path):
        _checkpoint(db_path)  # fold any leftover WAL into the main file first
    plan = []
    for path in (db_path, db_path + "-wal", db_path + "-shm", cert_path):
        if os.path.exists(path):
            base, ext = os.path.splitext(path)
            if path.endswith("-wal") or path.endswith("-shm"):
                base, ext = path[:-4], path[-4:]
                base, inner = os.path.splitext(base)
                ext = inner + ext
            target = f"{base}.archived-{stamp}{ext}"
            if os.path.exists(target):
                raise StorageError(f"archive target {target!r} already exists")
            plan.append((path, target))
    if not plan:
        raise StorageError("nothing to start over from: no database or certificate")
    done = []
    try:
        for path, target in plan:
            os.replace(path, target)
            done.append((path, target))
    except OSError as exc:
        # All or nothing: put back what was already moved (e.g. a Windows handle
        # blocked one rename), so the files are never split between names.
        for path, target in reversed(done):
            os.replace(target, path)
        raise StorageError(f"start over failed and was rolled back: {exc}") from exc
    return tuple(target for _, target in done)


def _checkpoint(database_path: str) -> None:
    """Merge the WAL into the main file and truncate it (best effort)."""
    conn = sqlite3.connect(database_path)
    try:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
    except sqlite3.Error:
        pass
    finally:
        conn.close()
