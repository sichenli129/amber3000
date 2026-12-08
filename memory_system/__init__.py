"""Portable canonical memory subsystem (Amber Memory v2).

Standard-library only. This package must never import Flask, shard code,
messaging adapters, LLM SDKs, or embedding providers. Host systems connect
through a thin adapter that constructs ActorContext identities and calls
MemoryStore; they never issue SQL directly.

Typical use:

    from memory_system import initialize_database, MemoryStore, ActorContext

    initialize_database("path/to/memory.sqlite3")
    with MemoryStore("path/to/memory.sqlite3") as store:
        receipt = store.create_source(actor, command_id, ...)
"""

# Package (code) version, independent of the database SCHEMA_VERSION.
__version__ = "0.5.0"

from .errors import (
    AuthorizationError,
    ConflictError,
    DependencyError,
    DuplicateCommandError,
    EmbedderError,
    MemorySystemError,
    NotFoundError,
    SchemaVersionError,
    StaleWriteError,
    StorageError,
    ValidationError,
)
from .retrieval import vectors  # noqa: F401  (the embedder contract and vector codec)
from .lifecycle.backup import BackupInfo, backup_database, list_backups, prune_backups
from .lifecycle.launch import LaunchState, inspect_launch, launch_database, start_over
from .lifecycle.migrations import initialize_database, upgrade_database
from .models import (
    ActorContext,
    DatabaseInfo,
    DeletionRequestRecord,
    DependencyReport,
    EmbeddingStatus,
    EmbeddingSyncReport,
    HardDeletePlan,
    HealthReport,
    MemoryLinkRecord,
    MemoryRecord,
    MemorySourceRecord,
    MergedHit,
    MergedSearch,
    MutationReceipt,
    OperationOutcome,
    OperationRecord,
    SourceErasurePlan,
    SearchHit,
    SourceRecord,
    SupersessionRecord,
    VisibleMemory,
)
from .retrieval.recall import RecalledMemory, RecallResult, recall
from .retrieval.router import Route, route
from .schema import SCHEMA_VERSION
from .store import AgentReadView, MemoryStore

__all__ = [
    "__version__",
    # store & migrations
    "MemoryStore",
    "AgentReadView",
    "initialize_database",
    "upgrade_database",
    # lifecycle & backups
    "LaunchState",
    "inspect_launch",
    "launch_database",
    "start_over",
    "BackupInfo",
    "backup_database",
    "list_backups",
    "prune_backups",
    "SCHEMA_VERSION",
    # recall (Stage 5)
    "recall",
    "RecallResult",
    "RecalledMemory",
    "Route",
    "route",
    # models
    "ActorContext",
    "DatabaseInfo",
    "DeletionRequestRecord",
    "DependencyReport",
    "EmbeddingStatus",
    "EmbeddingSyncReport",
    "HardDeletePlan",
    "HealthReport",
    "MemoryLinkRecord",
    "MemoryRecord",
    "MemorySourceRecord",
    "MergedHit",
    "MergedSearch",
    "MutationReceipt",
    "OperationOutcome",
    "OperationRecord",
    "SourceErasurePlan",
    "SourceRecord",
    "SearchHit",
    "SupersessionRecord",
    "VisibleMemory",
    # errors
    "MemorySystemError",
    "ValidationError",
    "NotFoundError",
    "AuthorizationError",
    "StaleWriteError",
    "ConflictError",
    "DependencyError",
    "DuplicateCommandError",
    "SchemaVersionError",
    "StorageError",
    "EmbedderError",
]
