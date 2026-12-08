"""Schema version, approved vocabularies, and limits (the words the database accepts).

Part of the schema facade (`memory_system.schema`), which re-exports every
public name; callers keep using `schema.X`.
"""

from __future__ import annotations

import re


# ---------------------------------------------------------------------------
# Version
# ---------------------------------------------------------------------------

# 2 (Stage 4) adds the derived memory_embeddings table (ddl_v2.py).
SCHEMA_VERSION = 2

# ---------------------------------------------------------------------------
# Approved enum vocabularies (strict safety vocabularies -> SQL CHECK clauses).
# Adding a value later requires a reviewed migration, never an ad-hoc edit.
# ---------------------------------------------------------------------------

SOURCE_TYPES = ("conversation", "document", "manual_import", "operation", "system_record")
SPEAKER_ROLES = ("user", "assistant", "tool", "document", "system")

MEMORY_TYPES = ("semantic", "episodic", "procedural")
SUBJECT_TYPES = ("user", "agent", "project", "topic", "system")
ATTRIBUTED_TO = ("user", "assistant", "document", "tool", "system", "mixed")
SCOPE_TYPES = ("shared", "agent_private")
CONTENT_MODES = ("factual", "playful", "roleplay", "poetic", "hypothetical")
EPISTEMIC_STATUSES = ("asserted", "verified", "reported", "hypothesis", "disputed", "non_factual")
EVENT_STATUSES = ("not_applicable", "possible", "planned", "confirmed", "completed", "cancelled")
EVENT_TIME_PRECISIONS = ("unknown", "year", "month", "day", "minute", "second")
APPROVAL_STATES = ("not_required", "pending", "approved", "rejected")

EVIDENCE_ROLES = ("primary", "supporting", "contradicting", "context")
LINK_TYPES = ("supersedes", "derived_from", "supports", "contradicts")

# owner: the human who owns this database. system: reviewed deterministic host
# code. agent: an LLM agent's write, authenticated by the host (narrowest
# rights). migration: reviewed schema migrations only.
ACTOR_TYPES = ("owner", "system", "agent", "migration")
ACTION_TYPES = (
    "create", "correct", "update_metadata", "approve", "reject",
    "soft_delete", "restore", "hard_delete", "archive", "unarchive",
    "expire", "create_link", "remove_link", "migrate",
    "request_delete", "approve_request", "reject_request", "withdraw_request",
)
TARGET_TYPES = ("memory", "source", "memory_source", "memory_link", "database",
                "deletion_request")

# Deletion requests: an agent cannot delete; it files a request the owner
# approves or rejects through a human-authenticated path.
DELETION_REQUEST_ACTIONS = ("soft_delete", "hard_delete")

# Replaces the command_fingerprint of audit rows about permanently deleted
# records: a plain hash of a short private sentence could be confirmed by
# guessing (review M3). 64 characters, so the existing CHECK still holds.
REDACTED_FINGERPRINT = "0" * 64

# Agents never write free-text reasons (an LLM could quote private text into
# the permanent audit ledger). They pass None or one of these codes.
AGENT_REASON_CODES = (
    "owner_request", "outdated", "incorrect", "duplicate", "changed_plan",
    "mistaken_request",
)
DELETION_REQUEST_STATUSES = ("pending", "approved", "rejected", "stale", "withdrawn")

# Link types whose chains must remain cycle-free.
ACYCLIC_LINK_TYPES = ("supersedes", "derived_from")

# ---------------------------------------------------------------------------
# Limits and guards
# ---------------------------------------------------------------------------

MAX_METADATA_JSON_BYTES = 16_384
MAX_COMMAND_ID_LENGTH = 200
MAX_IDENTIFIER_LENGTH = 200
# channel is a host-chosen lowercase slug (e.g. 'web', 'qq', 'discord',
# 'claude-code'), not a fixed vocabulary: it records where evidence arrived and
# does not control behavior, so any host may use its own surfaces.
MAX_CHANNEL_LENGTH = 64
MAX_REQUEST_REASON_LENGTH = 500
# subject_id and conversation_id are short slugs, not sentences: they are copied
# into audit snapshots, so free text there could leak private words (round 2, R1).
# Upper case is allowed because agent ids are shard names such as "Ivy".
MAX_SLUG_IDENTIFIER_LENGTH = 64
SLUG_IDENTIFIER_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")
MAX_SOURCE_REFERENCE_LENGTH = 200
CHANNEL_PATTERN = re.compile(r"[a-z0-9][a-z0-9_.-]*")

# metadata_json must not smuggle credential-like material. This is a cheap
# mechanical guard, not a full secret scanner; caller policy still applies.
# Keys are matched case-insensitively at every nesting level of dicts/lists.
FORBIDDEN_METADATA_KEYS = frozenset({
    "secret", "secrets", "password", "passwd", "api_key", "apikey",
    "token", "access_token", "credential", "credentials", "private_key",
})

# ---------------------------------------------------------------------------

# Embedding vectors (Stage 4). The embedder key names the model and its
# settings (host-chosen, e.g. "qwen3-embedding-0.6b:1024"); vectors of
# different keys never mix.
MAX_EMBEDDER_KEY_LENGTH = 100
EMBEDDER_KEY_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:@/+-]*")
MAX_EMBEDDING_DIMENSIONS = 4096
