"""Public domain errors for the portable memory system.

Callers receive these stable errors instead of raw sqlite3 exceptions.
Raw connections and SQL remain private to schema/, lifecycle/ and the store/ package.
"""


class MemorySystemError(Exception):
    """Base class for every public memory-system error."""


class ValidationError(MemorySystemError):
    """Input violates a required field, enum, format, or business rule."""


class NotFoundError(MemorySystemError):
    """A referenced record does not exist (or is not visible to the caller)."""


class AuthorizationError(MemorySystemError):
    """The actor is not allowed to perform the requested operation."""


class StaleWriteError(MemorySystemError):
    """expected_version does not match the current row_version."""


class ConflictError(MemorySystemError):
    """The current state is incompatible with the request
    (e.g. a dependency plan changed between preview and confirmation)."""


class DependencyError(MemorySystemError):
    """A structural dependency rule was violated
    (e.g. a supersession cycle, or an unexpected dependent record)."""


class DuplicateCommandError(MemorySystemError):
    """A command ID was reused with different command content."""


class SchemaVersionError(MemorySystemError):
    """The database schema version is incompatible with this code."""


class StorageError(MemorySystemError):
    """The underlying SQLite storage failed, is unknown, or is inconsistent."""


class EmbedderError(MemorySystemError):
    """The host's embedder failed or returned unusable vectors (network,
    quota, wrong shape). Nothing was written; a host may fail soft (answer
    without meaning search) but must never widen access because of it."""
