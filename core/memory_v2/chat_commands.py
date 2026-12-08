"""The owner's chat-integration commands (Stage 6), mixed into commands._Cli.

    chat-recall off|shadow|on      what chat does with recall (console code)
    timezone VALUE                 auto | Asia/Singapore | +08:00 (console code)
    recall-log [--limit N]         read-only: what recall did on recent chat turns

`chat-recall` only matters while the main switch (`enable`) is ON:
- off     chat never asks Memory v2;
- shadow  recall runs on each web chat turn and is logged, the prompt is
          unchanged (look at it with `recall-log`);
- on      the recalled memories are added to the shard's prompt.

`recall-log` shows the memories' current text by looking each id up in the
database; the log itself stores no text. Like every command here, never
expose these to an LLM.
"""

from memory_system import MemoryStore, NotFoundError, inspect_launch

from . import recall_log, settings
from .console import _safe, _short
from .owner_time import normalize_timezone, owner_now


class ChatCommands:
    """Methods of _Cli; self.say and self.paths come from it."""

    def chat_status_lines(self) -> None:
        """Two lines for `status`."""
        stored = settings.stored_recall_mode(self.paths)
        effective = settings.recall_mode(self.paths)
        note = "" if stored == effective else " (not in effect: the switch is OFF)"
        self.say(f"Chat recall:  {stored}{note}")
        now = owner_now(self.paths)
        self.say(f"Timezone:     {settings.stored_timezone(self.paths)} "
                 f"(owner's time now: {now.strftime('%Y-%m-%d %H:%M %z')})")

    def chat_recall(self, args) -> int:
        settings.set_recall_mode(self.paths, args.mode)
        self.say(f"Chat recall: {args.mode}.")
        if args.mode != "off" and not settings.is_enabled(self.paths):
            self.say("Note: the main switch is OFF, so chat still does not use "
                     "Memory v2. Run `enable` as well.")
        if args.mode != "off":
            self.say("The running web UI picks this up on the next chat turn; the "
                     "first turns go without memories while the model loads.")
        return 0

    def timezone(self, args) -> int:
        try:
            value = normalize_timezone(args.value)
        except ValueError as exc:
            self.say(f"Not changed: {exc}")
            return 1
        settings.set_timezone(self.paths, value)
        now = owner_now(self.paths)
        self.say(f"Timezone: {value}. Owner's time now: "
                 f"{now.strftime('%Y-%m-%d %H:%M %z')}.")
        return 0

    def recall_log(self, args) -> int:
        entries = recall_log.read_last(self.paths, args.limit)
        if not entries:
            self.say("No chat recall has been logged yet.")
            return 0
        store = None
        if inspect_launch(self.paths.database).is_healthy:
            store = MemoryStore(self.paths.database).open()
        try:
            for e in entries:
                memories = e.get("memories") or []
                self.say(f"{_safe(e.get('at', '?'))}  {_safe(e.get('shard', '?'))}  "
                         f"{_safe(e.get('mode', '?'))}  {_safe(e.get('outcome', '?'))}  "
                         f"{len(memories)} memory(ies), {e.get('tokens', 0)} tokens, "
                         f"{e.get('ms', '?')} ms"
                         + (f"  [{_safe(e['route'])}]" if e.get("route") else "")
                         + (f"  ({_safe(e['detail'])})" if e.get("detail") else ""))
                for m in memories:
                    self.say(f"    {_safe(str(m.get('id', ''))[:8])}  {_safe(m.get('why', '')):<9}  "
                             f"{self._logged_text(store, m.get('id'))}")
        finally:
            if store is not None:
                store.close()
        return 0

    @staticmethod
    def _logged_text(store, memory_id) -> str:
        if store is None or not isinstance(memory_id, str):
            return "(text unavailable)"
        try:
            return _short(store.get_memory(memory_id, include_hidden=True).text)
        except NotFoundError:
            return "(no longer in the database)"
        except Exception:
            return "(text unavailable)"
