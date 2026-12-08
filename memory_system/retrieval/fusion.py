"""Merging full-text and meaning results into one ranked list (Stage 5).

Pure functions, standard library only. The store runs both searches for one
reader (each already limited to what that reader may see) and hands the two
ranked lists here; nothing in this file reads the database, so merging can
never show a memory neither search returned.

The rule, chosen by measurement on the Stage 5 evaluation set (see
docs/design/amber_memory_v2_schema.md, "Stage 5 design"):

- Meaning leads. A memory's base score is its cosine similarity to the
  query. Averaging the two rankings (reciprocal rank fusion) was measured
  and rejected: natural questions share few words with their answer, so the
  full-text ranking is mostly noise and dragged good results down.
- Words support. A full-text match adds a small bonus
  (``lexical_weight`` x its score relative to the best full-text match), so
  among memories of similar meaning the one that shares the query's words
  comes first.
- Exact words rescue. A memory containing *every* word of the query (an
  exact name, code or id, such as "E1042") is kept even when its cosine is
  low or it has no vector yet.
- Nothing relevant means nothing returned. When the best cosine is below
  ``min_score`` and no memory matches every word, the result is empty.
  ``floor`` then drops individual weak results.

Without a meaning leg (no embedder, or it failed), the full-text results
are returned alone: memories with every word first, then partial matches.
"""

from __future__ import annotations

from typing import Dict, Iterable, List, Optional, Tuple

DEFAULT_LEXICAL_WEIGHT = 0.05
# When only min_score is given, single results may be this far below it.
DEFAULT_FLOOR_GAP = 0.06

# (memory id, score, cosine or None, lexical 0..1 or None, exact)
Fused = Tuple[str, float, Optional[float], Optional[float], bool]


def relative_scores(hits: Iterable[Tuple[str, float]]) -> Dict[str, float]:
    """Full-text scores divided by the best one of this search (0..1)."""
    hits = list(hits)
    best = max((score for _, score in hits), default=0.0)
    if best <= 0.0:
        return {memory_id: 0.0 for memory_id, _ in hits}
    return {memory_id: max(score, 0.0) / best for memory_id, score in hits}


def fuse(
    cosine: Optional[Dict[str, float]],
    lexical: Dict[str, float],
    exact: Iterable[str],
    *,
    min_score: Optional[float] = None,
    floor: Optional[float] = None,
    lexical_weight: float = DEFAULT_LEXICAL_WEIGHT,
) -> List[Fused]:
    """One ranked list, best first (ties are left for the caller to order).

    ``cosine`` maps memory id to similarity, or is None when meaning search
    did not run; ``lexical`` maps memory id to its relative full-text score;
    ``exact`` holds the ids that contain every word of the query.
    """
    exact = set(exact)
    if cosine is None:
        return _fulltext_only(lexical, exact)
    if floor is None and min_score is not None:
        floor = min_score - DEFAULT_FLOOR_GAP
    best = max(cosine.values(), default=None)
    if not exact and min_score is not None and (best is None or best < min_score):
        return []
    # A memory known by its words alone starts where a just-relevant one would.
    wordless_base = min_score if min_score is not None else 0.0
    fused = []
    for memory_id in set(cosine) | exact:
        similarity = cosine.get(memory_id)
        is_exact = memory_id in exact
        if not is_exact and floor is not None and similarity < floor:
            continue
        base = similarity if similarity is not None else wordless_base
        bonus = lexical.get(memory_id)
        fused.append((memory_id, base + lexical_weight * (bonus or 0.0),
                      similarity, bonus, is_exact))
    fused.sort(key=lambda item: item[1], reverse=True)
    return fused


def _fulltext_only(lexical: Dict[str, float], exact: set) -> List[Fused]:
    fused = [(memory_id, (1.0 if memory_id in exact else 0.0) + score, None, score,
              memory_id in exact)
             for memory_id, score in lexical.items()]
    fused.sort(key=lambda item: item[1], reverse=True)
    return fused
