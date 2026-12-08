"""memory_system validators, models, and error surface (test families 2 + 11).

Pure synthetic tests: no database is required for most cases.
Run (from the folder that contains memory_system/):
    python -m unittest discover -s memory_system/tests -t . -v
"""

import dataclasses
import unittest
from datetime import datetime, timezone, timedelta

from memory_system import (
    ActorContext,
    AuthorizationError,
    ConflictError,
    DependencyError,
    DuplicateCommandError,
    MemorySystemError,
    MutationReceipt,
    NotFoundError,
    OperationOutcome,
    SchemaVersionError,
    StaleWriteError,
    StorageError,
    ValidationError,
)
from memory_system import schema


class TimestampTests(unittest.TestCase):
    def test_format_is_fixed_width_utc(self):
        stamp = schema.format_timestamp(datetime(2030, 1, 1, 12, 0, 0, tzinfo=timezone.utc))
        self.assertEqual(stamp, "2030-01-01T12:00:00.000000Z")
        self.assertEqual(len(stamp), schema.TIMESTAMP_LENGTH)

    def test_non_utc_offset_is_converted(self):
        beijing = timezone(timedelta(hours=8))
        stamp = schema.format_timestamp(datetime(2030, 1, 1, 20, 0, 0, tzinfo=beijing))
        self.assertEqual(stamp, "2030-01-01T12:00:00.000000Z")

    def test_naive_datetime_rejected(self):
        with self.assertRaises(ValidationError):
            schema.format_timestamp(datetime(2030, 1, 1, 12, 0, 0))

    def test_iso_string_with_offset_normalized(self):
        self.assertEqual(
            schema.normalize_timestamp("2030-01-01T20:00:00+08:00"),
            "2030-01-01T12:00:00.000000Z",
        )

    def test_offsetless_string_rejected(self):
        with self.assertRaises(ValidationError):
            schema.normalize_timestamp("2030-01-01T12:00:00")

    def test_garbage_rejected(self):
        for bad in ("August 2026", "", 123, None):
            with self.assertRaises(ValidationError):
                schema.normalize_timestamp(bad)

    def test_lexical_order_matches_time_order(self):
        earlier = schema.format_timestamp(datetime(2030, 1, 1, tzinfo=timezone.utc))
        later = schema.format_timestamp(datetime(2030, 1, 2, tzinfo=timezone.utc))
        self.assertLess(earlier, later)

    def test_roundtrip(self):
        stamp = "2030-06-15T08:30:45.123456Z"
        self.assertEqual(schema.format_timestamp(schema.parse_timestamp(stamp)), stamp)


class TextAndHashTests(unittest.TestCase):
    def test_normalization_unifies_line_endings_and_trims(self):
        a = "  十分是 University A 学生。\r\n"
        b = "十分是 University A 学生。\n"
        self.assertEqual(schema.normalize_text(a), schema.normalize_text(b))
        self.assertEqual(schema.hash_text(a), schema.hash_text(b))

    def test_nfc_normalization(self):
        composed = "caf\u00e9"          # é as one codepoint
        decomposed = "cafe\u0301"       # e + combining accent
        self.assertEqual(schema.hash_text(composed), schema.hash_text(decomposed))

    def test_hash_is_sha256_hex(self):
        digest = schema.hash_text("hello")
        self.assertEqual(len(digest), 64)
        int(digest, 16)  # must be valid hex

    def test_internal_wording_preserved(self):
        self.assertNotEqual(schema.hash_text("a b"), schema.hash_text("ab"))


class UuidTests(unittest.TestCase):
    def test_valid_uuid_canonicalized(self):
        self.assertEqual(
            schema.validate_uuid("00000000-0000-4000-8000-000000000001"),
            "00000000-0000-4000-8000-000000000001",
        )

    def test_invalid_uuid_rejected(self):
        for bad in ("not-a-uuid", "", 42, None):
            with self.assertRaises(ValidationError):
                schema.validate_uuid(bad)


class MetadataJsonTests(unittest.TestCase):
    def test_none_becomes_empty_object(self):
        self.assertEqual(schema.validate_metadata_json(None), "{}")

    def test_object_canonicalized_with_sorted_keys(self):
        self.assertEqual(
            schema.validate_metadata_json({"b": 1, "a": 2}), '{"a":2,"b":1}'
        )

    def test_non_object_rejected(self):
        for bad in ([1, 2], "text", 5):
            with self.assertRaises(ValidationError):
                schema.validate_metadata_json(bad)

    def test_credential_like_keys_rejected(self):
        for key in ("password", "API_KEY", "Token", "secret"):
            with self.assertRaises(ValidationError):
                schema.validate_metadata_json({key: "x"})

    def test_nested_credential_like_keys_rejected(self):
        nested_cases = [
            {"ctx": {"api_key": "sk-nested"}},
            {"items": [{"token": "abc"}]},
            {"outer": {"inner": {"private_key": "x"}}},
        ]
        for payload in nested_cases:
            with self.assertRaises(ValidationError, msg=payload):
                schema.validate_metadata_json(payload)

    def test_harmless_nested_objects_accepted(self):
        text = schema.validate_metadata_json({"ctx": {"topic": "paper", "page": 3}})
        self.assertIn("topic", text)

    def test_oversize_metadata_rejected(self):
        with self.assertRaises(ValidationError):
            schema.validate_metadata_json({"blob": "x" * schema.MAX_METADATA_JSON_BYTES})


class ConfidenceTests(unittest.TestCase):
    def test_bounds(self):
        self.assertEqual(schema.validate_confidence(0), 0.0)
        self.assertEqual(schema.validate_confidence(1), 1.0)
        self.assertEqual(schema.validate_confidence(0.85), 0.85)
        self.assertIsNone(schema.validate_confidence(None))
        for bad in (-0.1, 1.1, "high", True):
            with self.assertRaises(ValidationError):
                schema.validate_confidence(bad)


class ModelImmutabilityTests(unittest.TestCase):
    def test_actor_context_is_frozen(self):
        actor = ActorContext(actor_type="owner", actor_id="test-owner")
        with self.assertRaises(dataclasses.FrozenInstanceError):
            actor.actor_type = "system"

    def test_receipt_is_frozen(self):
        receipt = MutationReceipt(
            transaction_id="t", command_fingerprint="f",
            committed_at="2030-01-01T12:00:00.000000Z",
            outcomes=(OperationOutcome("create", "memory", "m1", 1),),
        )
        with self.assertRaises(dataclasses.FrozenInstanceError):
            receipt.transaction_id = "changed"
        with self.assertRaises(dataclasses.FrozenInstanceError):
            receipt.outcomes[0].target_id = "changed"

    def test_receipt_outcome_filtering(self):
        receipt = MutationReceipt(
            transaction_id="t", command_fingerprint="f",
            committed_at="2030-01-01T12:00:00.000000Z",
            outcomes=(
                OperationOutcome("create", "memory", "m1", 1),
                OperationOutcome("create", "memory_source", "b1", None),
            ),
        )
        self.assertEqual(receipt.outcome_ids("memory"), ("m1",))
        self.assertEqual(receipt.outcome_ids("memory_source"), ("b1",))


class ErrorHierarchyTests(unittest.TestCase):
    def test_all_domain_errors_share_one_base(self):
        for err in (ValidationError, NotFoundError, AuthorizationError,
                    StaleWriteError, ConflictError, DependencyError,
                    DuplicateCommandError, SchemaVersionError, StorageError):
            self.assertTrue(issubclass(err, MemorySystemError))
            self.assertTrue(issubclass(err, Exception))


if __name__ == "__main__":
    unittest.main()
