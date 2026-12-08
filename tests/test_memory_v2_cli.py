"""amber3000's Memory v2 wiring: paths, switch, identity, lifecycle commands.

Every test uses a temporary home folder; none touches shared_state/.
Run: python -m unittest discover -s tests -t . -v
"""

import os
import unittest
from unittest import mock

from core.memory_v2 import settings
from core.memory_v2.cli import main
from core.memory_v2.identity import cli_owner_actor, shard_agent_actor
from core.memory_v2.paths import DEFAULT_HOME, resolve_paths
from memory_system import inspect_launch
from tests.memory_v2_clikit import CliTestBase, FakeConsole


class PathsAndIdentityTests(CliTestBase):
    def test_paths_live_together_in_home(self):
        self.assertEqual(os.path.basename(self.paths.database), "memory_v2.sqlite3")
        self.assertEqual(os.path.basename(self.paths.certificate), "memory_v2.launch.json")
        self.assertEqual(os.path.basename(self.paths.settings), "memory_v2_settings.json")
        self.assertEqual(os.path.basename(self.paths.backups), "memory_v2_backups")
        self.assertTrue(DEFAULT_HOME.endswith("shared_state"))

    def test_home_env_redirects_but_explicit_home_wins(self):
        os.environ["AMBER_MEMORY_V2_HOME"] = os.path.join(self.tmp.name, "elsewhere")
        self.assertTrue(resolve_paths().home.endswith("elsewhere"))
        self.assertEqual(resolve_paths(self.home).home, os.path.abspath(self.home))

    def test_identity(self):
        self.assertEqual((cli_owner_actor().actor_type, cli_owner_actor().actor_id),
                         ("owner", "owner"))
        ivy = shard_agent_actor("Ivy")
        self.assertEqual((ivy.actor_type, ivy.actor_id), ("agent", "Ivy"))


class SwitchTests(CliTestBase):
    def test_default_off_and_garbage_reads_off(self):
        self.assertFalse(settings.is_enabled(self.paths))
        os.makedirs(self.home)
        with open(self.paths.settings, "w", encoding="utf-8") as fh:
            fh.write("{garbled")
        self.assertFalse(settings.is_enabled(self.paths))
        with open(self.paths.settings, "w", encoding="utf-8") as fh:
            fh.write('{"enabled": "yes"}')  # only literal true counts
        self.assertFalse(settings.is_enabled(self.paths))

    def test_enable_disable_and_kill_switch_only_turns_off(self):
        settings.set_enabled(self.paths, True)
        self.assertTrue(settings.is_enabled(self.paths))
        os.environ["AMBER_MEMORY_V2"] = "off"
        self.assertFalse(settings.is_enabled(self.paths))
        os.environ["AMBER_MEMORY_V2"] = "on"  # the environment cannot force ON
        settings.set_enabled(self.paths, False)
        self.assertFalse(settings.is_enabled(self.paths))

    def test_integration_needs_enabled_and_healthy(self):
        settings.set_enabled(self.paths, True)
        self.assertFalse(settings.integration_allowed(self.paths))  # not born
        self.run_cli("init")
        self.assertTrue(settings.integration_allowed(self.paths))
        settings.set_enabled(self.paths, False)
        self.assertFalse(settings.integration_allowed(self.paths))


class LifecycleCommandTests(CliTestBase):
    def test_status_before_birth_creates_nothing(self):
        code, out = self.run_cli("status")
        self.assertEqual(code, 0)
        self.assertIn("not_born", out)
        self.assertFalse(os.path.exists(self.paths.database))

    def test_init_then_status_then_idempotent_init(self):
        code, out = self.run_cli("init")
        self.assertEqual(code, 0)
        self.assertIn("created (empty)", out)
        self.assertTrue(os.path.exists(self.paths.certificate))
        code, out = self.run_cli("status")
        self.assertIn("healthy", out)
        self.assertIn("Switch:       OFF", out)
        self.assertIn("Memories:     0 stored, 0 current", out)
        code, out = self.run_cli("init")
        self.assertIn("Already initialized", out)

    def test_missing_database_is_reported_not_recreated(self):
        self.run_cli("init")
        os.remove(self.paths.database)
        code, out = self.run_cli("init")
        self.assertEqual(code, 1)
        self.assertIn("missing", out)
        self.assertFalse(os.path.exists(self.paths.database))
        code, out = self.run_cli("status")
        self.assertEqual(code, 1)

    def test_start_over_needs_exact_confirmation(self):
        self.run_cli("init")
        code, out = self.run_cli("start-over", "--confirm", "yes")
        self.assertEqual(code, 1)
        self.assertEqual(inspect_launch(self.paths.database).state, "healthy")
        code, out = self.run_cli("start-over", "--confirm", "START OVER")
        self.assertEqual(code, 0)
        self.assertIn("nothing was deleted", out)
        self.assertEqual(inspect_launch(self.paths.database).state, "not_born")

    def test_health_and_upgrade_on_fresh_database(self):
        self.run_cli("init")
        code, out = self.run_cli("health")
        self.assertEqual(code, 0)
        self.assertIn("Health: OK", out)
        code, out = self.run_cli("upgrade")
        self.assertIn("Nothing changed", out)

    def test_status_counts_are_labelled_honestly(self):
        # Review finding L7: the label claimed "excluding soft-deleted" while
        # other hidden kinds were excluded too.
        self.run_cli("init")
        mem, req = self.seed_request()  # one memory, hidden by a pending request
        code, out = self.run_cli("status")
        self.assertIn("Memories:     1 stored, 0 current", out)
        self.assertNotIn("excluding soft-deleted", out)

    def test_system_errors_are_reported_not_raised(self):
        # Review finding L8: an OSError produced a raw traceback.
        with open(os.path.join(self.tmp.name, "blocker"), "w") as fh:
            fh.write("a file where the home folder should be")
        self.home = os.path.join(self.tmp.name, "blocker")
        code, out = self.run_cli("init")
        self.assertEqual(code, 1)
        self.assertIn("Error (", out)

    def test_main_does_not_reconfigure_process_stdout(self):
        fake_stdout = mock.Mock()
        with mock.patch("sys.stdout", fake_stdout):
            main(["status"], home=self.home, console=FakeConsole())
        fake_stdout.reconfigure.assert_not_called()

    def test_check_ids_reports_rule_violations_read_only(self):
        # Round 2, R1: a read-only check the owner runs before the identifier
        # rules are tightened. Reports ids and field names, never the text.
        self.run_cli("init")
        code, out = self.run_cli("check-ids", human=False)
        self.assertEqual(code, 0)
        self.assertIn("No rows break", out)
        mem, req = self.seed_request()
        import sqlite3
        conn = sqlite3.connect(self.paths.database)
        try:
            conn.execute("UPDATE memories SET subject_id = 'owner HIV note' WHERE id = ?",
                         (mem,))
            conn.commit()
        finally:
            conn.close()
        code, out = self.run_cli("check-ids", human=False)
        self.assertEqual(code, 1)
        self.assertIn(f"memories  {mem}  subject_id", out)
        self.assertNotIn("HIV", out)

    def test_health_refuses_when_not_born(self):
        code, out = self.run_cli("health")
        self.assertEqual(code, 1)
        self.assertIn("not healthy", out)


if __name__ == "__main__":
    unittest.main()
