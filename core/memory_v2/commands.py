"""What each owner command does. Every method acts with owner authority;
cli.py decides which commands may run and asks for the typed `yes`.
"""

import uuid
from typing import Optional, TextIO

from memory_system import (
    MemoryStore,
    backup_database,
    inspect_launch,
    launch_database,
    list_backups,
    prune_backups,
    start_over,
    upgrade_database,
)

from . import settings
from .identity import cli_owner_actor, shard_agent_actor
from .paths import MemoryV2Paths
from .add_commands import AddCommands
from .chat_commands import ChatCommands
from .console import _safe, _short
from .recall_commands import RecallCommands
from .vector_commands import VectorCommands


BACKUP_KEEP = 10


def _cmd_id() -> str:
    return str(uuid.uuid4())


class _Cli(VectorCommands, RecallCommands, AddCommands, ChatCommands):
    def __init__(self, paths: MemoryV2Paths, out: TextIO, console):
        self.paths = paths
        self.out = out
        self.console = console
        # For data-changing commands everything said is also shown on the
        # console window, so the owner sees the full preview there even when
        # an agent's tool captures stdout.
        self.mirror = False

    def say(self, line: str = "") -> None:
        print(line, file=self.out)
        if self.mirror:
            self.console.write(line + "\n")

    def confirm(self, code: str) -> bool:
        """Show ``code`` only on the console window and ask the owner to type
        it. Someone who cannot see that window cannot answer."""
        self.console.write(f"Confirmation code: {code}\n")
        answer = self.console.read_line("Type the confirmation code to continue: ")
        return answer.strip().lower() == code.lower()

    def open_store(self) -> Optional[MemoryStore]:
        state = inspect_launch(self.paths.database)
        if not state.is_healthy:
            self.say(f"Memory v2 is not healthy: {state.state} — {state.detail}")
            return None
        return MemoryStore(self.paths.database).open()

    # -- status / lifecycle -------------------------------------------------

    def status(self, args) -> int:
        state = inspect_launch(self.paths.database)
        self.say(f"State:        {state.state} — {state.detail}")
        self.say(f"Database:     {self.paths.database}")
        if state.database_id:
            self.say(f"Database ID:  {state.database_id}")
        stored = settings.stored_enabled(self.paths)
        switch = "ON" if stored else "OFF"
        if stored and settings.kill_switch_active():
            switch = "ON in settings, but forced OFF by AMBER_MEMORY_V2"
        self.say(f"Switch:       {switch}")
        self.say("Chat may use: " + ("yes" if settings.integration_allowed(self.paths)
                                     else "no (needs enabled AND healthy)"))
        self.chat_status_lines()
        backups = list_backups(self.paths.backups, self.paths.database)
        self.say(f"Backups:      {len(backups)}"
                 + (f" (newest {backups[-1].created_at})" if backups else ""))
        if state.is_healthy:
            with MemoryStore(self.paths.database) as store:
                pending = store.list_deletion_requests(status="pending")
                stored, current = store.count_memories()
            self.say(f"Memories:     {stored} stored, {current} current "
                     "(current = what ordinary reads show)")
            self.say(f"Pending deletion requests: {len(pending)}")
        return 0 if state.state in ("healthy", "not_born") else 1

    def init(self, args) -> int:
        before = inspect_launch(self.paths.database).state
        state = launch_database(self.paths.database)
        if before == "healthy":
            self.say(f"Already initialized. Database ID {state.database_id}. Nothing changed.")
        elif before == "unregistered":
            self.say(f"Finished an interrupted launch: birth certificate written for "
                     f"{state.database_id}.")
        else:
            self.say("Memory v2 database created (empty).")
            self.say(f"Database ID:  {state.database_id}")
            self.say(f"Birth certificate: {self.paths.certificate}")
            self.say("The switch is OFF; chat does not use Memory v2 until you run "
                     "`enable` and `chat-recall shadow` (or `on`).")
        return 0

    def start_over(self, args) -> int:
        archived = start_over(self.paths.database, confirmation=args.confirm)
        self.say("Archived (nothing was deleted):")
        for path in archived:
            self.say(f"  {path}")
        self.say("Run `init` to create a new empty database.")
        return 0

    def upgrade(self, args) -> int:
        info, backup = upgrade_database(self.paths.database, backup_dir=self.paths.backups)
        if backup is None:
            self.say(f"Already at schema version {info.schema_version}. Nothing changed.")
        else:
            self.say(f"Upgraded to schema version {info.schema_version}.")
            self.say(f"Pre-migration backup: {backup.path}")
            prune_backups(self.paths.backups, self.paths.database, keep=BACKUP_KEEP,
                          database_id=info.database_id)
        return 0

    # -- health / backups / switch -------------------------------------------

    def check_ids(self, args) -> int:
        """Read-only: rows whose ids would break the identifier rules (R1)."""
        store = self.open_store()
        if store is None:
            return 1
        with store:
            found = store.find_identifier_rule_violations()
        if not found:
            self.say("No rows break the identifier rules.")
            return 0
        self.say(f"{len(found)} value(s) break the identifier rules "
                 "(ids only; nothing was changed):")
        for table, row_id, field in found:
            self.say(f"  {table}  {row_id}  {field}")
        return 1

    def health(self, args) -> int:
        store = self.open_store()
        if store is None:
            return 1
        try:
            report = store.verify_invariants()
        finally:
            store.close()
        for name, value in report.counts:
            self.say(f"{name}: {value}")
        if report.ok:
            self.say("Health: OK")
            return 0
        self.say("Health: PROBLEMS FOUND")
        for problem in report.problems:
            self.say(f"  - {problem}")
        return 1

    def backup(self, args) -> int:
        info = backup_database(self.paths.database, self.paths.backups, label=args.label)
        self.say(f"Backup written and verified: {info.path}")
        # `backup` may run unattended, so it never deletes anything; removing
        # old backups stays behind the console gate (`prune-backups`).
        count = len(list_backups(self.paths.backups, self.paths.database,
                                 database_id=info.database_id))
        if count > BACKUP_KEEP:
            self.say(f"{count} backups of this database exist; run "
                     f"`prune-backups --keep {BACKUP_KEEP}` to remove older ones.")
        return 0

    def backups(self, args) -> int:
        found = list_backups(self.paths.backups, self.paths.database)
        if not found:
            self.say("No backups.")
        for b in found:
            self.say(f"{b.created_at}  {b.label:<14} {b.size_bytes:>9} bytes  {b.file_name}")
        return 0

    def prune(self, args) -> int:
        database_id = inspect_launch(self.paths.database).database_id
        if database_id is None:
            self.say("Cannot tell which backups belong to the current database "
                     "(it is missing or unreadable); nothing was pruned.")
            return 1
        # Only this database's backups: a previous database's (after a
        # start-over) are never pruned here.
        removed = prune_backups(self.paths.backups, self.paths.database, keep=args.keep,
                                database_id=database_id)
        self.say(f"Removed {len(removed)} backup(s).")
        return 0

    def enable(self, args) -> int:
        settings.set_enabled(self.paths, True)
        self.say("Switch: ON. (Chat uses Memory v2 only when it is also healthy, "
                 f"and as `chat-recall` says: now {settings.stored_recall_mode(self.paths)}.)")
        if settings.kill_switch_active():
            self.say("Note: AMBER_MEMORY_V2 currently forces it OFF.")
        return 0

    def disable(self, args) -> int:
        settings.set_enabled(self.paths, False)
        self.say("Switch: OFF.")
        return 0

    # -- browsing and deletion requests --------------------------------------

    def memories(self, args) -> int:
        store = self.open_store()
        if store is None:
            return 1
        with store:
            rows = store.list_memories(
                limit=args.limit, include_deleted=args.all, include_archived=args.all,
                include_expired=args.all, include_superseded=args.all,
                include_unapproved=args.all, include_pending_deletion=args.all)
        if not rows:
            self.say("No memories.")
        for m in rows:
            scope = m.scope_type if m.scope_type == "shared" else f"private:{_safe(m.agent_id)}"
            self.say(f"{m.id[:8]}  {m.memory_type:<10} {scope:<18} v{m.row_version}  "
                     f"{_short(m.text)}")
        return 0

    def search(self, args) -> int:
        """Read-only full-text search. --as SHARD shows exactly what that
        shard's agent would find (its own private memories plus shared)."""
        store = self.open_store()
        if store is None:
            return 1
        options = dict(mode=args.mode, include_history=args.history, limit=args.limit)
        with store:
            if args.as_shard:
                view = store.agent_view(shard_agent_actor(args.as_shard))
                hits = view.search(args.query, **options)
            else:
                hits = store.search_memories(args.query, **options)
        if not hits:
            self.say("No matches.")
        for hit in hits:
            m = hit.memory.record
            scope = m.scope_type if m.scope_type == "shared" else f"private:{_safe(m.agent_id)}"
            old = "" if hit.memory.is_current else "  (old version)"
            self.say(f"{m.id[:8]}  {hit.score:6.2f}  {scope:<18}{old}  {_short(m.text)}")
        return 0

    def supersessions(self, args) -> int:
        """Read-only: recent supersessions made by agents (old -> new)."""
        store = self.open_store()
        if store is None:
            return 1
        with store:
            rows = store.list_agent_supersessions(limit=args.limit)
            if not rows:
                self.say("No supersessions by agents.")
            for r in rows:
                old = store.get_memory(r.old_memory_id, include_hidden=True)
                new = store.get_memory(r.new_memory_id, include_hidden=True)
                self.say(f"{r.occurred_at}  by {_safe(r.actor_id)}")
                self.say(f"    old {r.old_memory_id[:8]}: {_short(old.text)}")
                self.say(f"    new {r.new_memory_id[:8]}: {_short(new.text)}")
        return 0

    def requests(self, args) -> int:
        store = self.open_store()
        if store is None:
            return 1
        with store:
            rows = store.list_deletion_requests(
                status=None if args.status == "all" else args.status)
        if not rows:
            self.say("No deletion requests." if args.status == "all"
                     else f"No {args.status} deletion requests.")
        for r in rows:
            self.say(f"{r.id}  {r.status:<9} {r.action:<11} by {_safe(r.requested_by_id)}  "
                     f"memory {r.target_memory_id[:8]}")
        return 0

    def approve(self, args) -> int:
        store = self.open_store()
        if store is None:
            return 1
        with store:
            req = store.get_deletion_request(args.request_id)
            if req.status != "pending":
                self.say(f"Request is already {req.status}.")
                return 1
            mem = store.get_memory(req.target_memory_id, include_hidden=True)
            self.say(f"Request:  {req.action} requested by {_safe(req.requested_by_id)}")
            # Stored text sits on its own indented line under its label, with
            # newlines and control codes escaped, so it cannot pose as a line
            # of the preview.
            self.say("Reason:")
            self.say(f"    {_safe(req.reason)}")
            self.say("Memory:")
            self.say(f"    {_safe(mem.text)}")
            if mem.row_version != req.target_row_version:
                self.say("WARNING: this memory changed since the request was filed "
                         f"(v{req.target_row_version} -> v{mem.row_version}). "
                         "Review the current text above.")
            replaced = [l for l in store.list_memory_links(mem.id, direction="outgoing")
                        if l.link_type == "supersedes"]
            if replaced and req.action == "soft_delete":
                self.say(f"Note: this memory replaced {len(replaced)} older version(s). "
                         "After a soft delete the older version becomes current again "
                         "(restoring this memory reverses that).")
            plan = None
            if req.action == "hard_delete":
                plan = store.inspect_hard_delete(mem.id)
                self.say(f"PERMANENT deletion of {len(plan.memory_group)} memory(ies); "
                         f"{len(plan.retained_source_ids)} evidence source(s) are kept.")
                if plan.archived_older_ids:
                    self.say(f"{len(plan.archived_older_ids)} older version(s) this memory "
                             "replaced will be ARCHIVED (not deleted), so they do not "
                             "silently become current again.")
                count = len(list_backups(self.paths.backups, self.paths.database,
                                         database_id=store.get_database_info().database_id))
                if count:
                    self.say(f"WARNING: {count} backup(s) still contain this memory. "
                             "After approving, run `prune-backups --keep 0` to purge them.")
            if not self.confirm(req.id[:6]):
                self.say("Cancelled. Nothing changed.")
                return 1
            store.approve_deletion_request(
                cli_owner_actor(), _cmd_id(), request_id=req.id,
                expected_version=mem.row_version, reason=args.reason, plan=plan)
        self.say("Approved.")
        return 0

    def reject(self, args) -> int:
        store = self.open_store()
        if store is None:
            return 1
        with store:
            store.reject_deletion_request(cli_owner_actor(), _cmd_id(),
                                          request_id=args.request_id, reason=args.reason)
        self.say("Rejected. The memory is visible again.")
        return 0

    def reject_agent(self, args) -> int:
        store = self.open_store()
        if store is None:
            return 1
        with store:
            receipt = store.reject_pending_requests_from(
                cli_owner_actor(), _cmd_id(), requested_by_id=args.agent_id,
                reason=args.reason)
        self.say(f"Rejected {len(receipt.outcome_ids('deletion_request'))} request(s) "
                 f"from {args.agent_id}.")
        return 0
