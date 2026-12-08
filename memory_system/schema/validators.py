"""Deterministic validators and normalizers: timestamps, UUIDs, text and
content hashes, canonical JSON, enums, identifiers, channels, confidence.

Part of the schema facade (`memory_system.schema`), which re-exports every
public name; callers keep using `schema.X`.
"""

from __future__ import annotations

import hashlib
import json
import unicodedata
import uuid as _uuid
from datetime import datetime, timezone

from ..errors import ValidationError
from .vocabulary import (
    MAX_SLUG_IDENTIFIER_LENGTH,
    MAX_SOURCE_REFERENCE_LENGTH,
    SLUG_IDENTIFIER_PATTERN,
    CHANNEL_PATTERN,
    FORBIDDEN_METADATA_KEYS,
    MAX_CHANNEL_LENGTH,
    MAX_IDENTIFIER_LENGTH,
    MAX_METADATA_JSON_BYTES,
)


# Canonical timestamps: fixed-width UTC ISO 8601 text, e.g.
# 2026-08-22T13:14:00.000000Z  (27 characters, lexical order == time order)
# ---------------------------------------------------------------------------

TIMESTAMP_LENGTH = 27
_TIMESTAMP_FORMAT = "%Y-%m-%dT%H:%M:%S.%f"

# SQLite GLOB pattern used by CHECK clauses (shape check; full parsing happens
# in Python before any INSERT/UPDATE).
_D = "[0-9]"
TIMESTAMP_GLOB = (
    f"{_D * 4}-{_D * 2}-{_D * 2}T{_D * 2}:{_D * 2}:{_D * 2}.{_D * 6}Z"
)


def format_timestamp(value: datetime) -> str:
    """Format an aware datetime as canonical UTC timestamp text."""
    if not isinstance(value, datetime):
        raise ValidationError(f"timestamp must be a datetime, got {type(value).__name__}")
    if value.tzinfo is None:
        raise ValidationError("naive datetimes are ambiguous; provide a timezone-aware datetime")
    return value.astimezone(timezone.utc).strftime(_TIMESTAMP_FORMAT) + "Z"


def parse_timestamp(text: str) -> datetime:
    """Parse canonical UTC timestamp text back into an aware datetime."""
    if not isinstance(text, str) or len(text) != TIMESTAMP_LENGTH or not text.endswith("Z"):
        raise ValidationError(f"invalid canonical timestamp: {text!r}")
    try:
        return datetime.strptime(text[:-1], _TIMESTAMP_FORMAT).replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise ValidationError(f"invalid canonical timestamp: {text!r}") from exc


def normalize_timestamp(value) -> str:
    """Normalize an aware datetime or ISO-8601 string to canonical UTC text.

    Naive datetimes and offset-less strings are rejected rather than guessed.
    """
    if isinstance(value, datetime):
        return format_timestamp(value)
    if isinstance(value, str):
        if len(value) == TIMESTAMP_LENGTH and value.endswith("Z"):
            parse_timestamp(value)  # validate
            return value
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValidationError(f"unparseable timestamp: {value!r}") from exc
        if parsed.tzinfo is None:
            raise ValidationError(
                f"timestamp {value!r} has no timezone; refusing to guess one"
            )
        return format_timestamp(parsed)
    raise ValidationError(f"timestamp must be datetime or str, got {type(value).__name__}")


# ---------------------------------------------------------------------------
# UUIDs
# ---------------------------------------------------------------------------

def validate_uuid(value: str, field: str = "id") -> str:
    """Strictly parse a UUID string; return its canonical lowercase form."""
    if not isinstance(value, str):
        raise ValidationError(f"{field} must be a UUID string, got {type(value).__name__}")
    try:
        return str(_uuid.UUID(value))
    except (ValueError, AttributeError, TypeError) as exc:
        raise ValidationError(f"{field} is not a valid UUID: {value!r}") from exc


def new_uuid() -> str:
    """Default UUID factory (tests inject deterministic factories instead)."""
    return str(_uuid.uuid4())


# ---------------------------------------------------------------------------
# Text normalization and content hashing
# ---------------------------------------------------------------------------

def normalize_text(text: str) -> str:
    """Deterministic normalization applied before hashing and storage.

    Unicode NFC, CRLF/CR -> LF, trim outer whitespace. Meaningful internal
    wording is preserved.
    """
    if not isinstance(text, str):
        raise ValidationError(f"text must be a string, got {type(text).__name__}")
    normalized = unicodedata.normalize("NFC", text)
    normalized = normalized.replace("\r\n", "\n").replace("\r", "\n")
    return normalized.strip()


def hash_text(text: str) -> str:
    """SHA-256 hex digest of the normalized UTF-8 text."""
    return hashlib.sha256(normalize_text(text).encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Canonical JSON
# ---------------------------------------------------------------------------

def canonical_json(obj) -> str:
    """Serialize to deterministic JSON (sorted keys, compact separators)."""
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def validate_metadata_json(metadata, field: str = "metadata_json") -> str:
    """Validate limited extension metadata and return canonical JSON text.

    Accepts None (becomes ``{}``) or a JSON-object-shaped dict. Core fields
    must live in first-class columns, never in here.
    """
    if metadata is None:
        return "{}"
    if not isinstance(metadata, dict):
        raise ValidationError(f"{field} must be a JSON object (dict) or None")
    _reject_forbidden_metadata_keys(metadata, field)
    try:
        text = canonical_json(metadata)
    except (TypeError, ValueError) as exc:
        raise ValidationError(f"{field} is not JSON-serializable: {exc}") from exc
    if len(text.encode("utf-8")) > MAX_METADATA_JSON_BYTES:
        raise ValidationError(
            f"{field} exceeds {MAX_METADATA_JSON_BYTES} bytes; "
            "large payloads belong in first-class storage, not metadata"
        )
    return text


def _reject_forbidden_metadata_keys(obj, field: str) -> None:
    """Walk dicts and lists; reject credential-like keys at any nesting."""
    if isinstance(obj, dict):
        for key, value in obj.items():
            if not isinstance(key, str):
                raise ValidationError(f"{field} keys must be strings")
            if key.lower() in FORBIDDEN_METADATA_KEYS:
                raise ValidationError(
                    f"{field} may not contain credential-like key {key!r}"
                )
            _reject_forbidden_metadata_keys(value, field)
    elif isinstance(obj, (list, tuple)):
        for item in obj:
            _reject_forbidden_metadata_keys(item, field)


# ---------------------------------------------------------------------------
# Small shared validators
# ---------------------------------------------------------------------------

def validate_enum(value: str, allowed: tuple, field: str) -> str:
    if value not in allowed:
        raise ValidationError(
            f"{field} must be one of {allowed}, got {value!r}"
        )
    return value


def validate_optional_enum(value, allowed: tuple, field: str):
    if value is None:
        return None
    return validate_enum(value, allowed, field)


def validate_identifier(value: str, field: str) -> str:
    """Validate an application identifier (subject_id, agent_id, actor_id...).

    Identifiers are free-form validated strings, not fixed enum lists.
    """
    if not isinstance(value, str) or not value.strip():
        raise ValidationError(f"{field} must be a non-empty string")
    if len(value) > MAX_IDENTIFIER_LENGTH:
        raise ValidationError(f"{field} exceeds {MAX_IDENTIFIER_LENGTH} characters")
    return value


def validate_optional_identifier(value, field: str):
    if value is None:
        return None
    return validate_identifier(value, field)


def is_slug_identifier(value) -> bool:
    """True for a short slug id: [A-Za-z0-9_.-], alphanumeric first, <= 64 chars."""
    return (isinstance(value, str) and len(value) <= MAX_SLUG_IDENTIFIER_LENGTH
            and SLUG_IDENTIFIER_PATTERN.fullmatch(value) is not None)


def validate_slug_identifier(value, field: str) -> str:
    if not is_slug_identifier(value):
        raise ValidationError(
            f"{field} must be a short id of [A-Za-z0-9_.-] starting with a letter "
            f"or digit, at most {MAX_SLUG_IDENTIFIER_LENGTH} characters"
        )
    return value


def validate_optional_slug_identifier(value, field: str):
    return None if value is None else validate_slug_identifier(value, field)


def validate_optional_source_reference(value):
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > MAX_SOURCE_REFERENCE_LENGTH:
        raise ValidationError(
            f"source_reference must be text of at most {MAX_SOURCE_REFERENCE_LENGTH} "
            "characters"
        )
    return value


def validate_optional_channel(value):
    """Validate an optional channel slug: lowercase [a-z0-9_.-], alnum first."""
    if value is None:
        return None
    if (not isinstance(value, str) or len(value) > MAX_CHANNEL_LENGTH
            or not CHANNEL_PATTERN.fullmatch(value)):
        raise ValidationError(
            "channel must be a lowercase slug of [a-z0-9_.-] starting with a "
            f"letter or digit, at most {MAX_CHANNEL_LENGTH} characters"
        )
    return value


def validate_confidence(value):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValidationError("extraction_confidence must be a number between 0 and 1")
    value = float(value)
    if not (0.0 <= value <= 1.0):
        raise ValidationError("extraction_confidence must be between 0 and 1 inclusive")
    return value
