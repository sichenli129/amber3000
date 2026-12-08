"""Meaning (vector) search over the derived vectors (Stage 4).

Finds memories whose meaning is close to the query even when they share no
words with it (full-text search finds exact words and names; this finds
paraphrases, synonyms and the other language). The score is the cosine
similarity between the query's vector and the memory's vector, from -1 to 1.

Privacy (the Stage 3 lessons):
- Filter first, rank second (review H1). The SQL first selects exactly the
  rows this reader may see, with the same visibility and "current" rules as
  every other read (and, for an agent, its scope); only those rows are
  scored. A hidden memory can never take a place in the top results, change
  how many results come back, or change a visible result's score. Cosine
  similarity also uses no statistics of other rows, so a score depends only
  on the query and that one memory.
- No vector is cached in memory between searches: every search reads the
  vectors from the database inside one read snapshot, so a permanent
  deletion (which removes the vectors in its own transaction) is effective
  for every open store at once (review M2).
- Only vectors made from the memory's current text by the store's embedder
  count; stale or other-model vectors are ignored, so a missing vector can
  only miss a memory, never show one.

The query text goes to the store's embedder (which may be a remote API);
nothing else does.
"""

from __future__ import annotations

from typing import Optional, Tuple

from ...retrieval import vectors
from ...models import SearchHit
from ..common import _visible_memory
from ..read.filters import (OWNER_FILTERS, _check_filter_names, _check_limit,
                            _memory_field_filters)
from .arguments import _check_min_score, _check_query


class VectorSearchMixin:
    """Meaning search for the owner; agent views reuse ``_vector_search``."""

    _last_query = None    # ((embedder key, query text), its vector)

    def vector_search_memories(
        self,
        query: str,
        *,
        include_history: bool = False,
        limit: int = 20,
        min_score: Optional[float] = None,
        **filters,
    ) -> Tuple[SearchHit, ...]:
        """Owner / trusted-host meaning search across every scope, closest
        first. Hides what ordinary reads hide; include_history adds
        superseded versions (is_current=False). ``min_score`` drops results
        below that cosine similarity. ``filters`` are the list_memories field
        and time filters. Never give this method to an LLM tool; agents use
        ``agent_view(...).vector_search``."""
        _check_filter_names(filters, OWNER_FILTERS)
        hidden, params = self._visibility_filter(include_superseded=include_history)
        return self._vector_search(query, reader=None, hidden=hidden,
                                   hidden_params=params, filters=filters,
                                   limit=limit, min_score=min_score)

    def _vector_search(self, query, *, reader, hidden, hidden_params, filters,
                       limit, min_score):
        """``reader`` is the agent id (None for the owner); ``hidden`` is that
        reader's visibility filter, applied before any scoring."""
        embedder = self._require_embedder()
        text = _check_query(query)
        _check_limit(limit)
        _check_min_score(min_score)
        clauses, params = _memory_field_filters(
            **filters, live_chain=lambda seed: self._live_chain_sql(seed, reader))
        # The network call happens before the read snapshot starts.
        query_vector = self._query_vector(embedder, text)
        conn = self._require_open()
        where = " AND ".join([*hidden, *clauses])
        conn.execute("BEGIN")
        try:
            candidates = conn.execute(
                "SELECT id, created_at, vector FROM (SELECT memories.id, "
                "memories.created_at, (SELECT e.vector FROM memory_embeddings e "
                "WHERE e.memory_id = memories.id AND e.embedder_key = ? "
                "AND e.dimensions = ? AND e.content_hash = memories.content_hash) "
                f"AS vector FROM memories WHERE {where}) WHERE vector IS NOT NULL",
                (self._embedder_key, embedder.dimensions, *hidden_params, *params),
            ).fetchall()
            scored = []
            for row in candidates:
                score = vectors.dot(query_vector, vectors.from_blob(row["vector"]))
                if min_score is None or score >= min_score:
                    scored.append((score, row["created_at"], row["id"]))
            # Best score first; ties: newer first, then id (deterministic).
            scored.sort(key=lambda s: s[2])
            scored.sort(key=lambda s: s[1], reverse=True)
            scored.sort(key=lambda s: s[0], reverse=True)
            top = scored[:limit]
            records = self._visible_records([s[2] for s in top], reader, hidden,
                                            hidden_params)
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        return tuple(SearchHit(memory=records[memory_id], score=score)
                     for score, _, memory_id in top if memory_id in records)

    def _query_vector(self, embedder, text):
        """The query's vector. Only the most recent query is remembered (in
        RAM, until the store closes), so a recall that searches the same
        message twice (a time window, then everything) embeds it once."""
        key = (self._embedder_key, text)
        if self._last_query is None or self._last_query[0] != key:
            self._last_query = (key, vectors.embed_query(embedder, text))
        return self._last_query[1]

    def close(self) -> None:
        self._last_query = None
        super().close()

    def _visible_records(self, ids, reader, hidden, hidden_params):
        """Full records (with is_current) of the chosen ids, re-checked
        against the same visibility rule inside the same snapshot."""
        if not ids:
            return {}
        current, current_params = self._current_sql(reader)
        marks = ",".join("?" * len(ids))
        rows = self._require_open().execute(
            f"SELECT *, {current} AS is_current FROM memories "
            f"WHERE id IN ({marks}) AND {' AND '.join(hidden)}",
            (*current_params, *ids, *hidden_params),
        ).fetchall()
        return {row["id"]: _visible_memory(row) for row in rows}
