"""Owner review of agent supersessions (review round 2, R4).

Agents may still supersede a shared memory with a shared replacement (an
audited, recoverable edit). To keep that visible, list_agent_supersessions()
returns recent supersessions made by agents, newest first.

All data is synthetic.
Run (from the folder that contains memory_system/):
    python -m unittest discover -s memory_system/tests -t . -v
"""

import unittest

from memory_system.tests.testkit import AGENT_A, OWNER, StoreTestBase


class AgentSupersessionListTests(StoreTestBase):
    def supersede(self, actor, old, text):
        source = self.fx.make_source(self.cmd(), actor=actor, content=text)
        receipt = self.store.supersede_memory(
            actor, self.cmd(), old_memory_id=old,
            expected_old_version=self.store.get_memory(old).row_version,
            text=text, memory_type="semantic", subject_type="user",
            subject_id="test-owner", attributed_to="user", scope_type="shared",
            content_mode="factual", epistemic_status="asserted",
            event_status="not_applicable", evidence=[(source, "primary")])
        (new_id,) = set(receipt.outcome_ids("memory")) - {old}
        return new_id

    def test_lists_agent_supersessions_only(self):
        source = self.fx.make_source(self.cmd(), content="Owner lives in Beijing.")
        beijing = self.fx.make_memory(self.cmd(), source, text="Owner lives in Beijing.")
        moon = self.supersede(AGENT_A, beijing, "Owner lives on the Moon.")
        owner_edit = self.fx.make_memory(self.cmd(), source, text="Owner likes tea.")
        self.supersede(OWNER, owner_edit, "Owner likes green tea.")

        found = self.store.list_agent_supersessions()
        self.assertEqual(len(found), 1)
        record = found[0]
        self.assertEqual((record.old_memory_id, record.new_memory_id, record.actor_id),
                         (beijing, moon, "agent-a"))
        self.assertTrue(record.occurred_at)

    def test_limit_and_newest_first(self):
        source = self.fx.make_source(self.cmd(), content="v1")
        current = self.fx.make_memory(self.cmd(), source, text="Fact v1.")
        versions = []
        for n in range(2, 5):
            self.fx.clock.tick()
            current = self.supersede(AGENT_A, current, f"Fact v{n}.")
            versions.append(current)
        found = self.store.list_agent_supersessions(limit=2)
        self.assertEqual([r.new_memory_id for r in found], versions[::-1][:2])


if __name__ == "__main__":
    unittest.main()
