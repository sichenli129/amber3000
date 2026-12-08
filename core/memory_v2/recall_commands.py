"""The owner's recall inspection command (Stage 5), mixed into commands._Cli.

    recall "MESSAGE" --as SHARD [--now ISO] [--budget N] [--max N] [--min-score X]

Shows exactly what ``memory_system.retrieval.recall`` would hand that shard for one
chat message: the Router's decision, which searches ran, and the chosen
memories with why each was chosen and what it costs in tokens. Nothing is
written and no chat is involved: this is the "shadow mode" view for checking
retrieval before Stage 6 wires it into a shard.

Read-only. With an embedder chosen, the message text is sent to it (a local
model keeps it on this PC); without one, recall searches by words only and
says so. Like every command here, never expose it to an LLM.
"""

from datetime import datetime

from memory_system import MemoryStore, inspect_launch, recall

from .console import _safe, _short
from .embedders import build_embedder, read_choice
from .identity import shard_agent_actor
from .owner_time import owner_now


class RecallCommands:
    """Methods of _Cli; self.say and self.paths come from it."""

    def recall(self, args) -> int:
        state = inspect_launch(self.paths.database)
        if not state.is_healthy:
            self.say(f"Memory v2 is not healthy: {state.state} — {state.detail}")
            return 1
        now = owner_now(self.paths)
        if args.now:
            try:
                now = datetime.fromisoformat(args.now)
            except ValueError:
                now = None
            if now is None or now.tzinfo is None:
                self.say("--now needs a time with a timezone, for example "
                         "2026-11-10T12:00:00+08:00")
                return 1
        embedder, min_score = None, args.min_score
        try:
            choice = read_choice(self.paths)
            if choice is not None:
                embedder = build_embedder(choice)
                if min_score is None:
                    min_score = choice.preset.min_score
        except ValueError as exc:
            self.say(f"Embedder not usable ({exc}); searching by words only.")
        with MemoryStore(self.paths.database, embedder=embedder) as store:
            view = store.agent_view(shard_agent_actor(args.as_shard))
            result = recall(view, args.message, now=now, min_score=min_score,
                            token_budget=args.budget, max_memories=args.max)
        decided = result.route
        if not decided.search:
            self.say(f"Route: no search ({decided.reason}). Nothing would be added "
                     "to the prompt.")
            return 0
        window = "none"
        if decided.window:
            window = (f"{decided.window[0].date()} to {decided.window[1].date()} "
                      "(end not included)")
            if decided.window_only:
                window += ", and nothing else is asked"
        self.say(f"Route: search; older versions: {'yes' if decided.history else 'no'}; "
                 f"time window: {window}  [{decided.reason}]")
        if decided.at:
            self.say(f"       facts as they were on {decided.at.date()}")
        if result.degraded:
            self.say(f"Meaning search did not take part ({result.degraded}): "
                     "results are by words only.")
        elif result.methods:
            self.say(f"Searched by: {' + '.join(result.methods)}"
                     + (f"; min_score {min_score}" if min_score is not None else ""))
        if not result.memories:
            self.say("No memory would be added to the prompt.")
            return 0
        self.say(f"{len(result.memories)} memory(ies), about {result.tokens} tokens, "
                 f"for {_safe(args.as_shard)}:")
        for item in result.memories:
            record = item.memory.record
            score = "     " if item.score is None else f"{item.score:5.3f}"
            self.say(f"  {record.id[:8]}  {item.why:<9}  {score}  {_short(item.line)}")
        return 0
