"""recall: from a chat message to the few memories worth putting in the prompt.

The Stage 5 read path in one call, for one agent:

    message -> Router -> merged search (+ time window, + older versions)
            -> selection within a token budget -> RecallResult

    result = recall(store.agent_view(agent), "主人上周和谁吃饭了？", min_score=0.46)
    prompt_section = result.text()

Privacy comes first and is not decided here: ``recall`` only accepts an
``AgentReadView`` (never the store), and everything it reads goes through
that view, which already holds only what the agent may see. The Router and
the selection merely choose among those memories, so a wrong decision can
only miss one.

What each route adds to the plain merged search:
- only about a time ("主人昨天做了什么？"): the dated events of that time are
  the answer, oldest first; no search is needed;
- a time window with a topic ("上周和谁吃饭了"): dated events inside the
  window are searched as well and get a bonus, so the one that matches the
  topic leads;
- history ("以前", "used to"): superseded versions are searched too, and
  the other versions of the best matches are shown right after them, the
  older ones marked as past;
- a moment ("2026年9月"): each matching fact is shown in the version that
  held at that moment.

``recall`` reads only. It never writes, and it is safe to give to an LLM as
a tool (the host builds the view from the authenticated agent).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Callable, List, Optional, Tuple

from . import budget
from .render import block, render_line
from .. import schema
from ..errors import ValidationError
from ..models import VisibleMemory
from .router import Route, route as rule_route
from ..store.read.agent_view import AgentReadView

# How many of the best matches get their other versions looked up.
VERSION_SEEDS = 5
# Added to the similarity of a dated event inside the asked time window.
WINDOW_BONUS = 0.10
_ONE_SECOND = timedelta(seconds=1)


@dataclass(frozen=True)
class RecalledMemory:
    """One memory chosen for the prompt.

    ``why``: "match" (found by the search), "exact" (contains every word of
    the message), "in_window" (a dated event in the time asked about), or
    "version" (another version of a matching fact).
    """
    memory: VisibleMemory
    why: str
    score: Optional[float]
    tokens: int
    line: str


@dataclass(frozen=True)
class RecallResult:
    memories: Tuple[RecalledMemory, ...]
    route: Route
    methods: Tuple[str, ...] = ()
    degraded: Optional[str] = None      # see MergedSearch.degraded
    tokens: int = 0

    def text(self) -> str:
        """The prompt section: the chosen memories, one line each, between a
        header and a footer that mark them as stored notes, not
        instructions ("" when nothing was chosen). The header and footer
        are not counted in ``tokens`` (about 30 more)."""
        return block(item.line for item in self.memories)


@dataclass
class _Found:
    memory: VisibleMemory
    why: str
    score: float                 # orders the candidates
    cosine: Optional[float]      # compared with the best one (the margin)


def recall(
    view: AgentReadView,
    message: str,
    *,
    now: Optional[datetime] = None,
    router: Callable[[str, datetime], Route] = rule_route,
    min_score: Optional[float] = None,
    token_budget: int = budget.DEFAULT_TOKEN_BUDGET,
    max_memories: int = budget.DEFAULT_MAX_MEMORIES,
    margin: Optional[float] = budget.DEFAULT_MARGIN,
    count_tokens: Callable[[str], int] = budget.estimate_tokens,
) -> RecallResult:
    """The memories to show an agent for ``message`` (possibly none).

    ``now`` is the current moment in the owner's timezone (default: this
    computer's local time). ``min_score`` is the embedder's calibrated
    similarity below which nothing counts as relevant. ``router`` may be
    replaced by any callable (message, now) -> Route.
    """
    if not isinstance(view, AgentReadView):
        raise TypeError("recall reads through an agent view: pass store.agent_view(...)")
    if not isinstance(message, str):
        raise ValidationError("message must be text")
    now = now or datetime.now().astimezone()
    decided = router(message, now)
    if not decided.search or not message.strip():
        return RecallResult(memories=(), route=decided)
    limits = dict(token_budget=token_budget, max_memories=max_memories,
                  count_tokens=count_tokens)

    window = None
    if decided.window is not None:
        window = dict(event_after=schema.format_timestamp(decided.window[0]),
                      event_before=schema.format_timestamp(decided.window[1] - _ONE_SECOND))
        if decided.window_only:
            events = view.list_memories(limit=200, **window)
            if events:
                # The latest ones that fit, told in the order they happened.
                latest = sorted(events, key=lambda m: m.record.event_at)[-max_memories:]
                found = [_Found(memory, "in_window", 0.0, None) for memory in latest]
                return _result(found, decided, (), None, now.tzinfo, margin=None,
                               **limits)

    pool = max(20, 3 * max_memories)
    merged = view.hybrid_search(message, include_history=decided.history,
                                min_score=min_score, limit=pool)
    found = [_Found(hit.memory, "exact" if hit.exact else "match", hit.score, hit.cosine)
             for hit in merged.hits]
    if decided.history:
        found = _with_versions(view, found, decided.at)
    if window is not None:
        in_window = view.hybrid_search(message, limit=max_memories, **window)
        found += [_Found(hit.memory, "in_window", hit.score + WINDOW_BONUS,
                         None if hit.cosine is None else hit.cosine + WINDOW_BONUS)
                  for hit in in_window.hits]
        found.sort(key=lambda item: item.score, reverse=True)   # stable: versions stay put
    return _result(found, decided, merged.methods, merged.degraded, now.tzinfo,
                   margin=margin, **limits)


def _result(found: List[_Found], decided, methods, degraded, tz,
            **selection) -> RecallResult:
    first = {}
    for item in found:
        first.setdefault(item.memory.record.id, item)
    candidates = [budget.Candidate(key=item.memory.record.id, text=render_line(item.memory, tz),
                                   cosine=item.cosine, pinned=item.why == "exact")
                  for item in found]
    kept, used = budget.select(candidates, **selection)
    memories = tuple(
        RecalledMemory(memory=first[c.key].memory, why=first[c.key].why,
                       score=first[c.key].score, tokens=tokens, line=c.text)
        for c, tokens in kept)
    return RecallResult(memories=memories, route=decided, methods=tuple(methods),
                        degraded=degraded, tokens=used)


def _with_versions(view, matches: List[_Found], at) -> List[_Found]:
    """History route: put the other versions of the best matches right after
    them; with a moment ``at``, show each fact in the version valid then.
    A version counts as relevant as the match it belongs to."""
    valid_at = schema.format_timestamp(at) if at is not None else None
    seeds = matches if at is not None else matches[:VERSION_SEEDS]
    families = view.versions([item.memory.record.id for item in seeds], valid_at=valid_at)
    out = []
    for index, item in enumerate(matches):
        if index >= len(families):
            out.append(item)
            continue
        family = families[index]
        own = item.memory.record.id
        if at is None or any(version.record.id == own for version in family):
            out.append(item)
        out += [_Found(version, "version", item.score, item.cosine)
                for version in family if version.record.id != own]
    return out
