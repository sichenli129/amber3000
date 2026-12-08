"""The owner's upgrade from schema 1 to 2 through the CLI (Stage 4), exactly
the steps in the Stage 4 instructions: status -> backup -> upgrade -> status
-> health. A version-1 database is built in a temporary home (never
shared_state/); the console is the fake one from memory_v2_clikit.
"""

import os
import sqlite3
import unittest
import uuid

from core.memory_v2.identity import cli_owner_actor
from memory_system import schema
from memory_system.lifecycle import migrations
from memory_system.lifecycle.launch import _write_certificate
from memory_system.store import MemoryStore
from tests.memory_v2_clikit import CliTestBase
from unittest import mock


class UpgradeFromVersion1Tests(CliTestBase):
    def setUp(self):
        super().setUp()
        os.makedirs(self.home)
        info = migrations._create_at_version(self.paths.database, 1)
        _write_certificate(self.paths.certificate, database_id=info.database_id,
                           database_path=self.paths.database, created_at=info.created_at)
        owner = cli_owner_actor()
        with mock.patch.object(schema, "SCHEMA_VERSION", 1):
            with MemoryStore(self.paths.database) as store:
                src = store.create_source(owner, str(uuid.uuid4()),
                                          source_type="conversation", speaker_role="user",
                                          content="Synthetic fact.", channel="cli"
                                          ).outcome_ids("source")[0]
                store.create_memory(owner, str(uuid.uuid4()), text="Synthetic fact.",
                                    memory_type="semantic", subject_type="user",
                                    subject_id="owner", attributed_to="user",
                                    scope_type="shared", content_mode="factual",
                                    epistemic_status="asserted",
                                    event_status="not_applicable",
                                    evidence=[(src, "primary")])

    def test_the_documented_owner_steps(self):
        code, out = self.run_cli("status")
        self.assertEqual(code, 1)
        self.assertIn("needs_upgrade", out)
        code, out = self.run_cli("memories")
        self.assertIn("not healthy", out)

        code, out = self.run_cli("backup")
        self.assertEqual(code, 0)

        code, out = self.run_cli("upgrade", human=False)  # never unattended
        self.assertEqual(code, 1)
        code, out = self.run_cli("upgrade")
        self.assertEqual(code, 0)
        self.assertIn("Upgraded to schema version 2", out)
        self.assertIn("Pre-migration backup:", out)

        code, out = self.run_cli("status")
        self.assertEqual(code, 0)
        self.assertIn("healthy", out)
        self.assertIn("1 stored", out)
        code, out = self.run_cli("health")
        self.assertEqual(code, 0)
        code, out = self.run_cli("upgrade")
        self.assertIn("Already at schema version 2", out)

        conn = sqlite3.connect(self.paths.database)
        try:
            self.assertEqual(conn.execute(
                "SELECT schema_version FROM database_metadata").fetchone()[0], 2)
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
