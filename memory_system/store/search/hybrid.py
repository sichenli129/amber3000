"""Merged search: full-text and meaning search behind one call (Stage 5).

Both searches run for the same reader with the same filters, each inside
that reader's visibility (see fulltext.py and vector.py), and their
results are merged by retrieval/fusion.py. Merging only reorders and drops what the
two searches returned, so it cannot show anything they would not.

Fail soft, never wide: without an embedder, or when the embedder fails
(network, quota, a broken reply), the result is the full-text result alone
and says so (``MergedSearch.degraded``). A failure never changes who may
see what.

The query goes to the store's embedder (which may be a remote API) exactly
as in meaning search; nothing else does.
"""

from __future__ import annotations

from typing import Optional

from ...retrieval import fusion
from ...errors import EmbedderError, ValidationError
from ...models import MergedHit, MergedSearch
from ...retrieval.tokenizer import match_expression
from ..read.filters import OWNER_FILTERS, _check_filter_names, _check_limit
from .arguments import _check_min_score, _check_query

# How many results each search contributes before merging.
DEFAULT_POOL = 50


class HybridSearchMixin:
    """Merged search for the owner; agent views reuse ``_hybrid_search``."""

    def hybrid_search_memories(
        self,
        query: str,
        *,
        include_history: bool = False,
        limit: int = 20,
        min_score: Optional[float] = None,
        floor: Optional[float] = None,
        **filters,
    ) -> MergedSearch:
        """Owner / trusted-host merged search across every scope, best first.

        ``min_score``: when the best meaning-search similarity is below it
        and no memory contains every word of the query, nothing is returned
        (calibrate it per embedder). ``floor`` drops single weak results
        (default: a little below ``min_score``). ``filters`` are the
        list_memories field and time filters. Never give this method to an
        LLM tool; agents use ``agent_view(...).hybrid_search``.
        """
        _check_filter_names(filters, OWNER_FILTERS)
        hidden, params = self._visibility_filter(include_superseded=include_history)
        return self._hybrid_search(
            query, scope=("owner", include_history), reader=None, hidden=hidden,
            hidden_params=params, filters=filters, limit=limit, min_score=min_score,
            floor=floor)

    def _hybrid_search(self, query, *, scope, reader, hidden, hidden_params, filters,
                       limit, min_score, floor,
                       lexical_weight=fusion.DEFAULT_LEXICAL_WEIGHT,
                       pool=DEFAULT_POOL) -> MergedSearch:
        text = _check_query(query)
        _check_limit(limit)
        _check_min_score(min_score)
        _check_min_score(floor)
        common = dict(scope=scope, reader=reader, hidden=hidden,
                      hidden_params=hidden_params, filters=filters, limit=pool)
        records, methods = {}, []

        def run_fulltext(mode):
            if not _searchable(text, mode):
                return None
            hits = self._search(text, mode=mode, **common)
            records.update((hit.memory.record.id, hit.memory) for hit in hits)
            return hits

        partial = run_fulltext("any")
        if partial is not None:
            methods.append("fulltext")
        lexical = fusion.relative_scores(
            (hit.memory.record.id, hit.score) for hit in partial or ())
        exact = {hit.memory.record.id for hit in run_fulltext("all") or ()}

        cosine, degraded = None, None
        if self._embedder is None:
            degraded = "no_embedder"
        else:
            try:
                close = self._vector_search(
                    text, reader=reader, hidden=hidden, hidden_params=hidden_params,
                    filters=filters, limit=pool, min_score=None)
            except EmbedderError:
                degraded = "embedder_failed"
            else:
                methods.append("vector")
                cosine = {hit.memory.record.id: hit.score for hit in close}
                records.update((hit.memory.record.id, hit.memory) for hit in close)
        if not methods:
            if degraded == "embedder_failed":   # nothing could run: still soft
                return MergedSearch(hits=(), methods=(), degraded=degraded)
            raise ValidationError("query has no searchable words")

        fused = fusion.fuse(cosine, lexical, exact, min_score=min_score, floor=floor,
                            lexical_weight=lexical_weight)
        # Best score first; ties: newer first, then id (deterministic).
        fused.sort(key=lambda item: item[0])
        fused.sort(key=lambda item: records[item[0]].record.created_at, reverse=True)
        fused.sort(key=lambda item: item[1], reverse=True)
        hits = tuple(
            MergedHit(memory=records[memory_id], score=score, cosine=similarity,
                      lexical=relative, exact=is_exact)
            for memory_id, score, similarity, relative, is_exact in fused[:limit])
        return MergedSearch(hits=hits, methods=tuple(methods), degraded=degraded)


def _searchable(text: str, mode: str) -> bool:
    """False when full-text search cannot take this query (no words, too
    long, or too many words for mode "all"); meaning search may still run."""
    try:
        match_expression(text, mode)
    except ValidationError:
        return False
    return True
