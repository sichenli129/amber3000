"""Shared helpers for the Memory v2 CLI tests: a fake console window and a
test base with a temporary home (never shared_state/).

Not collected by unittest discovery (file name does not start with `test`).
"""

import io
import os
import re
import tempfile
import unittest
import uuid
from unittest import mock

from core.memory_v2.cli import ConsoleUnavailableError, main
from core.memory_v2.identity import shard_agent_actor
from core.memory_v2.paths import resolve_paths
from memory_system import MemoryStore


class FakeConsole:
    """Stands in for the owner's console window (CONOUT$ / CONIN$).

    answer=None types the confirmation code shown on this console, like the
    owner reading their screen; a string types exactly that; human=False means
    no console is attached (an agent's tool)."""

    def __init__(self, answer=None, human=True):
        self.answer, self.human, self.written = answer, human, []

    def write(self, text):
        if not self.human:
            raise ConsoleUnavailableError("no console")
        self.written.append(text)

    def read_line(self, prompt):
        if not self.human:
            raise ConsoleUnavailableError("no console keyboard")
        self.written.append(prompt)
        if self.answer is not None:
            return self.answer
        codes = re.findall(r"Confirmation code: (\S+)", "".join(self.written))
        return codes[-1] if codes else ""

    @property
    def text(self):
        return "".join(self.written)


class CliTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="amber_memory_v2_cli_")
        self.addCleanup(self.tmp.cleanup)
        self.home = os.path.join(self.tmp.name, "shared_state")
        self.paths = resolve_paths(self.home)
        env = mock.patch.dict(os.environ, {}, clear=False)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("AMBER_MEMORY_V2", None)
        os.environ.pop("AMBER_MEMORY_V2_HOME", None)

    def run_cli(self, *argv, answer=None, human=True):
        """Run the CLI with a fake console. By default the owner types the code
        shown on the console; answer="..." types that text instead;
        human=False simulates no console at all (an agent's tool)."""
        out = io.StringIO()
        self.console = FakeConsole(answer=answer, human=human)
        code = main(list(argv), home=self.home, out=out, console=self.console)
        return code, out.getvalue()

    def seed_request(self, action="soft_delete", text="Synthetic fact to forget."):
        """An agent (Ivy) writes a memory and asks to delete it."""
        ivy = shard_agent_actor("Ivy")
        with MemoryStore(self.paths.database) as store:
            src = store.create_source(ivy, str(uuid.uuid4()),
                                      source_type="conversation", speaker_role="user",
                                      content=text, channel="qq").outcome_ids("source")[0]
            mem = store.create_memory(
                ivy, str(uuid.uuid4()), text=text,
                memory_type="semantic", subject_type="user", subject_id="owner",
                attributed_to="user", scope_type="shared", content_mode="factual",
                epistemic_status="asserted", event_status="not_applicable",
                evidence=[(src, "primary")]).outcome_ids("memory")[0]
            req = store.request_deletion(ivy, str(uuid.uuid4()),
                                         memory_id=mem, action=action,
                                         reason="owner_request")
        return mem, req
