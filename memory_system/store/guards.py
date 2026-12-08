"""Permission guards: who may do what (the store's permission model in one place).

- actor groups: which actor types may call each kind of mutation;
- _validate_actor: the gate every mutation passes first;
- agent guards: an agent may only add knowledge in its own scope or shared
  scope, only on memories ordinary reads show it, only with replacements in the
  same scope, and only with fixed reason codes.
"""

from __future__ import annotations

from .. import schema
from ..errors import AuthorizationError, ValidationError
from ..models import ActorContext

# Actors allowed to add new knowledge: create sources/memories, add evidence,
# create non-supersedes links, supersede. Agents additionally pass the
# own-scope/visibility guards (_guard_agent_*) inside each transaction.
_WRITERS = ("owner", "system", "agent")
# Actors allowed to edit, hide, or remove existing records (lifecycle work).
_OWNER_OR_SYSTEM = ("owner", "system")
# Actions reserved for the owner.
_OWNER_ONLY = ("owner",)


def _guard_agent_own_id(actor: ActorContext, agent_id, what: str) -> None:
    """An agent may only touch records that are shared (agent_id NULL) or its own."""
    if actor.actor_type == "agent" and agent_id is not None and agent_id != actor.actor_id:
        raise AuthorizationError(
            f"agent {actor.actor_id!r} may not use {what} belonging to another agent"
        )


def _guard_agent_new_memory_scope(actor: ActorContext, fields: dict) -> None:
    """An agent may create shared memories, or agent_private ones under its own id."""
    if actor.actor_type == "agent" and fields["scope_type"] == "agent_private":
        _guard_agent_own_id(actor, fields["agent_id"], "an agent_private scope")


def _guard_agent_visible(actor: ActorContext, row) -> None:
    """An agent may build on a memory only if it is shared or its own private one."""
    if actor.actor_type != "agent":
        return
    if row["scope_type"] == "shared":
        return
    if row["scope_type"] == "agent_private" and row["agent_id"] == actor.actor_id:
        return
    raise AuthorizationError(
        f"agent {actor.actor_id!r} may not access another agent's private memory"
    )


def _guard_agent_active(actor: ActorContext, row, *, pending: bool) -> None:
    """An agent may build on a memory only while ordinary reads show it:
    not soft-deleted, not archived, and not hidden by a pending deletion request."""
    if actor.actor_type != "agent":
        return
    if row["deleted_at"] is not None or row["archived_at"] is not None or pending:
        raise AuthorizationError(
            f"agent {actor.actor_id!r} may not build on a hidden memory"
        )


def _guard_agent_same_scope(actor: ActorContext, old_row, fields: dict) -> None:
    """An agent's replacement must stay in the old memory's scope.

    Otherwise a private replacement would hide a shared memory from every other
    agent (supersession hides the old record) without any owner review.
    """
    if actor.actor_type != "agent":
        return
    if (fields["scope_type"], fields["agent_id"]) != (old_row["scope_type"], old_row["agent_id"]):
        raise AuthorizationError(
            "an agent may supersede a memory only with a replacement in the same scope"
        )


def _guard_agent_reason(actor: ActorContext, reason, *, required: bool = False) -> None:
    """Agents may give only a fixed reason code (or None when optional)."""
    if getattr(actor, "actor_type", None) != "agent":
        return
    if reason is None and not required:
        return
    if reason not in schema.AGENT_REASON_CODES:
        raise ValidationError(
            "agents may not write free-text reasons; use one of "
            f"{schema.AGENT_REASON_CODES}"
        )


def _validate_actor(actor: ActorContext, allowed_types: tuple) -> None:
    if not isinstance(actor, ActorContext):
        raise AuthorizationError("mutations require a trusted ActorContext")
    if actor.actor_type not in schema.ACTOR_TYPES:
        raise AuthorizationError(
            f"actor_type {actor.actor_type!r} is not an authorized actor "
            f"(allowed: {schema.ACTOR_TYPES}); an LLM is never a valid actor"
        )
    if not isinstance(actor.actor_id, str) or not actor.actor_id.strip():
        raise AuthorizationError("actor_id must be a non-empty string")
    if actor.actor_type not in allowed_types:
        raise AuthorizationError(
            f"actor_type {actor.actor_type!r} may not perform this operation "
            f"(requires one of {allowed_types})"
        )
