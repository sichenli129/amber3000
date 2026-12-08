"""Creating sources: identity, hashing, channels, validation, audit.

All data is synthetic.
Run (from the folder that contains memory_system/):
    python -m unittest discover -s memory_system/tests -t . -v
"""

import sqlite3
import unittest

from memory_system import ValidationError
from memory_system.store import MemoryStore
from memory_system.tests.testkit import (
    OWNER,
    StoreTestBase,
)


class SourceCreationTests(StoreTestBase):
    def test_create_source_generates_identity_hash_and_times(self):
        receipt = self.store.create_source(
            OWNER, self.cmd(), source_type="conversation", speaker_role="user",
            content="  Test-Owner studies at University A.\r\n", channel="web",
        )
        (source_id,) = receipt.outcome_ids("source")
        source = self.store.get_source(source_id)
        # Content normalized before storage and hashing.
        self.assertEqual(source.content, "Test-Owner studies at University A.")
        self.assertEqual(len(source.content_hash), 64)
        self.assertEqual(source.ingested_at, receipt.committed_at)
        self.assertEqual(source.metadata(), {})

    def test_source_creation_is_audited(self):
        receipt = self.store.create_source(
            OWNER, self.cmd(), source_type="manual_import", speaker_role="document",
            content="Synthetic paper A abstract.",
        )
        ops = self.store.list_operations(transaction_id=receipt.transaction_id)
        self.assertEqual(len(ops), 1)
        self.assertEqual(ops[0].action_type, "create")
        self.assertEqual(ops[0].target_type, "source")
        self.assertEqual(ops[0].actor_type, "owner")
        # Snapshot excludes raw content; only structural fields + hash.
        self.assertNotIn("Synthetic paper A abstract", ops[0].after_json)
        self.assertIn("content_hash", ops[0].after())

    def test_identical_text_creates_two_distinct_sources(self):
        s1 = self.fx.make_source(self.cmd(), content="Same words.")
        s2 = self.fx.make_source(self.cmd(), content="Same words.")
        self.assertNotEqual(s1, s2)
        self.assertEqual(self.store.get_source(s1).content_hash,
                         self.store.get_source(s2).content_hash)

    def test_source_creates_no_memory_automatically(self):
        source_id = self.fx.make_source(self.cmd())
        self.assertEqual(self.store.list_source_memories(source_id), ())
        self.assertEqual(self.store.list_memories(), ())

    def test_invalid_source_inputs_rejected(self):
        cases = [
            dict(source_type="banana", speaker_role="user", content="x"),
            dict(source_type="conversation", speaker_role="narrator", content="x"),
            dict(source_type="conversation", speaker_role="user", content="   "),
            dict(source_type="conversation", speaker_role="user", content="x",
                 channel="QQ"),
            dict(source_type="conversation", speaker_role="user", content="x",
                 occurred_at="not a date"),
            dict(source_type="conversation", speaker_role="user", content="x",
                 metadata={"api_key": "leak"}),
            dict(source_type="conversation", speaker_role="user", content="x",
                 metadata={"ctx": {"api_key": "nested-leak"}}),
            dict(source_type="conversation", speaker_role="user", content="x",
                 metadata=[1, 2]),
        ]
        for kwargs in cases:
            with self.assertRaises(ValidationError, msg=kwargs):
                self.store.create_source(OWNER, self.cmd(), **kwargs)
        self.assertEqual(self.store.list_operations(target_type="source"), ())

    def test_host_chosen_channel_slugs_accepted(self):
        # channel is host vocabulary, not a fixed Amber list.
        for channel in ("web", "qq", "discord", "claude-code", "cli", "team.slack_2"):
            receipt = self.store.create_source(
                OWNER, self.cmd(), source_type="conversation", speaker_role="user",
                content=f"Synthetic message via {channel}.", channel=channel,
            )
            (source_id,) = receipt.outcome_ids("source")
            self.assertEqual(self.store.get_source(source_id).channel, channel)

    def test_malformed_channel_slugs_rejected(self):
        bad = ["QQ", "qq ", " web", "", "-cli", ".x", "we b", "微信", "a/b",
               "x" * 65, 42]
        for channel in bad:
            with self.assertRaises(ValidationError, msg=repr(channel)):
                self.store.create_source(
                    OWNER, self.cmd(), source_type="conversation",
                    speaker_role="user", content="x", channel=channel,
                )
        self.assertEqual(self.store.list_operations(target_type="source"), ())

    def test_sql_check_rejects_malformed_channel_bypassing_store(self):
        # Layered validation: the SQL CHECK holds even without the store.
        source_id = self.fx.make_source(self.cmd())
        conn = sqlite3.connect(self.fx.db_path)
        try:
            conn.row_factory = sqlite3.Row
            row = dict(conn.execute("SELECT * FROM sources WHERE id = ?",
                                    (source_id,)).fetchone())
            # Positive control: the same copied row with a valid slug inserts,
            # so the rejections below are caused by the channel CHECK alone.
            good = dict(row, id=self.fx.uuids(), channel="ok-slug.1")
            conn.execute(f"INSERT INTO sources ({', '.join(good)}) VALUES "
                         f"({', '.join('?' for _ in good)})", tuple(good.values()))
            for channel in ("QQ", "-cli", "we b", "x" * 65):
                row.update(id=self.fx.uuids(), channel=channel)
                cols = ", ".join(row)
                marks = ", ".join("?" for _ in row)
                with self.assertRaises(sqlite3.IntegrityError, msg=channel):
                    conn.execute(f"INSERT INTO sources ({cols}) VALUES ({marks})",
                                 tuple(row.values()))
        finally:
            conn.close()

    def test_no_source_update_api_exists(self):
        # Sources are append-only evidence: the public surface deliberately
        # offers no method to rewrite source content.
        public = {name for name in dir(MemoryStore) if not name.startswith("_")}
        self.assertNotIn("update_source", public)
        self.assertNotIn("correct_source_text", public)


if __name__ == "__main__":
    unittest.main()
