"""Row-selection filters shared by every memory read path (listing, agent
views, search): optional field and time filters, the names each reader may
use, and the limit check.

Time filters (all optional, any timestamp the schema accepts):
- valid_at: the fact held at that moment (valid_from <= t < valid_until).
  Explicit validity fields win. Without them (review M3) a version that
  superseded another starts when it did so, and a superseded version ends
  when a newer version that is live for this reader replaced it; any other
  open end counts as unbounded. Nothing stored is changed;
- event_after / event_before: the event happened in that range (memories
  without an event_at are left out when either is given).
"""

from __future__ import annotations

from ... import schema
from ...errors import ValidationError


# The field and time filters of list_memories, accepted by every owner search.
OWNER_FILTERS = frozenset({
    "subject_type", "subject_id", "memory_type", "scope_type", "agent_id",
    "epistemic_status", "event_status", "created_after", "created_before",
    "valid_at", "event_after", "event_before",
})
# An agent view's scope is fixed, so it cannot filter by agent_id; its searches
# also leave out the creation-time filters (as before the layout change).
AGENT_LIST_FILTERS = OWNER_FILTERS - {"agent_id"}
AGENT_SEARCH_FILTERS = AGENT_LIST_FILTERS - {"created_after", "created_before"}


def _check_filter_names(filters, allowed) -> None:
    unknown = sorted(set(filters) - allowed)
    if unknown:
        raise ValidationError(f"unknown search filter(s): {unknown}")


def _memory_field_filters(*, subject_type=None, subject_id=None, memory_type=None,
                          scope_type=None, agent_id=None, epistemic_status=None,
                          event_status=None, created_after=None, created_before=None,
                          valid_at=None, event_after=None, event_before=None,
                          live_chain=None):
    """SQL clauses for the optional field filters of a memory listing.

    ``live_chain(seed_sql)`` is the reader's rule from visibility.py, needed
    for valid_at: (sql, params) true when a version along the supersedes chain
    starting at the ids ``seed_sql`` selects is live for that reader.
    """
    clauses, params = [], []

    def _add(column: str, value, allowed=None):
        if value is not None:
            if allowed is not None:
                schema.validate_enum(value, allowed, column)
            clauses.append(f"{column} = ?")
            params.append(value)

    _add("subject_type", subject_type, schema.SUBJECT_TYPES)
    _add("subject_id", subject_id)
    _add("memory_type", memory_type, schema.MEMORY_TYPES)
    _add("scope_type", scope_type, schema.SCOPE_TYPES)
    _add("agent_id", agent_id)
    _add("epistemic_status", epistemic_status, schema.EPISTEMIC_STATUSES)
    _add("event_status", event_status, schema.EVENT_STATUSES)

    if created_after is not None:
        clauses.append("created_at >= ?")
        params.append(schema.normalize_timestamp(created_after))
    if created_before is not None:
        clauses.append("created_at <= ?")
        params.append(schema.normalize_timestamp(created_before))
    if valid_at is not None:
        moment = schema.normalize_timestamp(valid_at)
        clauses.append(
            "(valid_from <= ? OR (valid_from IS NULL AND NOT EXISTS ("
            "SELECT 1 FROM memory_links o WHERE o.from_memory_id = memories.id "
            "AND o.link_type = 'supersedes' AND o.created_at > ?)))")
        params += [moment, moment]
        replaced, replaced_params = live_chain(
            "SELECT i.from_memory_id FROM memory_links i "
            "WHERE i.to_memory_id = memories.id AND i.link_type = 'supersedes' "
            "AND i.created_at <= ?")
        clauses.append(f"(valid_until > ? OR (valid_until IS NULL AND NOT {replaced}))")
        params += [moment, moment, *replaced_params]
    if event_after is not None:
        clauses.append("event_at >= ?")
        params.append(schema.normalize_timestamp(event_after))
    if event_before is not None:
        clauses.append("event_at <= ?")
        params.append(schema.normalize_timestamp(event_before))
    return clauses, params


def _check_limit(limit) -> None:
    if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
        raise ValidationError("limit must be a positive integer")
