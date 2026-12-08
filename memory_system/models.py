"""Immutable public model objects returned by the memory system.

Every record is a frozen dataclass rebuilt fresh from SQLite rows on each
read. Mutating a returned object is impossible (FrozenInstanceError), and
parsed metadata is returned as a new dict each call, so nothing a caller does
to a returned value can silently change the database.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Optional, Tuple


@dataclass(frozen=True)
class ActorContext:
    """Trusted identity attached to every mutation.

    Constructed by the authenticating adapter (later: the Amber adapter).
    The store enforces what each actor_type may do. An LLM is never a valid
    actor.
    """
    actor_type: str  # 'owner' | 'system' | 'migration'
    actor_id: str    # e.g. 'owner', 'memory_writer', 'migration_0_to_1'


@dataclass(frozen=True)
class SupersessionRecord:
    """One supersession made by an agent, for owner review (newest first)."""
    old_memory_id: str
    new_memory_id: str
    actor_id: str
    occurred_at: str


@dataclass(frozen=True)
class HealthReport:
    """Result of MemoryStore.verify_invariants(). Problems name record ids
    and rule names only; they never contain memory text or source content."""
    ok: bool
    problems: Tuple[str, ...]
    counts: Tuple[Tuple[str, int], ...]

    def count(self, name: str) -> int:
        return dict(self.counts).get(name, 0)


@dataclass(frozen=True)
class DatabaseInfo:
    database_id: str
    schema_version: int
    created_at: str
    updated_at: str
    path: str


@dataclass(frozen=True)
class SourceRecord:
    id: str
    source_type: str
    channel: Optional[str]
    agent_id: Optional[str]
    conversation_id: Optional[str]
    speaker_role: str
    occurred_at: Optional[str]
    ingested_at: str
    content: str
    content_hash: str
    source_reference: Optional[str]
    metadata_json: str

    def metadata(self) -> dict:
        return json.loads(self.metadata_json)


@dataclass(frozen=True)
class MemoryRecord:
    id: str
    text: str
    memory_type: str
    content_hash: str
    subject_type: str
    subject_id: str
    attributed_to: str
    scope_type: str
    agent_id: Optional[str]
    content_mode: str
    epistemic_status: str
    event_status: str
    extraction_confidence: Optional[float]
    event_at: Optional[str]
    event_end_at: Optional[str]
    event_time_precision: Optional[str]
    valid_from: Optional[str]
    valid_until: Optional[str]
    created_at: str
    updated_at: str
    expires_at: Optional[str]
    approval_state: str
    approved_by: Optional[str]
    approved_at: Optional[str]
    archived_at: Optional[str]
    deleted_at: Optional[str]
    row_version: int
    metadata_json: str

    def metadata(self) -> dict:
        return json.loads(self.metadata_json)


@dataclass(frozen=True)
class VisibleMemory:
    """A memory as an agent's read view returns it.

    is_current is False only for an older version the agent asked to see
    with include_history=True (a newer version supersedes it).
    """
    record: MemoryRecord
    is_current: bool


@dataclass(frozen=True)
class SearchHit:
    """One search result: the visible memory and its relevance score (higher
    is better). Full-text scores are only meaningful within one search;
    meaning-search scores are cosine similarities (-1..1) for one embedder."""
    memory: VisibleMemory
    score: float


@dataclass(frozen=True)
class MergedHit:
    """One result of merged (full-text + meaning) search.

    ``score`` orders the results and is only meaningful within one search.
    ``cosine`` is the meaning-search similarity (None: found by words only);
    ``lexical`` is the full-text score relative to the best full-text match
    of this search, 0..1 (None: not found by words); ``exact`` is True when
    every word of the query appears in the memory.
    """
    memory: VisibleMemory
    score: float
    cosine: Optional[float]
    lexical: Optional[float]
    exact: bool


@dataclass(frozen=True)
class MergedSearch:
    """Merged search results, best first, and how they were produced.

    ``methods`` names the searches that really ran ("fulltext", "vector").
    ``degraded`` is None, or why meaning search did not take part
    ("no_embedder", "embedder_failed"): the results are then full-text only.
    """
    hits: Tuple[MergedHit, ...]
    methods: Tuple[str, ...]
    degraded: Optional[str] = None


@dataclass(frozen=True)
class EmbeddingStatus:
    """How far the derived vectors cover the memories, for one embedder.

    ``eligible`` counts memories whose text may be sent to the embedder (not
    deleted, archived, expired, rejected, or awaiting a deletion decision);
    ``embedded`` of them have a vector for the current text; ``missing`` do
    not. ``by_key`` counts stored vectors per embedder key (all memories)."""
    embedder_key: Optional[str]
    eligible: int
    embedded: int
    missing: int
    by_key: Tuple[Tuple[str, int], ...]


@dataclass(frozen=True)
class EmbeddingSyncReport:
    """What one sync_embeddings run did. ``skipped`` memories changed or
    became ineligible while their text was being embedded; their vectors were
    not written (the next run picks them up if they are still eligible)."""
    embedder_key: str
    embedded: int
    skipped: int


@dataclass(frozen=True)
class MemorySourceRecord:
    id: str
    memory_id: str
    source_id: str
    evidence_role: str
    created_at: str


@dataclass(frozen=True)
class MemoryLinkRecord:
    id: str
    from_memory_id: str
    to_memory_id: str
    link_type: str
    created_at: str


@dataclass(frozen=True)
class DeletionRequestRecord:
    """An agent's request to delete a memory, awaiting the owner's decision.

    target_row_version is the memory's version when requested; compare it with
    the memory's current row_version to show "changed since requested".
    """
    id: str
    action: str
    target_memory_id: str
    target_row_version: int
    requested_by_type: str
    requested_by_id: str
    reason: Optional[str]
    status: str
    created_at: str
    resolved_at: Optional[str]
    resolved_by: Optional[str]


@dataclass(frozen=True)
class OperationRecord:
    id: str
    transaction_id: str
    command_fingerprint: str
    actor_type: str
    actor_id: str
    action_type: str
    target_type: str
    target_id: str
    occurred_at: str
    reason: Optional[str]
    before_json: Optional[str]
    after_json: Optional[str]
    metadata_json: str

    def before(self) -> Optional[dict]:
        return None if self.before_json is None else json.loads(self.before_json)

    def after(self) -> Optional[dict]:
        return None if self.after_json is None else json.loads(self.after_json)


@dataclass(frozen=True)
class OperationOutcome:
    """One mutated record inside a committed transaction."""
    action_type: str
    target_type: str
    target_id: str
    row_version: Optional[int] = None


@dataclass(frozen=True)
class MutationReceipt:
    """Returned by every committed mutation (and by identical retries)."""
    transaction_id: str
    command_fingerprint: str
    committed_at: str
    outcomes: Tuple[OperationOutcome, ...] = field(default_factory=tuple)

    def outcome_ids(self, target_type: str, action_type: Optional[str] = None) -> Tuple[str, ...]:
        return tuple(
            o.target_id for o in self.outcomes
            if o.target_type == target_type
            and (action_type is None or o.action_type == action_type)
        )


@dataclass(frozen=True)
class DependencyReport:
    """Structural neighborhood of one memory, for UI preview and inspection."""
    memory_id: str
    evidence_bridges: Tuple[MemorySourceRecord, ...]
    outgoing_links: Tuple[MemoryLinkRecord, ...]
    incoming_links: Tuple[MemoryLinkRecord, ...]
    dependent_memory_ids: Tuple[str, ...]  # transitive derived_from dependents
    superseded_by: Tuple[str, ...]


@dataclass(frozen=True)
class HardDeletePlan:
    """Preview of a hard deletion. Confirmed by hard_delete_memory().

    memory_group is the target plus its transitive derived_from dependents.
    Sources are NOT deleted by memory hard deletion; retained_source_ids
    lists evidence that will survive (and could permit later re-extraction).
    """
    memory_id: str
    memory_group: Tuple[str, ...]
    bridge_ids: Tuple[str, ...]
    link_ids: Tuple[str, ...]
    retained_source_ids: Tuple[str, ...]
    computed_at: str
    plan_fingerprint: str
    # Older versions superseded only by the deleted group: archived (not
    # deleted) in the same transaction so they do not silently become current.
    archived_older_ids: Tuple[str, ...] = ()


@dataclass(frozen=True)
class SourceErasurePlan:
    """Preview of privacy-source erasure. Confirmed by erase_source().

    Erasure removes the source itself plus the approved dependency closure:
    every memory bridged to the source and their transitive derived_from
    dependents, with all of their bridges and links.
    """
    source_id: str
    memory_group: Tuple[str, ...]
    bridge_ids: Tuple[str, ...]
    link_ids: Tuple[str, ...]
    computed_at: str
    plan_fingerprint: str
    # Older versions superseded only by the erased group: archived, not deleted.
    archived_older_ids: Tuple[str, ...] = ()
