"""How amber3000 constructs Memory v2 actors.

The store trusts the ActorContext it is handed, so the real security rule is
who may construct the owner actor:

- the owner actor comes ONLY from human-authenticated paths: commands typed at
  this PC's terminal (cli.py) and, later, a logged-in control panel;
- every chat or agent path (web chat, QQ, call, pet, agent tools, MCP) uses
  the agent actor of its shard, even when 十分 is the one talking. Being the
  source of information (speaker_role="user") is not owner authority.

agent_id is the exact shard folder name ("Ivy", "Nomi"), the same key that
core.registry uses. The owner's actor_id is the plain string "owner"; no QQ
number or real name enters the database.
"""

import os

from memory_system import ActorContext, schema

_SHARDS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))), "shards")

OWNER_ACTOR_ID = "owner"


def cli_owner_actor() -> ActorContext:
    """Owner authority for a command the owner typed in this PC's terminal.

    Never call this from chat, agent tools, QQ, MCP, or any path an LLM drives.
    """
    return ActorContext(actor_type="owner", actor_id=OWNER_ACTOR_ID)


def shard_agent_actor(shard_name: str) -> ActorContext:
    """The agent actor for a shard (used by later integration stages)."""
    schema.validate_identifier(shard_name, "shard_name")
    return ActorContext(actor_type="agent", actor_id=shard_name)


def is_shard(name: str) -> bool:
    """True when ``name`` is exactly a shard folder name (case matters: the
    agent id "ivy" is a different reader from "Ivy")."""
    if not isinstance(name, str) or not schema.SLUG_IDENTIFIER_PATTERN.fullmatch(name):
        return False
    try:
        return name in os.listdir(_SHARDS_DIR) and             os.path.isdir(os.path.join(_SHARDS_DIR, name))
    except OSError:
        return False
