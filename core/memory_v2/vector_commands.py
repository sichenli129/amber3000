"""The owner's meaning-search commands (Stage 4), mixed into commands._Cli.

    embedder                       which embedder is chosen, and coverage
    embedder-use PRESET [--base-url URL]   choose one (console code)
    embedder-download              download the chosen local model (console code)
    embed [--limit N]              embed memories that lack a vector (console code;
                                   says first whether text leaves this PC)
    vsearch "QUERY" [--as SHARD] [--history] [--limit N] [--min-score X]
    drop-embeddings KEY            delete one embedder's vectors (console code)

`embedder` and `vsearch` are read-only. `vsearch` sends only the query text
to the embedder. Like every command here, never expose these to an LLM.
"""

from memory_system import MemoryStore, inspect_launch

from .console import _safe, _short, new_code
from .embedders import PRESETS, build_embedder, read_choice, write_choice
from .identity import shard_agent_actor


class VectorCommands:
    """Methods of _Cli; self.say / self.confirm / self.open_store come from it."""

    def _store_with_embedder(self):
        """(store, choice) opened with the chosen embedder, or (None, None)."""
        state = inspect_launch(self.paths.database)
        if not state.is_healthy:
            self.say(f"Memory v2 is not healthy: {state.state} — {state.detail}")
            return None, None
        try:
            choice = read_choice(self.paths)
            if choice is None:
                self.say("No embedder chosen yet. See `embedder` and `embedder-use`.")
                return None, None
            embedder = build_embedder(choice)
        except ValueError as exc:
            self.say(f"Embedder not usable: {exc}")
            return None, None
        return MemoryStore(self.paths.database, embedder=embedder).open(), choice

    def embedder(self, args) -> int:
        try:
            choice = read_choice(self.paths)
        except ValueError as exc:
            self.say(f"Embedder settings are broken: {exc}")
            return 1
        if choice is None:
            self.say("Embedder:     none chosen (meaning search is off)")
        else:
            p = choice.preset
            where = "this PC (no text leaves it)" if p.provider == "local" else \
                f"API {choice.base_url or p.base_url} (memory text is sent there)"
            self.say(f"Embedder:     {p.name} — {p.model}, {p.dimensions} dims")
            self.say(f"Runs on:      {where}")
            self.say(f"Vector key:   {p.key}")
        self.say("Presets:      " + ", ".join(sorted(PRESETS)))
        state = inspect_launch(self.paths.database)
        if state.is_healthy:
            with MemoryStore(self.paths.database) as store:
                status = store.embedding_status()
            self.say(f"Eligible memories: {status.eligible}")
            for key, count in status.by_key:
                self.say(f"  vectors of {key}: {count}")
        return 0

    def embedder_use(self, args) -> int:
        write_choice(self.paths, args.preset, args.base_url)
        preset = PRESETS[args.preset]
        self.say(f"Embedder set to {preset.name} ({preset.note}).")
        self.say("Run `embed` to create vectors for it.")
        return 0

    def embedder_download(self, args) -> int:
        choice = read_choice(self.paths)
        if choice is None or choice.preset.provider != "local":
            self.say("The chosen embedder is not a local model; nothing to download.")
            return 1
        from .embedders.local import download_model
        self.say(f"Downloading {choice.preset.model} from ModelScope...")
        self.say(f"Saved to {download_model(choice.preset)}")
        return 0

    def embed(self, args) -> int:
        store, choice = self._store_with_embedder()
        if store is None:
            return 1
        with store:
            status = store.embedding_status()
            todo = status.missing if args.limit is None else min(status.missing, args.limit)
            if todo == 0:
                self.say("Every eligible memory already has a vector. Nothing to do.")
                return 0
            p = choice.preset
            self.say(f"About to embed {todo} memory(ies) with {p.name}.")
            if p.provider == "local":
                self.say("The model runs on this PC: no memory text leaves it.")
            else:
                self.say(f"Their TEXT WILL BE SENT to {choice.base_url or p.base_url}. "
                         "Vectors are stored only in the local database.")
            if not self.confirm(new_code()):
                self.say("Cancelled. Nothing changed.")
                return 1
            report = store.sync_embeddings(limit=args.limit)
        self.say(f"Embedded {report.embedded}; skipped {report.skipped} "
                 "(changed while embedding; run again to retry).")
        return 0

    def vsearch(self, args) -> int:
        store, choice = self._store_with_embedder()
        if store is None:
            return 1
        min_score = args.min_score
        if min_score is None:
            min_score = choice.preset.min_score  # calibrated default, if any
        options = dict(include_history=args.history, limit=args.limit,
                       min_score=min_score)
        with store:
            if args.as_shard:
                view = store.agent_view(shard_agent_actor(args.as_shard))
                hits = view.vector_search(args.query, **options)
            else:
                hits = store.vector_search_memories(args.query, **options)
            missing = store.embedding_status().missing
        if not hits:
            self.say("No matches." + (f" (scores below {min_score} are hidden; "
                                      "--min-score -1 shows everything)"
                                      if min_score is not None else ""))
        for hit in hits:
            m = hit.memory.record
            scope = m.scope_type if m.scope_type == "shared" else f"private:{_safe(m.agent_id)}"
            old = "" if hit.memory.is_current else "  [older version]"
            self.say(f"{m.id[:8]}  {hit.score:5.3f}  {scope:<18}{old}  {_short(m.text)}")
        if missing:
            self.say(f"({missing} eligible memory(ies) have no vector yet; run `embed`.)")
        return 0

    def drop_embeddings(self, args) -> int:
        store = self.open_store()
        if store is None:
            return 1
        with store:
            removed = store.drop_embeddings(args.key)
        self.say(f"Deleted {removed} vector(s) of {_safe(args.key)}.")
        return 0
