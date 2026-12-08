"""The owner's `add` command (Stage 6), mixed into commands._Cli.

    add "TEXT" [--private-to SHARD] [--event YYYY-MM-DD]
    add --file NOTES.txt [--private-to SHARD]

Until the Stage 7 write pipeline exists, this is the only way real memories
get into the database: the owner types them. Each memory is written with
owner authority, with its own evidence source (a hand-written note), as a
plain fact about the owner:

- shared by default (every shard may recall it); `--private-to Ivy` makes it
  that shard's private memory;
- `--event 2026-11-09` records a dated event (a calendar day) instead of a
  standing fact.

A notes file holds one memory per line; empty lines and lines starting with
`#` are skipped; a line may start with `[2026-11-09]` to make it a dated
event. A text that already exists as a current memory is skipped.

The full preview is shown on the console window and needs the typed code.
Nothing is embedded here: run `embed` afterwards so meaning search finds the
new memories. Like every command here, never expose it to an LLM.
"""

import re
import uuid
from datetime import date

from memory_system import schema

from .console import _short, new_code
from .identity import cli_owner_actor, is_shard

MAX_NOTES = 200
_DATED = re.compile(r"\[(\d{4}-\d{2}-\d{2})\]\s*(.*)")


def _day(text: str) -> str:
    """A valid calendar day as YYYY-MM-DD, or ValueError."""
    return date.fromisoformat(text).isoformat()


def read_notes(path: str) -> list:
    """[(text, event day or None)] from a notes file; ValueError when unusable."""
    notes = []
    with open(path, encoding="utf-8-sig") as fh:
        for number, raw in enumerate(fh, 1):
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            day, match = None, _DATED.fullmatch(line)
            if match:
                try:
                    day = _day(match.group(1))
                except ValueError:
                    raise ValueError(f"line {number}: {match.group(1)} is not a date")
                line = match.group(2).strip()
                if not line:
                    raise ValueError(f"line {number}: a date with no text")
            notes.append((line, day))
    if len(notes) > MAX_NOTES:
        raise ValueError(f"{len(notes)} notes; at most {MAX_NOTES} per file")
    return notes


class AddCommands:
    """Methods of _Cli; self.say / self.confirm / self.open_store come from it."""

    def add(self, args) -> int:
        try:
            if bool(args.text) == bool(args.file):
                raise ValueError('give either "TEXT" or --file PATH')
            if args.file:
                if args.event:
                    raise ValueError("--event goes with one TEXT; in a file, start "
                                     "the line with [YYYY-MM-DD]")
                notes = read_notes(args.file)
            else:
                notes = [(args.text.strip(), _day(args.event) if args.event else None)]
            if args.private_to and not is_shard(args.private_to):
                raise ValueError(f"no shard folder is named exactly "
                                 f"{_short(args.private_to, 40)!r}")
        except (ValueError, OSError) as exc:
            self.say(f"Cannot add: {exc}")
            return 1
        store = self.open_store()
        if store is None:
            return 1
        scope = f"private to {args.private_to}" if args.private_to else "shared"
        with store:
            existing = {m.text for m in store.list_memories(limit=100_000)}
            fresh, seen = [], set()
            for text, day in notes:
                normalized = schema.normalize_text(text)
                if normalized and normalized not in existing and normalized not in seen:
                    seen.add(normalized)
                    fresh.append((normalized, day))
            skipped = len(notes) - len(fresh)
            if not fresh:
                self.say("Nothing to add: every text is empty or already a memory.")
                return 0
            self.say(f"About to add {len(fresh)} memory(ies), {scope}:")
            for text, day in fresh:
                self.say(f"    {'[' + day + '] ' if day else ''}{_short(text, 100)}")
            if skipped:
                self.say(f"({skipped} skipped: empty or already a memory.)")
            if not self.confirm(new_code()):
                self.say("Cancelled. Nothing changed.")
                return 1
            owner = cli_owner_actor()
            for text, day in fresh:
                source = store.create_source(
                    owner, str(uuid.uuid4()), source_type="manual_import",
                    speaker_role="user", content=text, channel="cli",
                ).outcome_ids("source")[0]
                fields = dict(
                    text=text, memory_type="semantic", subject_type="user",
                    subject_id="owner", attributed_to="user", scope_type="shared",
                    content_mode="factual", epistemic_status="asserted",
                    event_status="not_applicable", evidence=[(source, "primary")])
                if day:
                    fields.update(memory_type="episodic", event_status="completed",
                                  event_at=day + "T00:00:00Z",
                                  event_time_precision="day")
                if args.private_to:
                    fields.update(scope_type="agent_private", agent_id=args.private_to)
                store.create_memory(owner, str(uuid.uuid4()), **fields)
        self.say(f"Added {len(fresh)} memory(ies). Run `embed` so meaning search "
                 "can find them.")
        return 0
