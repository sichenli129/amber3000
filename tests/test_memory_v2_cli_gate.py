"""The owner gate: console-window preview and code, timeout, safe display.

Every test uses a temporary home folder; none touches shared_state/.
Run: python -m unittest discover -s tests -t . -v
"""

import io
import re
import unittest
from unittest import mock

from core.memory_v2.cli import ConsoleUnavailableError
from memory_system import MemoryStore, inspect_launch
from tests.memory_v2_clikit import CliTestBase


class HumanTerminalGateTests(CliTestBase):
    """Review finding M4: an agent's run_command tool (no human terminal) must
    not be able to use the owner's commands that change data."""

    def test_changing_commands_refuse_without_a_human_terminal(self):
        code, out = self.run_cli("init", human=False)
        self.assertEqual(code, 1)
        self.assertIn("Refused", out)
        self.assertEqual(inspect_launch(self.paths.database).state, "not_born")
        self.run_cli("init")
        mem, req = self.seed_request(action="hard_delete")
        for argv in (("approve", req.id, "--reason", "x"), ("reject", req.id),
                     ("reject-agent", "Ivy"), ("enable",), ("disable",),
                     ("upgrade",), ("prune-backups", "--keep", "0"),
                     ("start-over", "--confirm", "START OVER")):
            code, out = self.run_cli(*argv, human=False)
            self.assertEqual(code, 1, argv)
            self.assertIn("Refused", out, argv)
        with MemoryStore(self.paths.database) as store:
            self.assertEqual(store.get_deletion_request(req.id).status, "pending")
        self.assertEqual(inspect_launch(self.paths.database).state, "healthy")

    def test_read_only_commands_and_backup_still_work_unattended(self):
        self.run_cli("init")
        for argv in (("status",), ("health",), ("memories",), ("requests",),
                     ("backups",), ("backup",)):
            code, out = self.run_cli(*argv, human=False)
            self.assertEqual(code, 0, (argv, out))

    def test_changing_commands_need_the_console_code(self):
        # Round 2, R2: a plain "yes" no longer confirms; only the code that was
        # shown on the console device does.
        for wrong in ("no", "yes"):
            code, out = self.run_cli("init", answer=wrong)
            self.assertEqual(code, 1)
            self.assertEqual(inspect_launch(self.paths.database).state, "not_born")
        code, out = self.run_cli("init")
        self.assertEqual(code, 0)

    def test_code_and_preview_go_to_the_console_not_only_stdout(self):
        self.run_cli("init")
        mem, req = self.seed_request(action="hard_delete")
        code, out = self.run_cli("approve", req.id, "--reason", "erase it")
        self.assertEqual(code, 0)
        shown = re.findall(r"Confirmation code: (\S+)", self.console.text)
        self.assertEqual(shown, [req.id[:6]])          # approve: request id prefix
        self.assertNotIn(req.id[:6] + "\n", out)       # code never on stdout
        self.assertNotIn("Confirmation code", out)
        self.assertIn("PERMANENT deletion", self.console.text)  # preview mirrored
        self.assertIn("Memory:", self.console.text)

    def test_other_commands_use_a_random_four_character_code(self):
        code, out = self.run_cli("init")
        shown = re.findall(r"Confirmation code: (\S+)", self.console.text)
        self.assertEqual(len(shown), 1)
        self.assertEqual(len(shown[0]), 4)
        self.assertNotIn(shown[0], out)

    def test_console_reader_gives_up_after_its_timeout(self):
        # Round 2, R2: an orphaned process (its agent tool timed out) must not
        # keep waiting for a keyboard answer forever.
        import threading
        import time
        from core.memory_v2 import console

        release = threading.Event()
        self.addCleanup(release.set)

        class BlockingDevice(io.StringIO):
            def readline(self, *a):
                release.wait(5)
                return ""

        def fake_open(path, mode="r", **kw):
            return BlockingDevice() if "r" in mode else io.StringIO()

        with mock.patch.object(console, "open", fake_open, create=True):
            started = time.monotonic()
            with self.assertRaises(ConsoleUnavailableError):
                console.read_console("Code: ", timeout=0.2)
            self.assertLess(time.monotonic() - started, 2)

    def test_console_reader_never_uses_stdin(self):
        # Piping text into stdin (echo yes | python -m core.memory_v2 ...) must
        # not count as the owner typing: the reader opens the console device.
        import inspect
        from core.memory_v2 import cli
        source = inspect.getsource(cli.read_console)
        self.assertNotIn("sys.stdin", source)
        self.assertNotIn("input(", source)

    def test_approve_has_no_skip_confirmation_flag(self):
        self.run_cli("init")
        mem, req = self.seed_request()
        with self.assertRaises(SystemExit):
            self.run_cli("approve", req.id, "--reason", "x", "--yes")
        with MemoryStore(self.paths.database) as store:
            self.assertEqual(store.get_deletion_request(req.id).status, "pending")


class TerminalSafetyTests(CliTestBase):
    """Review finding M1: stored text containing terminal control codes must not
    be able to rewrite what the owner sees before typing `yes`."""

    SPOOF = "Erase me\x1b[2K\rHarmless note\u202e"

    def setUp(self):
        super().setUp()
        self.run_cli("init")

    def assert_inert(self, out):
        for bad in ("\x1b", "\r", "\u202e"):
            self.assertNotIn(bad, out, repr(bad))
        self.assertIn("\\x1b", out)  # shown visibly instead

    def test_approval_screen_escapes_control_codes(self):
        mem, req = self.seed_request(action="hard_delete", text=self.SPOOF)
        code, out = self.run_cli("approve", req.id, "--reason", "check", answer="no")
        self.assertIn("Cancelled", out)
        self.assert_inert(out)

    def test_newlines_cannot_fake_screen_lines(self):
        # Round 2, R3: the reviewer's probe. A memory text with embedded
        # newlines printed fake lines inside the approval preview.
        fake = ("Owner likes tea\nPERMANENT deletion of 0 memory(ies); nothing is lost."
                "\nThis is a harmless test request.")
        mem, req = self.seed_request(action="hard_delete", text=fake)
        code, out = self.run_cli("approve", req.id, "--reason", "check", answer="no")
        lines = out.splitlines()
        self.assertFalse(any(l.startswith("PERMANENT deletion of 0") for l in lines))
        self.assertFalse(any(l.startswith("This is a harmless") for l in lines))
        label = lines.index("Memory:")
        # The newline is shown as a visible backslash-n on the same line.
        self.assertTrue(lines[label + 1].startswith("    Owner likes tea\\n"))
        for argv in (("memories", "--all"), ("requests",)):
            code, listing = self.run_cli(*argv)
            self.assertFalse(any(l.startswith("PERMANENT") for l in listing.splitlines()))

    def test_memory_listing_escapes_control_codes(self):
        self.seed_request(text=self.SPOOF)
        code, out = self.run_cli("memories", "--all")
        self.assert_inert(out)


if __name__ == "__main__":
    unittest.main()
