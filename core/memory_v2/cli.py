"""The owner's Memory v2 command line (Stage 2 control surface).

    python -m core.memory_v2 status        what state is everything in?
    python -m core.memory_v2 init          create the database (once, ever)
    python -m core.memory_v2 health        deep check-up
    python -m core.memory_v2 check-ids     read-only: ids that break the id rules
    python -m core.memory_v2 backup        verified backup (never deletes old ones)
    python -m core.memory_v2 backups       list backups
    python -m core.memory_v2 prune-backups --keep N
    python -m core.memory_v2 enable | disable
    python -m core.memory_v2 memories      structured list (not search)
    python -m core.memory_v2 search "QUERY" [--as SHARD] [--any] [--history]
    python -m core.memory_v2 embedder      chosen embedder + vector coverage
    python -m core.memory_v2 embedder-use PRESET [--base-url URL]
    python -m core.memory_v2 embedder-download   (local presets; one-time)
    python -m core.memory_v2 embed [--limit N]   create missing vectors
    python -m core.memory_v2 vsearch "QUERY" [--as SHARD] [--history] [--min-score X]
    python -m core.memory_v2 drop-embeddings KEY
    python -m core.memory_v2 recall "MESSAGE" --as SHARD   what a chat turn would get
    python -m core.memory_v2 add "TEXT" [--private-to SHARD] [--event DATE] | --file PATH
    python -m core.memory_v2 chat-recall off|shadow|on   what chat does with recall
    python -m core.memory_v2 timezone auto|Asia/Singapore|+08:00
    python -m core.memory_v2 recall-log    what recall did on recent chat turns
    python -m core.memory_v2 requests      agents' deletion requests
    python -m core.memory_v2 supersessions agents' recent supersessions (review)
    python -m core.memory_v2 approve REQUEST_ID --reason "..."
    python -m core.memory_v2 reject REQUEST_ID
    python -m core.memory_v2 reject-agent AGENT_ID
    python -m core.memory_v2 upgrade       apply reviewed schema upgrades
    python -m core.memory_v2 start-over --confirm "START OVER"

Every command here acts with owner authority because the owner typed it at
this PC. This module must never be exposed to an LLM as a tool. Commands that
change data show their full preview on the console window itself (CONOUT$ on
Windows, /dev/tty elsewhere) as well as stdout, then ask the owner to type a
short code shown only on that window (the request id's first 6 characters for
approve, a random 4-character code otherwise), read from the console keyboard
device, never stdin. An agent's tool cannot see that window or type on the
keyboard; without a console, or with no answer within 120 seconds, the command
refuses.

Layout: console.py (keyboard + safe printing), commands.py (what each
command does), cli.py (parsing, the typed-yes gate, main).
"""

import argparse
import sys
from typing import Optional, TextIO

from memory_system import MemorySystemError
from memory_system.lifecycle.launch import START_OVER_CONFIRMATION

from .commands import _Cli
from .embedders import PRESETS
from .console import ConsoleUnavailableError, SystemConsole, new_code, read_console
from .paths import resolve_paths

__all__ = ["ConsoleUnavailableError", "main", "read_console"]


# Commands that change data need a human typing at the console keyboard.
# Read-only commands and `backup` (which only adds a verified copy) may run
# unattended, for example from a scheduled task.
_HUMAN_ONLY = frozenset({
    "init", "prune-backups", "enable", "disable", "approve", "reject",
    "reject-agent", "upgrade", "start-over",
    # Stage 4: these choose where memory text goes, send it, or delete vectors.
    "embedder-use", "embedder-download", "embed", "drop-embeddings",
    # Stage 6: writing memories by hand, and what chat may do.
    "add", "chat-recall", "timezone",
})
# Commands that show their own preview and ask for their own code.
_OWN_PREVIEW = frozenset({"approve", "embed", "add"})


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m core.memory_v2",
                                description="Owner commands for Amber Memory v2.")
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("status", help="show the state of everything")
    sub.add_parser("init", help="create the database (once, ever)")
    sub.add_parser("health", help="deep check-up")
    sub.add_parser("check-ids", help="read-only: rows that break the identifier rules")
    b = sub.add_parser("backup", help="verified backup (never deletes old ones)")
    b.add_argument("--label", default="manual")
    sub.add_parser("backups", help="list backups")
    pr = sub.add_parser("prune-backups", help="delete all but the newest N backups")
    pr.add_argument("--keep", type=int, required=True)
    sub.add_parser("enable", help="turn the switch ON")
    sub.add_parser("disable", help="turn the switch OFF")
    m = sub.add_parser("memories", help="structured list (not search)")
    m.add_argument("--all", action="store_true", help="include hidden records")
    m.add_argument("--limit", type=int, default=200)
    se = sub.add_parser("search", help="read-only: bilingual full-text search")
    se.add_argument("query")
    se.add_argument("--as", dest="as_shard", default=None,
                    help="show only what this shard's agent would find")
    se.add_argument("--any", dest="mode", action="store_const", const="any",
                    default="all", help="match any word instead of all words")
    se.add_argument("--history", action="store_true", help="include older versions")
    se.add_argument("--limit", type=int, default=20)
    sub.add_parser("embedder", help="read-only: chosen embedder and vector coverage")
    eu = sub.add_parser("embedder-use", help="choose the embedder (where text goes)")
    eu.add_argument("preset", choices=sorted(PRESETS))
    eu.add_argument("--base-url", default=None,
                    help="a different https endpoint for the same API")
    sub.add_parser("embedder-download", help="download the chosen local model once")
    em = sub.add_parser("embed", help="create vectors for memories that lack one")
    em.add_argument("--limit", type=int, default=None)
    vs = sub.add_parser("vsearch", help="read-only: meaning (vector) search")
    vs.add_argument("query")
    vs.add_argument("--as", dest="as_shard", default=None,
                    help="show only what this shard's agent would find")
    vs.add_argument("--history", action="store_true", help="include older versions")
    vs.add_argument("--limit", type=int, default=10)
    vs.add_argument("--min-score", type=float, default=None)
    de = sub.add_parser("drop-embeddings", help="delete every vector of one embedder key")
    de.add_argument("key")
    rc = sub.add_parser("recall", help="read-only: what recall would give a shard "
                                       "for one chat message")
    rc.add_argument("message")
    rc.add_argument("--as", dest="as_shard", required=True,
                    help="the shard whose agent is asking")
    rc.add_argument("--now", default=None,
                    help="pretend it is this moment (ISO time with timezone)")
    rc.add_argument("--budget", type=int, default=600, help="token budget")
    rc.add_argument("--max", type=int, default=8, help="most memories to return")
    rc.add_argument("--min-score", type=float, default=None)
    ad = sub.add_parser("add", help="write memories by hand (owner authority)")
    ad.add_argument("text", nargs="?", default=None)
    ad.add_argument("--file", default=None,
                    help="a notes file: one memory per line, optional [YYYY-MM-DD] first")
    ad.add_argument("--private-to", dest="private_to", default=None,
                    help="make it this shard's private memory (default: shared)")
    ad.add_argument("--event", default=None, help="the day it happened, YYYY-MM-DD")
    cr = sub.add_parser("chat-recall", help="what chat does with recall")
    cr.add_argument("mode", choices=["off", "shadow", "on"])
    tz = sub.add_parser("timezone", help="the owner's timezone for recall")
    tz.add_argument("value", help="auto, a name such as Asia/Singapore, or +08:00")
    rl = sub.add_parser("recall-log", help="read-only: recall on recent chat turns")
    rl.add_argument("--limit", type=int, default=20)
    sp = sub.add_parser("supersessions", help="read-only: agents' recent supersessions")
    sp.add_argument("--limit", type=int, default=20)
    r = sub.add_parser("requests", help="agents' deletion requests")
    r.add_argument("--status", default="pending",
                   choices=["pending", "approved", "rejected", "stale", "withdrawn", "all"])
    a = sub.add_parser("approve", help="approve a deletion request")
    a.add_argument("request_id")
    a.add_argument("--reason", required=True)
    rj = sub.add_parser("reject", help="reject a deletion request")
    rj.add_argument("request_id")
    rj.add_argument("--reason", default=None)
    ra = sub.add_parser("reject-agent", help="reject all pending requests of one agent")
    ra.add_argument("agent_id")
    ra.add_argument("--reason", default=None)
    sub.add_parser("upgrade", help="apply reviewed schema upgrades (backs up first)")
    so = sub.add_parser("start-over", help="archive everything for a fresh init")
    so.add_argument("--confirm", required=True,
                    help=f'must be exactly "{START_OVER_CONFIRMATION}"')
    return p


_DISPATCH = {
    "status": "status", "init": "init", "health": "health", "check-ids": "check_ids", "backup": "backup",
    "backups": "backups", "prune-backups": "prune", "enable": "enable",
    "disable": "disable", "memories": "memories", "search": "search", "requests": "requests", "supersessions": "supersessions",
    "approve": "approve", "reject": "reject", "reject-agent": "reject_agent",
    "upgrade": "upgrade", "start-over": "start_over",
    "embedder": "embedder", "embedder-use": "embedder_use",
    "embedder-download": "embedder_download", "embed": "embed",
    "vsearch": "vsearch", "drop-embeddings": "drop_embeddings", "recall": "recall",
    "add": "add", "chat-recall": "chat_recall", "timezone": "timezone",
    "recall-log": "recall_log",
}


def main(argv=None, *, home: Optional[str] = None, out: Optional[TextIO] = None,
         console=None) -> int:
    """Run one command. ``console`` is the owner's console window (screen and
    keyboard devices); tests substitute a fake one."""
    out = sys.stdout if out is None else out  # UTF-8 setup lives in __main__.py
    console = SystemConsole() if console is None else console
    args = _parser().parse_args(argv)
    cli = _Cli(resolve_paths(home), out, console)
    try:
        if args.command in _HUMAN_ONLY:
            cli.mirror = True
            if args.command not in _OWN_PREVIEW:
                # approve and embed show their own preview and ask for their own code.
                cli.say(f"About to run `{' '.join(argv or sys.argv[1:])}`, which "
                        "changes Memory v2.")
                if not cli.confirm(new_code()):
                    cli.say("Cancelled. Nothing changed.")
                    return 1
        return getattr(cli, _DISPATCH[args.command])(args)
    except ConsoleUnavailableError:
        print(f"Refused: `{args.command}` changes Memory v2 and needs the owner at this "
              "PC's console window (no console, or no answer in time). Owner "
              "authority never runs unattended or from an agent's tool.", file=out)
        return 1
    except (MemorySystemError, OSError) as exc:
        print(f"Error ({type(exc).__name__}): {exc}", file=out)
        return 1
