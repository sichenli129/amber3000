"""Visibility rules: the SQL that hides what ordinary reads must not show.

One place for the hiding rule, so every read path (structured listing,
counting, and search) applies the same filter. Agent read views add the
scope rule: an agent sees shared memories and its own private ones.

"Current" (Stage 3 review, H2): a memory is superseded only while some
newer version along its supersedes chain is itself live for the same reader
(not deleted, archived, expired or unapproved, not retracted by its own
author, and inside an agent's scope). A replacement that is hidden can
therefore never hide the fact it replaced; soft-deleting a replacement makes
the older version current again (restoring the replacement reverses that).
Hard deletion archives older versions only the deleted group superseded,
unless they are already current (recheck R1).

Pending deletion requests (recheck R2): a request filed by the actor that
created the replacement ("my correction was wrong") brings the older version
back while it waits. A request filed by anyone else hides the replacement
but keeps it in force, so the older, outdated fact is not presented as
current; the owner decides.
"""

from __future__ import annotations

from ..common import _NO_PENDING_REQUEST_SQL

# An agent sees shared memories and its own agent_private ones. Written as an
# allow-list, so a future scope (such as the reserved agent_group) stays
# hidden until a reviewed change admits it.
_AGENT_SCOPE_SQL = (
    "(scope_type = 'shared' OR (scope_type = 'agent_private' AND agent_id = ?))"
)
# Direct newer versions of the outer memories row.
_DIRECT_SUCCESSORS_SQL = (
    "SELECT from_memory_id FROM memory_links "
    "WHERE to_memory_id = memories.id AND link_type = 'supersedes'"
)


class VisibilityMixin:
    """The derived-active filter shared by every read path."""

    def _visibility_filter(self, *, include_deleted=False, include_archived=False,
                           include_expired=False, include_superseded=False,
                           include_unapproved=False, include_pending_deletion=False,
                           agent_id=None):
        """SQL clauses that hide what ordinary reads must not show. ``agent_id``
        names an agent reader, whose scope decides which newer versions count."""
        clauses, params = [], []
        if not include_deleted:
            clauses.append("deleted_at IS NULL")
        if not include_archived:
            clauses.append("archived_at IS NULL")
        if not include_expired:
            clauses.append("(expires_at IS NULL OR expires_at > ?)")
            params.append(self._now())
        if not include_superseded:
            current, current_params = self._current_sql(agent_id)
            clauses.append(current)
            params += current_params
        if not include_unapproved:
            clauses.append("approval_state IN ('not_required', 'approved')")
        if not include_pending_deletion:
            clauses.append(_NO_PENDING_REQUEST_SQL)
        return clauses, params

    def _agent_visibility_filter(self, agent_id: str, *, include_history: bool = False):
        """SQL clauses for what one agent may read: its scope, minus everything
        ordinary reads hide. include_history admits superseded versions only;
        deleted, archived, expired, unapproved and pending-deletion records
        stay hidden."""
        clauses, params = self._visibility_filter(include_superseded=include_history,
                                                  agent_id=agent_id)
        return [_AGENT_SCOPE_SQL, *clauses], [agent_id, *params]

    def _current_sql(self, agent_id=None):
        """(sql, params): true when no newer version of the outer memories row
        is live for this reader (the owner when agent_id is None)."""
        live, params = self._live_chain_sql(_DIRECT_SUCCESSORS_SQL, agent_id)
        return f"NOT {live}", params

    def _live_chain_sql(self, seed_sql, agent_id=None):
        """(sql, params): EXISTS, true when some version reachable from the ids
        ``seed_sql`` selects (themselves included), along supersedes links, is
        live for this reader. ``seed_sql`` runs inside the reader's statement
        and may refer to the outer ``memories`` row; values for any ``?`` in it
        go before the returned params, supplied by the caller."""
        live = [
            "r.deleted_at IS NULL", "r.archived_at IS NULL",
            "(r.expires_at IS NULL OR r.expires_at > ?)",
            "r.approval_state IN ('not_required', 'approved')",
            # Retracted by its author: a pending request from the actor whose
            # audited 'create' made this version.
            "NOT EXISTS (SELECT 1 FROM deletion_requests q "
            "WHERE q.target_memory_id = r.id AND q.status = 'pending' "
            "AND EXISTS (SELECT 1 FROM operations o WHERE o.target_type = 'memory' "
            "AND o.target_id = r.id AND o.action_type = 'create' "
            "AND o.actor_type = q.requested_by_type "
            "AND o.actor_id = q.requested_by_id))",
        ]
        params = [self._now()]
        if agent_id is not None:
            live.append("(r.scope_type = 'shared' OR "
                        "(r.scope_type = 'agent_private' AND r.agent_id = ?))")
            params.append(agent_id)
        sql = ("EXISTS (WITH RECURSIVE chain(id) AS ("
               f"{seed_sql} UNION SELECT l.from_memory_id FROM memory_links l "
               "JOIN chain c ON l.to_memory_id = c.id AND l.link_type = 'supersedes') "
               "SELECT 1 FROM chain JOIN memories r ON r.id = chain.id "
               f"WHERE {' AND '.join(live)})")
        return sql, params
