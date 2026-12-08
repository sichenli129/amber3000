"""Current schema blueprint for the portable memory system.

This module owns:
- the current SCHEMA_VERSION,
- the approved enum vocabularies,
- deterministic validators (timestamps, UUIDs, text normalization, hashing, JSON),
- the exact SQLite DDL for schema versions 1 and 2,
- structural verification helpers.

Stage 1 authority: docs/design/amber_memory_v2_schema.md (in the host repository).
Chat discussion is not sufficient authority to add or change fields.

Only standard-library modules are used. This module must never import Flask,
shard code, LLM SDKs, or embedding providers.

This module is a facade: the schema lives in three one-concern files,
``vocabulary.py`` (version, vocabularies, limits), ``validators.py``
(normalizers and validators), ``ddl.py`` (version 1 tables, indexes,
connection settings) and ``ddl_v2.py`` (the version 2 vector table and
structure verification for any released version). Every public name is
re-exported here, so callers keep using ``schema.X``.
"""

from __future__ import annotations

from .vocabulary import (  # noqa: F401
    ACTION_TYPES,
    ACTOR_TYPES,
    ACYCLIC_LINK_TYPES,
    AGENT_REASON_CODES,
    REDACTED_FINGERPRINT,
    APPROVAL_STATES,
    ATTRIBUTED_TO,
    CHANNEL_PATTERN,
    CONTENT_MODES,
    DELETION_REQUEST_ACTIONS,
    DELETION_REQUEST_STATUSES,
    EMBEDDER_KEY_PATTERN,
    EPISTEMIC_STATUSES,
    EVENT_STATUSES,
    EVENT_TIME_PRECISIONS,
    EVIDENCE_ROLES,
    FORBIDDEN_METADATA_KEYS,
    LINK_TYPES,
    MAX_CHANNEL_LENGTH,
    MAX_EMBEDDER_KEY_LENGTH,
    MAX_EMBEDDING_DIMENSIONS,
    MAX_COMMAND_ID_LENGTH,
    MAX_IDENTIFIER_LENGTH,
    MAX_METADATA_JSON_BYTES,
    MAX_REQUEST_REASON_LENGTH,
    MAX_SLUG_IDENTIFIER_LENGTH,
    MAX_SOURCE_REFERENCE_LENGTH,
    MEMORY_TYPES,
    SCHEMA_VERSION,
    SLUG_IDENTIFIER_PATTERN,
    SCOPE_TYPES,
    SOURCE_TYPES,
    SPEAKER_ROLES,
    SUBJECT_TYPES,
    TARGET_TYPES,
)

from .validators import (  # noqa: F401
    TIMESTAMP_GLOB,
    TIMESTAMP_LENGTH,
    canonical_json,
    format_timestamp,
    is_slug_identifier,
    hash_text,
    new_uuid,
    normalize_text,
    normalize_timestamp,
    parse_timestamp,
    validate_confidence,
    validate_enum,
    validate_identifier,
    validate_slug_identifier,
    validate_metadata_json,
    validate_optional_channel,
    validate_optional_enum,
    validate_optional_identifier,
    validate_optional_slug_identifier,
    validate_optional_source_reference,
    validate_uuid,
)

from .ddl import (  # noqa: F401
    CREATE_INDEX_STATEMENTS_V1,
    CREATE_TABLE_STATEMENTS_V1,
    EXPECTED_COLUMNS_V1,
    TABLES_V1,
    apply_connection_settings,
    verify_structure_v1,
)

from .ddl_v2 import (  # noqa: F401
    CREATE_INDEX_STATEMENTS_V2,
    CREATE_INDEX_STATEMENTS_V2_ADDED,
    CREATE_TABLE_STATEMENTS_V2_ADDED,
    EXPECTED_COLUMNS_V2,
    TABLES_V2,
    verify_structure,
    verify_structure_v2,
)


def verify_current_structure(conn) -> None:
    """Verify that the database matches the current SCHEMA_VERSION (read
    from this facade at call time, so tests may patch ``schema.SCHEMA_VERSION``)."""
    verify_structure(conn, SCHEMA_VERSION)
