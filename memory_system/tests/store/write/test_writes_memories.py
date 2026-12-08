"""Creating memories and their evidence (provenance) bridges.

All data is synthetic.
Run (from the folder that contains memory_system/):
    python -m unittest discover -s memory_system/tests -t . -v
"""

import unittest
from unittest import mock

from memory_system import (
    ConflictError,
    NotFoundError,
    ValidationError,
)
from memory_system.store import MemoryStore
from memory_system.tests.testkit import (
    OWNER,
    StoreTestBase,
)


class MemoryCreationTests(StoreTestBase):
    def test_valid_semantic_memory(self):
        source_id, memory_id = self.fx.source_and_memory(self.cmd(), self.cmd())
        memory = self.store.get_memory(memory_id)
        self.assertEqual(memory.memory_type, "semantic")
        self.assertEqual(memory.row_version, 1)
        self.assertEqual(memory.approval_state, "not_required")
        self.assertEqual(len(memory.content_hash), 64)
        bridges = self.store.list_memory_sources(memory_id)
        self.assertEqual(len(bridges), 1)
        self.assertEqual(bridges[0].source_id, source_id)
        self.assertEqual(bridges[0].evidence_role, "primary")

    def test_valid_episodic_memory_with_event_time(self):
        source_id = self.fx.make_source(self.cmd())
        memory_id = self.fx.make_memory(
            self.cmd(), source_id,
            text="On 2030-01-01 Test-Owner said the flight was delayed.",
            memory_type="episodic", event_status="completed",
            event_at="2030-01-01T10:00:00+00:00", event_time_precision="minute",
        )
        memory = self.store.get_memory(memory_id)
        self.assertEqual(memory.event_at, "2030-01-01T10:00:00.000000Z")
        self.assertEqual(memory.event_time_precision, "minute")

    def test_procedural_memory_starts_pending(self):
        source_id = self.fx.make_source(self.cmd())
        memory_id = self.fx.make_memory(
            self.cmd(), source_id,
            text="Read subsystem documentation before editing.",
            memory_type="procedural", subject_type="agent", subject_id="agent-a",
            attributed_to="assistant",
        )
        memory = self.store.get_memory(memory_id)
        self.assertEqual(memory.approval_state, "pending")
        self.assertIsNone(memory.approved_by)
        self.assertIsNone(memory.approved_at)

    def test_unknown_event_time_precision_preserved(self):
        source_id = self.fx.make_source(self.cmd())
        memory_id = self.fx.make_memory(
            self.cmd(), source_id, text="Test-Owner started at University A once.",
            memory_type="episodic", event_status="completed",
            event_time_precision="unknown",
        )
        memory = self.store.get_memory(memory_id)
        self.assertIsNone(memory.event_at)      # no fabricated date
        self.assertEqual(memory.event_time_precision, "unknown")

    def test_text_normalized_and_hashed(self):
        source_id = self.fx.make_source(self.cmd())
        memory_id = self.fx.make_memory(self.cmd(), source_id,
                                        text="  Fact with spaces.\r\n")
        memory = self.store.get_memory(memory_id)
        self.assertEqual(memory.text, "Fact with spaces.")

    def test_invalid_memory_inputs_rejected(self):
        source_id = self.fx.make_source(self.cmd())
        base = dict(
            text="Valid text.", memory_type="semantic", subject_type="user",
            subject_id="test-owner", attributed_to="user", scope_type="shared",
            content_mode="factual", epistemic_status="asserted",
            event_status="not_applicable", evidence=[(source_id, "primary")],
        )
        bad_variants = [
            {"text": "   "},
            {"memory_type": "banana"},
            {"subject_type": "stranger"},
            {"attributed_to": "ghost"},
            {"scope_type": "public"},
            {"content_mode": "sarcastic"},
            {"epistemic_status": "true"},
            {"event_status": "done"},
            {"extraction_confidence": 1.5},
            {"extraction_confidence": -0.1},
            # shared must not carry agent_id
            {"agent_id": "agent-a"},
            # agent_private requires agent_id
            {"scope_type": "agent_private"},
            # impossible time ordering
            {"event_at": "2030-01-02T00:00:00+00:00",
             "event_end_at": "2030-01-01T00:00:00+00:00"},
            {"valid_from": "2030-01-02T00:00:00+00:00",
             "valid_until": "2030-01-01T00:00:00+00:00"},
            # concrete precision without event_at
            {"event_time_precision": "month"},
            # expiry before creation
            {"expires_at": "2029-01-01T00:00:00+00:00"},
            # evidence problems
            {"evidence": []},
            {"evidence": [(source_id, "supporting")]},              # no primary
            {"evidence": [(source_id, "primary"), (source_id, "context")]},  # dup
            {"evidence": [("not-a-uuid", "primary")]},
            {"metadata": {"password": "hunter2"}},
        ]
        for overrides in bad_variants:
            kwargs = dict(base)
            kwargs.update(overrides)
            with self.assertRaises(ValidationError, msg=overrides):
                self.store.create_memory(OWNER, self.cmd(), **kwargs)
        # Nothing leaked into the tables.
        self.assertEqual(self.store.list_memories(include_unapproved=True), ())
        self.assertEqual(self.store.list_operations(target_type="memory"), ())

    def test_missing_evidence_source_rejected_with_no_debris(self):
        real = self.fx.make_source(self.cmd())
        ghost = "aaaaaaaa-0000-4000-8000-000000000001"
        with self.assertRaises(NotFoundError):
            self.store.create_memory(
                OWNER, self.cmd(), text="Fact.", memory_type="semantic",
                subject_type="user", subject_id="test-owner", attributed_to="user",
                scope_type="shared", content_mode="factual",
                epistemic_status="asserted", event_status="not_applicable",
                evidence=[(real, "primary"), (ghost, "supporting")],
            )
        # The whole transaction rolled back: no memory, no bridges, no audit.
        self.assertEqual(self.store.list_memories(include_unapproved=True), ())
        self.assertEqual(self.store.list_source_memories(real), ())
        self.assertEqual(self.store.list_operations(target_type="memory"), ())
        self.assertEqual(self.store.list_operations(target_type="memory_source"), ())

    def test_mid_transaction_failure_rolls_back_everything(self):
        source_id = self.fx.make_source(self.cmd())
        original = MemoryStore._insert_operation
        calls = {"n": 0}

        def sabotage(store_self, txn, *args, **kwargs):
            calls["n"] += 1
            if calls["n"] == 2:  # fail while auditing the evidence bridge
                raise RuntimeError("simulated crash inside the transaction")
            return original(store_self, txn, *args, **kwargs)

        with mock.patch.object(MemoryStore, "_insert_operation", sabotage):
            with self.assertRaises(RuntimeError):
                self.store.create_memory(
                    OWNER, self.cmd(), text="Fact.", memory_type="semantic",
                    subject_type="user", subject_id="test-owner",
                    attributed_to="user", scope_type="shared",
                    content_mode="factual", epistemic_status="asserted",
                    event_status="not_applicable",
                    evidence=[(source_id, "primary")],
                )
        self.assertEqual(self.store.list_memories(include_unapproved=True), ())
        self.assertEqual(self.store.list_source_memories(source_id), ())
        self.assertEqual(self.store.list_operations(target_type="memory"), ())

    def test_creation_transaction_is_fully_audited(self):
        s1 = self.fx.make_source(self.cmd())
        s2 = self.fx.make_source(self.cmd(), content="Supporting synthetic paper.")
        cmd = self.cmd()
        receipt = self.store.create_memory(
            OWNER, cmd, text="Protein Y may regulate process Z.",
            memory_type="semantic", subject_type="topic", subject_id="protein_y",
            attributed_to="document", scope_type="shared",
            content_mode="factual", epistemic_status="hypothesis",
            event_status="not_applicable",
            evidence=[(s1, "primary"), (s2, "supporting")],
        )
        ops = self.store.list_operations(transaction_id=cmd)
        self.assertEqual(len(ops), 3)  # memory + two bridges
        self.assertTrue(all(op.transaction_id == cmd for op in ops))
        self.assertTrue(all(op.command_fingerprint == receipt.command_fingerprint
                            for op in ops))
        self.assertTrue(all(op.occurred_at == receipt.committed_at for op in ops))
        # Audit snapshots never contain the memory text.
        for op in ops:
            if op.after_json:
                self.assertNotIn("Protein Y", op.after_json)


class ProvenanceTests(StoreTestBase):
    def test_one_source_supports_several_memories(self):
        source_id = self.fx.make_source(
            self.cmd(), content="I graduated from University R and now study at University A.")
        m1 = self.fx.make_memory(self.cmd(), source_id,
                                 text="Test-Owner graduated from University R.")
        m2 = self.fx.make_memory(self.cmd(), source_id,
                                 text="Test-Owner currently studies at University A.")
        linked = {m.id for m in self.store.list_source_memories(source_id)}
        self.assertEqual(linked, {m1, m2})

    def test_one_memory_uses_several_sources_with_roles(self):
        s_primary = self.fx.make_source(self.cmd(), content="Synthetic paper A.")
        s_support = self.fx.make_source(self.cmd(), content="Synthetic paper B.")
        s_contra = self.fx.make_source(self.cmd(), content="Synthetic result C disagrees.")
        memory_id = self.fx.make_memory(
            self.cmd(), s_primary, text="Protein Y may regulate process Z.",
            evidence=[(s_primary, "primary"), (s_support, "supporting"),
                      (s_contra, "contradicting")],
        )
        roles = {b.source_id: b.evidence_role
                 for b in self.store.list_memory_sources(memory_id)}
        self.assertEqual(roles, {s_primary: "primary", s_support: "supporting",
                                 s_contra: "contradicting"})

    def test_add_memory_source_and_duplicate_rejected(self):
        source_id, memory_id = self.fx.source_and_memory(self.cmd(), self.cmd())
        extra = self.fx.make_source(self.cmd(), content="Independent confirmation.")
        self.store.add_memory_source(
            OWNER, self.cmd(), memory_id=memory_id, source_id=extra,
            evidence_role="supporting", expected_version=1,
        )
        self.assertEqual(len(self.store.list_memory_sources(memory_id)), 2)
        self.assertEqual(self.store.get_memory(memory_id).row_version, 2)
        with self.assertRaises(ConflictError):
            self.store.add_memory_source(
                OWNER, self.cmd(), memory_id=memory_id, source_id=extra,
                evidence_role="context", expected_version=2,
            )

    def test_final_primary_source_cannot_be_removed_or_demoted(self):
        source_id, memory_id = self.fx.source_and_memory(self.cmd(), self.cmd())
        with self.assertRaises(ValidationError):
            self.store.remove_memory_source(
                OWNER, self.cmd(), memory_id=memory_id, source_id=source_id,
                expected_version=1, reason="trying to orphan the memory",
            )
        with self.assertRaises(ValidationError):
            self.store.change_evidence_role(
                OWNER, self.cmd(), memory_id=memory_id, source_id=source_id,
                new_role="supporting", expected_version=1,
            )
        self.assertEqual(
            self.store.list_memory_sources(memory_id)[0].evidence_role, "primary"
        )

    def test_primary_replacement_after_adding_second_primary(self):
        source_id, memory_id = self.fx.source_and_memory(self.cmd(), self.cmd())
        replacement = self.fx.make_source(self.cmd(), content="Better evidence.")
        self.store.add_memory_source(
            OWNER, self.cmd(), memory_id=memory_id, source_id=replacement,
            evidence_role="primary", expected_version=1,
        )
        self.store.remove_memory_source(
            OWNER, self.cmd(), memory_id=memory_id, source_id=source_id,
            expected_version=2, reason="replaced by better primary evidence",
        )
        bridges = self.store.list_memory_sources(memory_id)
        self.assertEqual([(b.source_id, b.evidence_role) for b in bridges],
                         [(replacement, "primary")])

    def test_evidence_role_change_is_audited(self):
        s1 = self.fx.make_source(self.cmd())
        s2 = self.fx.make_source(self.cmd(), content="Second synthetic account.")
        memory_id = self.fx.make_memory(
            self.cmd(), s1, evidence=[(s1, "primary"), (s2, "context")])
        cmd = self.cmd()
        self.store.change_evidence_role(
            OWNER, cmd, memory_id=memory_id, source_id=s2,
            new_role="supporting", expected_version=1,
        )
        ops = self.store.list_operations(transaction_id=cmd,
                                         target_type="memory_source")
        self.assertEqual(len(ops), 1)
        self.assertEqual(ops[0].before(), {"evidence_role": "context"})
        self.assertEqual(ops[0].after(), {"evidence_role": "supporting"})


if __name__ == "__main__":
    unittest.main()
