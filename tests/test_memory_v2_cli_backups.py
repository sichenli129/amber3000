"""Backup commands: verified copies, listing, pruning per database lineage.

Every test uses a temporary home folder; none touches shared_state/.
Run: python -m unittest discover -s tests -t . -v
"""

import unittest


from tests.memory_v2_clikit import CliTestBase


class BackupCommandTests(CliTestBase):
    def test_backup_list_and_prune(self):
        self.run_cli("init")
        code, out = self.run_cli("backup")
        self.assertEqual(code, 0)
        self.assertIn("verified", out)
        code, out = self.run_cli("backups")
        self.assertIn("manual", out)
        code, out = self.run_cli("prune-backups", "--keep", "0")
        self.assertIn("Removed 1", out)


class BackupLineageCommandTests(CliTestBase):
    """Round 2, R5.1: manual pruning and the approve warning only consider
    backups of the current database, never a previous one (after start-over)."""

    def test_unattended_backup_never_prunes(self):
        # Round 2, R5.2: `backup` runs without the console gate, so it must not
        # delete anything; pruning stays behind the gate (prune-backups).
        from datetime import datetime, timezone
        from memory_system import backup_database, list_backups
        self.run_cli("init")
        for minute in range(10):
            backup_database(self.paths.database, self.paths.backups,
                            clock=lambda m=minute: datetime(2030, 1, 1, 12, m,
                                                            tzinfo=timezone.utc))
        code, out = self.run_cli("backup", human=False)
        self.assertEqual(code, 0)
        self.assertEqual(len(list_backups(self.paths.backups, self.paths.database)), 11)
        self.assertNotIn("Removed", out)

    def test_prune_and_warning_ignore_a_previous_database(self):
        self.run_cli("init")
        self.run_cli("backup", "--label", "old-db")
        self.run_cli("start-over", "--confirm", "START OVER")
        self.run_cli("init")
        self.run_cli("backup", "--label", "new-db")
        mem, req = self.seed_request(action="hard_delete")
        code, out = self.run_cli("approve", req.id, "--reason", "x", answer="no")
        self.assertIn("1 backup(s) still contain this memory", out)
        code, out = self.run_cli("prune-backups", "--keep", "0")
        self.assertIn("Removed 1 backup(s)", out)
        code, out = self.run_cli("backups")
        self.assertIn("old-db", out)
        self.assertNotIn("new-db", out)


if __name__ == "__main__":
    unittest.main()
