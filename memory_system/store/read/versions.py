"""Version families: every visible version of a fact that changed (Stage 5).

A changed fact is a chain of memories joined by ``supersedes`` links. Given
some memories, this returns each one's whole chain as the reader may see it,
newest first, so a question about the past ("where did I live before?")
can show the older version next to the current one, or pick the version
that was valid at a given moment.

Privacy: the walk along the chain only ever steps onto memories the reader
may see (the same visibility filter as every read, with history admitted),
and it starts only from memories the reader may see. A version hidden from
the reader (another agent's private one, a deleted or unapproved one) is
never returned and is never used as a bridge to reach others.
"""

from __future__ import annotations

from typing import Dict, Iterable, List, Tuple

from ... import schema
from ...errors import ValidationError
from ...models import VisibleMemory
from .filters import _memory_field_filters

MAX_FAMILY_SEEDS = 200      # ids per call
_MAX_STEPS = 50             # chain length walked in each direction


class VersionsMixin:
    """Reads the supersedes chains around some memories for one reader."""

    def memory_versions(self, memory_ids, *, valid_at=None
                        ) -> Tuple[Tuple[VisibleMemory, ...], ...]:
        """Owner / trusted-host read: for each id, every version of its
        chain (itself included), newest first. ``valid_at`` keeps only the
        versions that held at that moment. Agents use
        ``agent_view(...).versions``."""
        hidden, params = self._visibility_filter(include_superseded=True)
        return self._version_families(memory_ids, None, hidden, params, valid_at)

    def _version_families(self, memory_ids, reader, hidden, hidden_params, valid_at):
        """``hidden`` is the reader's visibility filter with history admitted."""
        ids = [schema.validate_uuid(memory_id, "memory_id") for memory_id in memory_ids]
        if len(ids) > MAX_FAMILY_SEEDS:
            raise ValidationError(f"at most {MAX_FAMILY_SEEDS} memories per call")
        conn = self._require_open()
        conn.execute("BEGIN")
        try:
            seen = self._visible_records(ids, reader, hidden, hidden_params)
            family = {memory_id: {memory_id} for memory_id in seen}   # seed -> members
            frontier = {memory_id: {memory_id} for memory_id in seen}  # member -> seeds
            for _ in range(_MAX_STEPS):
                if not frontier:
                    break
                neighbours = self._chain_neighbours(conn, frontier)
                fresh = [n for n in neighbours if n not in seen]
                seen.update(self._visible_records(fresh, reader, hidden, hidden_params))
                frontier = {}
                for neighbour, seeds in neighbours.items():
                    if neighbour not in seen:
                        continue          # hidden from this reader: not a bridge
                    for seed in seeds:
                        if neighbour not in family[seed]:
                            family[seed].add(neighbour)
                            frontier.setdefault(neighbour, set()).add(seed)
            keep = self._valid_ids(conn, seen, reader, hidden, hidden_params, valid_at)
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        return tuple(_newest_first(seen[m] for m in family.get(memory_id, ()) if m in keep)
                     for memory_id in ids)

    @staticmethod
    def _chain_neighbours(conn, frontier: Dict[str, set]) -> Dict[str, set]:
        """The direct older and newer versions of the frontier's members,
        each with the seeds it was reached for."""
        members = list(frontier)
        marks = ",".join("?" * len(members))
        rows = conn.execute(
            "SELECT from_memory_id, to_memory_id FROM memory_links "
            f"WHERE link_type = 'supersedes' AND (from_memory_id IN ({marks}) "
            f"OR to_memory_id IN ({marks}))", (*members, *members)).fetchall()
        neighbours: Dict[str, set] = {}
        for newer, older in rows:
            if newer in frontier:
                neighbours.setdefault(older, set()).update(frontier[newer])
            if older in frontier:
                neighbours.setdefault(newer, set()).update(frontier[older])
        return neighbours

    def _valid_ids(self, conn, seen, reader, hidden, hidden_params, valid_at) -> set:
        """The ids among ``seen`` that held at ``valid_at`` (all, when None)."""
        if valid_at is None or not seen:
            return set(seen)
        clauses, params = _memory_field_filters(
            valid_at=valid_at, live_chain=lambda seed: self._live_chain_sql(seed, reader))
        marks = ",".join("?" * len(seen))
        rows = conn.execute(
            f"SELECT id FROM memories WHERE id IN ({marks}) "
            f"AND {' AND '.join([*hidden, *clauses])}",
            (*seen, *hidden_params, *params)).fetchall()
        return {row[0] for row in rows}


def _newest_first(memories: Iterable[VisibleMemory]) -> Tuple[VisibleMemory, ...]:
    ordered: List[VisibleMemory] = sorted(memories, key=lambda m: m.record.id)
    ordered.sort(key=lambda m: m.record.created_at, reverse=True)
    return tuple(ordered)
