"""Agent read views: the only read surface an LLM agent's tools should hold.

Trusted host code builds a view for one authenticated agent with
``store.agent_view(ActorContext("agent", "<agent_id>"))`` and hands the tool
that view, never the store. A view shows only the agent's scope (shared plus
its own agent_private memories) and never a soft-deleted, archived, expired,
unapproved, or pending-deletion memory. A hidden memory and an unknown id
give the same NotFoundError, so a view is not an existence oracle.
"""

from __future__ import annotations

from typing import Optional, Tuple

from ... import schema
from ...errors import AuthorizationError, NotFoundError
from ...models import (ActorContext, DeletionRequestRecord, MergedSearch, SearchHit,
                      VisibleMemory)
from ..common import _request_record, _visible_memory
from .filters import (AGENT_LIST_FILTERS, AGENT_SEARCH_FILTERS, _check_filter_names,
                      _check_limit, _memory_field_filters)


class AgentViewMixin:
    """Builds read views for authenticated agents."""

    def agent_view(self, actor: ActorContext) -> "AgentReadView":
        """A privacy-filtered read view for one agent. Build it in trusted
        code from the authenticated agent's ActorContext, never from an LLM's
        own words."""
        if not isinstance(actor, ActorContext) or actor.actor_type != "agent":
            raise AuthorizationError(
                "a read view is built only for an authenticated agent actor")
        schema.validate_identifier(actor.actor_id, "agent_id")
        self._require_open()
        return AgentReadView(self, actor.actor_id)


class AgentReadView:
    """Privacy-filtered reads for one agent. Holds no administrative method."""

    def __init__(self, store, agent_id: str) -> None:
        self._store = store
        self._agent_id = agent_id

    @property
    def agent_id(self) -> str:
        return self._agent_id

    def get_memory(self, memory_id: str, *, include_history: bool = False) -> VisibleMemory:
        memory_id = schema.validate_uuid(memory_id, "memory_id")
        rows = self._select(["id = ?"], [memory_id], include_history, limit=1)
        if not rows:
            # Same words whether the memory is missing or hidden from this agent.
            raise NotFoundError(f"memory {memory_id} does not exist")
        return rows[0]

    def list_memories(self, *, include_history: bool = False, limit: int = 200,
                      **filters) -> Tuple[VisibleMemory, ...]:
        """Visible memories, oldest first. include_history adds superseded
        versions (is_current=False) for questions about the past.
        ``filters``: any of ``AGENT_LIST_FILTERS`` (subject_type, subject_id,
        memory_type, scope_type, epistemic_status, event_status,
        created_after, created_before, valid_at, event_after, event_before)."""
        _check_filter_names(filters, AGENT_LIST_FILTERS)
        clauses, params = _memory_field_filters(
            **filters,
            live_chain=lambda seed: self._store._live_chain_sql(seed, self._agent_id))
        return self._select(clauses, params, include_history, limit=limit)

    def search(self, query: str, *, mode: str = "all", include_history: bool = False,
               limit: int = 20, **filters) -> Tuple[SearchHit, ...]:
        """Bilingual full-text search inside this agent's visible memories,
        best match first. mode "all" needs every word; "any" ranks by overlap.
        Scores come from an index of this agent's visible memories only.
        ``filters``: any of ``AGENT_SEARCH_FILTERS``."""
        _check_filter_names(filters, AGENT_SEARCH_FILTERS)
        hidden, params = self._reader(include_history)
        return self._store._search(
            query, mode=mode, scope=("agent", self._agent_id, include_history),
            reader=self._agent_id, hidden=hidden, hidden_params=params, limit=limit,
            filters=filters)

    def vector_search(self, query: str, *, include_history: bool = False,
                      limit: int = 20, min_score: Optional[float] = None,
                      **filters) -> Tuple[SearchHit, ...]:
        """Meaning search inside this agent's visible memories, closest first
        (score = cosine similarity). Only rows this agent may see are scored,
        so hidden memories never affect the results. Needs a store opened
        with an embedder; the query text is sent to that embedder.
        ``filters``: any of ``AGENT_SEARCH_FILTERS``."""
        _check_filter_names(filters, AGENT_SEARCH_FILTERS)
        hidden, params = self._reader(include_history)
        return self._store._vector_search(
            query, reader=self._agent_id, hidden=hidden, hidden_params=params,
            limit=limit, min_score=min_score, filters=filters)

    def hybrid_search(self, query: str, *, include_history: bool = False,
                      limit: int = 20, min_score: Optional[float] = None,
                      floor: Optional[float] = None, **filters) -> MergedSearch:
        """Merged full-text + meaning search inside this agent's visible
        memories, best first. ``min_score`` (calibrated per embedder) makes
        the search return nothing when nothing is close to the query.
        Without a working embedder the result is full-text only and says so
        (``degraded``); a failure never widens what the agent may see.
        ``filters``: any of ``AGENT_SEARCH_FILTERS``."""
        _check_filter_names(filters, AGENT_SEARCH_FILTERS)
        hidden, params = self._reader(include_history)
        return self._store._hybrid_search(
            query, scope=("agent", self._agent_id, include_history),
            reader=self._agent_id, hidden=hidden, hidden_params=params, limit=limit,
            min_score=min_score, floor=floor, filters=filters)

    def _reader(self, include_history: bool):
        """This agent's visibility filter (its scope, minus what is hidden)."""
        return self._store._agent_visibility_filter(
            self._agent_id, include_history=include_history)

    def versions(self, memory_ids, *, valid_at: Optional[str] = None
                 ) -> Tuple[Tuple[VisibleMemory, ...], ...]:
        """For each memory id, every version of that fact this agent may see
        (itself included), newest first; ``valid_at`` keeps only the versions
        that held at that moment. An id the agent cannot see gives an empty
        tuple, the same as an unknown one."""
        hidden, params = self._store._agent_visibility_filter(
            self._agent_id, include_history=True)
        return self._store._version_families(memory_ids, self._agent_id, hidden,
                                             params, valid_at)

    def count_memories(self) -> int:
        """How many current memories this agent can see."""
        conn = self._store._require_open()
        clauses, params = self._store._agent_visibility_filter(self._agent_id)
        return conn.execute(
            f"SELECT count(*) FROM memories WHERE {' AND '.join(clauses)}", params
        ).fetchone()[0]

    def list_my_deletion_requests(
        self, *, status: Optional[str] = None, limit: int = 200
    ) -> Tuple[DeletionRequestRecord, ...]:
        """Deletion requests this agent filed, oldest first (never others')."""
        conn = self._store._require_open()
        clauses = ["requested_by_type = 'agent'", "requested_by_id = ?"]
        params = [self._agent_id]
        if status is not None:
            schema.validate_enum(status, schema.DELETION_REQUEST_STATUSES, "status")
            clauses.append("status = ?")
            params.append(status)
        _check_limit(limit)
        rows = conn.execute(
            f"SELECT * FROM deletion_requests WHERE {' AND '.join(clauses)} "
            "ORDER BY created_at, id LIMIT ?", (*params, limit),
        ).fetchall()
        return tuple(_request_record(r) for r in rows)

    def _select(self, clauses, params, include_history: bool, *, limit: int):
        conn = self._store._require_open()
        _check_limit(limit)
        hidden, hidden_params = self._store._agent_visibility_filter(
            self._agent_id, include_history=include_history)
        current, current_params = self._store._current_sql(self._agent_id)
        where = " AND ".join([*hidden, *clauses])
        rows = conn.execute(
            f"SELECT *, {current} AS is_current FROM memories WHERE {where} "
            "ORDER BY created_at, id LIMIT ?",
            (*current_params, *hidden_params, *params, limit),
        ).fetchall()
        return tuple(_visible_memory(r) for r in rows)
