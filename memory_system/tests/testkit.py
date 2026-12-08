"""Shared deterministic fixtures for the memory_system tests.

Everything here is synthetic: fictional owner/agents, fixed clocks,
predictable UUIDs, and temporary SQLite files that are deleted afterward.
No test may ever open a host's real memory database.

Not collected by unittest discovery (filename does not start with `test`).
"""

import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

from memory_system import ActorContext, MemoryStore, initialize_database

# Fixed far-future test epoch so tests never depend on the real clock.
TEST_EPOCH = datetime(2030, 1, 1, 12, 0, 0, tzinfo=timezone.utc)

OWNER = ActorContext(actor_type="owner", actor_id="test-owner")
SYSTEM = ActorContext(actor_type="system", actor_id="memory_writer")
MIGRATION = ActorContext(actor_type="migration", actor_id="migration_0_to_1")
# Two fictional LLM agents authenticated by a host (narrowest rights).
AGENT_A = ActorContext(actor_type="agent", actor_id="agent-a")
AGENT_B = ActorContext(actor_type="agent", actor_id="agent-b")
# An LLM is never a valid actor; used to prove rejection.
LLM_IMPOSTER = ActorContext(actor_type="llm", actor_id="extractor_model")


class FixedClock:
    """Deterministic clock. Each tick advances by one second by default."""

    def __init__(self, start: datetime = TEST_EPOCH) -> None:
        self.current = start

    def __call__(self) -> datetime:
        return self.current

    def tick(self, seconds: float = 1.0) -> datetime:
        self.current = self.current + timedelta(seconds=seconds)
        return self.current


class SequentialUuids:
    """Predictable, valid, strictly increasing UUID factory."""

    def __init__(self, prefix: str = "00000000-0000-4000-8000") -> None:
        self._prefix = prefix
        self._counter = 0

    def __call__(self) -> str:
        self._counter += 1
        return f"{self._prefix}-{self._counter:012d}"


def command_id(n: int) -> str:
    """Deterministic command/transaction IDs for idempotency tests."""
    return f"11111111-0000-4000-8000-{n:012d}"


class MemoryV2Fixture:
    """One temporary database + opened store, torn down completely."""

    def __init__(self):
        self.tmpdir = tempfile.TemporaryDirectory(prefix="memory_v2_test_")
        self.db_path = os.path.join(self.tmpdir.name, "synthetic_memory.sqlite3")
        self.clock = FixedClock()
        self.uuids = SequentialUuids()
        initialize_database(self.db_path, clock=self.clock, uuid_factory=self.uuids)
        self.store = MemoryStore(self.db_path, clock=self.clock,
                                 uuid_factory=self.uuids).open()

    def close(self) -> None:
        self.store.close()
        self.tmpdir.cleanup()

    # ------------------------------------------------------------------
    # Convenience creators for the synthetic world
    # ------------------------------------------------------------------

    def make_source(self, cmd: str, content: str = "Test-Owner studies at University A.",
                    actor=None, **kwargs) -> str:
        defaults = dict(source_type="conversation", speaker_role="user",
                        channel="web", conversation_id="owner_main")
        defaults.update(kwargs)
        receipt = self.store.create_source(actor or OWNER, cmd, content=content,
                                           **defaults)
        return receipt.outcome_ids("source")[0]

    def make_memory(self, cmd: str, source_id: str,
                    text: str = "Test-Owner currently studies at University A.",
                    actor=None, **kwargs) -> str:
        defaults = dict(
            memory_type="semantic", subject_type="user", subject_id="test-owner",
            attributed_to="user", scope_type="shared",
            content_mode="factual", epistemic_status="asserted",
            event_status="not_applicable",
            evidence=[(source_id, "primary")],
        )
        defaults.update(kwargs)
        receipt = self.store.create_memory(actor or OWNER, cmd, text=text, **defaults)
        return receipt.outcome_ids("memory")[0]

    def source_and_memory(self, cmd_source: str, cmd_memory: str, **memory_kwargs):
        source_id = self.make_source(cmd_source)
        memory_id = self.make_memory(cmd_memory, source_id, **memory_kwargs)
        return source_id, memory_id


class StoreTestBase(unittest.TestCase):
    """One fresh synthetic database per test, plus deterministic command IDs."""

    def setUp(self):
        self.fx = MemoryV2Fixture()
        self.addCleanup(self.fx.close)
        self.store = self.fx.store
        self._n = 0

    def cmd(self) -> str:
        self._n += 1
        return command_id(self._n)

    def make_pair(self, text_a="Fact A.", text_b="Fact B."):
        source_id = self.fx.make_source(self.cmd())
        a = self.fx.make_memory(self.cmd(), source_id, text=text_a)
        b = self.fx.make_memory(self.cmd(), source_id, text=text_b)
        return source_id, a, b
