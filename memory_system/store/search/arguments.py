"""Argument checks shared by the meaning and merged searches."""

from __future__ import annotations

from ...errors import ValidationError

MAX_QUERY_LENGTH = 2000


def _check_query(query) -> str:
    if not isinstance(query, str) or not query.strip():
        raise ValidationError("query must be non-empty text")
    if len(query) > MAX_QUERY_LENGTH:
        raise ValidationError(f"query is longer than {MAX_QUERY_LENGTH} characters")
    return query.strip()


def _check_min_score(min_score) -> None:
    if min_score is None:
        return
    if (isinstance(min_score, bool) or not isinstance(min_score, (int, float))
            or not -1.0 <= min_score <= 1.0):
        raise ValidationError("min_score must be None or a number from -1 to 1")
