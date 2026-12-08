"""Choosing which found memories go into the prompt (Stage 5).

Pure functions, standard library only. Search returns a ranked list; a
prompt has room for only a few lines. ``select`` walks the list in order
and keeps a memory unless one of these says no:

1. Margin: its similarity is much lower than the best one found (more than
   ``margin`` below). One strong match plus many weak ones becomes one line,
   not eight. Candidates marked ``pinned`` (an exact word match, an older
   version shown with its current one) skip this test.
2. Duplicate: the same text was already kept.
3. Count: ``max_memories`` lines at most.
4. Tokens: the line does not fit in what is left of ``token_budget``. A
   long memory that does not fit is skipped; shorter ones after it may
   still fit.

No reranking model is used: the order is the merged-search order (see
retrieval/fusion.py). A cross-encoder or LLM reranker can be added later as a
host-supplied object, like the embedder, if measurement shows it is worth
its latency.

Token counts are estimates (``estimate_tokens``): the package has no
tokenizer. They lean high on purpose, so a budget is respected rather than
overrun; a host with a real tokenizer can pass its own counter.
"""

from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass
from typing import Callable, List, Optional, Sequence, Tuple

DEFAULT_TOKEN_BUDGET = 600
DEFAULT_MAX_MEMORIES = 8
DEFAULT_MARGIN = 0.12

_CJK = re.compile("[぀-ヿ㐀-䶿一-鿿豈-﫿"
                  "\U00020000-\U0003134f가-힯]")


@dataclass(frozen=True)
class Candidate:
    """One found memory, as ``select`` needs it."""
    key: str                    # the memory id
    text: str                   # the line that would enter the prompt
    cosine: Optional[float]     # similarity to the question (None: unknown)
    pinned: bool = False        # exempt from the margin test


def estimate_tokens(text: str) -> int:
    """A deliberately generous token estimate: one per CJK character, one
    per four other characters (rounded up), plus two for the line itself."""
    cjk = len(_CJK.findall(text))
    return cjk + math.ceil((len(text) - cjk) / 4) + 2


def select(
    candidates: Sequence[Candidate],
    *,
    token_budget: int = DEFAULT_TOKEN_BUDGET,
    max_memories: int = DEFAULT_MAX_MEMORIES,
    margin: Optional[float] = DEFAULT_MARGIN,
    count_tokens: Callable[[str], int] = estimate_tokens,
) -> Tuple[List[Tuple[Candidate, int]], int]:
    """([(kept candidate, its tokens)], total tokens), in the given order."""
    for name, value in (("token_budget", token_budget), ("max_memories", max_memories)):
        if not isinstance(value, int) or isinstance(value, bool) or value < 1:
            raise ValueError(f"{name} must be a positive integer")
    best = max((c.cosine for c in candidates if c.cosine is not None), default=None)
    kept, used, texts, keys = [], 0, set(), set()
    for candidate in candidates:
        if len(kept) >= max_memories:
            break
        if (margin is not None and not candidate.pinned and best is not None
                and candidate.cosine is not None and candidate.cosine < best - margin):
            continue
        same = _normal(candidate.text)
        if candidate.key in keys or same in texts:
            continue
        tokens = count_tokens(candidate.text)
        if used + tokens > token_budget:
            continue
        kept.append((candidate, tokens))
        used += tokens
        keys.add(candidate.key)
        texts.add(same)
    return kept, used


def _normal(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())
