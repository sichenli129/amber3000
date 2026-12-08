# Integrating `memory_system` into an agent host

This guide is written for the AI coding agent (or developer) wiring
`memory_system` into a new host: a custom agent, a multi-agent system, or a
coding assistant. Follow it top to bottom. Package version `0.5.0`, schema
version `2`. License: MIT (see `LICENSE`).

## 0. What you are getting (read first)

`memory_system` is a **governed long-term memory store**: one SQLite file per
owner holding evidence (`sources`), reusable statements (`memories`),
provenance, history links, an append-only audit ledger, and an agent
deletion-request inbox. It enforces who may write, edit, and delete.

It is **not yet a complete RAG system**. Available today: structured storage,
lifecycle, permissions, audit, structured listing, privacy-filtered agent read
views, bilingual (Chinese–English) full-text search with time filters,
meaning (vector) search with an embedder the host supplies (section 9a), and
merged search plus `recall`, which turns a chat message into the few memories
worth putting in a prompt (section 9b). Not available yet: a reranking model,
automatic LLM extraction, a `remember` (write) facade, ready-made LLM tool
definitions, or an MCP server. Do not tell the user those work.

It uses only the Python standard library (tested on Python 3.13). It makes no
network calls itself. Memory text and queries leave the computer only through
the embedder object the host passes in, and only if that embedder is a remote
API.

## 1. Install and self-check

1. Copy the whole `memory_system/` folder into the host project, at a place
   where `import memory_system` works (usually the project root).
2. From the folder that contains `memory_system/`, run its own tests:

   ```text
   python -m unittest discover -s memory_system/tests -t . -v
   ```

   All tests must pass before you wire anything. They use temporary databases
   and fictional data only.

## 2. Core concepts in one minute

- **Owner**: the one human whose memory this database holds. One database
  file per owner; several people (for example 1–5) means several files.
- **Agent**: an LLM agent acting in the host, identified by a stable
  `agent_id` such as `"assistant"`, `"researcher"`, or `"claude-code"`.
- **Scope**: `shared` (visible to every agent of this owner) or
  `agent_private` (visible only to the agent named in `agent_id`).
- **Source**: original evidence, such as one message. **Memory**: a reusable
  statement, which must cite at least one `primary` source.
- **History is never rewritten**: a changed fact is a new memory that
  `supersedes` the old one. Typos are corrected through an audited operation.
- **Channel**: where evidence arrived, as a lowercase slug of your choosing
  (`cli`, `web`, `discord`, `claude-code`, ...).

## 3. What the host adapter must do

Write one thin adapter module in the host (not inside `memory_system/`). It is
responsible for:

1. **Choosing the database path** per owner, outside version control
   (gitignore the database, its `-wal`/`-shm` files, the `<stem>.launch.json`
   birth certificate, and your backup folder), then calling
   `launch_database(path)` from an explicit owner command at setup (see
   section 8). Never create the database automatically when the host starts.
2. **Authenticating identity and building `ActorContext`** in trusted code:
   - `ActorContext("agent", "<agent_id>")` for writes triggered by an LLM agent;
   - `ActorContext("system", "<component>")` for reviewed deterministic host
     code (for example a maintenance job);
   - `ActorContext("owner", "owner")` **only** from a human-authenticated path:
     a CLI command the owner typed, or a logged-in UI action.
   **Never let an LLM choose or construct its own `ActorContext`, and never
   expose owner-only operations as LLM tools.**
3. **Mapping host concepts**: your agent names become `agent_id`; your
   surfaces become `channel` slugs; `subject_id` and `conversation_id` must be
   short ids (`[A-Za-z0-9_.-]`, at most 64 characters), never sentences; the owner is `subject_type="user",
   subject_id="owner"` (or any stable id you choose).
4. **Command IDs**: generate a fresh UUID string for each intended action and
   reuse the *same* ID when retrying that action after a crash or timeout. An
   identical retry returns the original receipt; reusing an ID for a different
   command raises `DuplicateCommandError`.
5. **Versions**: operations on an existing memory take `expected_version` (the
   `row_version` you last read). A mismatch raises `StaleWriteError`: reload,
   then decide again.
6. **Errors**: catch the domain errors below; never parse raw SQLite errors.

| Error | Meaning | Usual host reaction |
|---|---|---|
| `ValidationError` | bad input | fix the call |
| `NotFoundError` | id unknown or hidden | reload or report |
| `AuthorizationError` | actor not allowed | do not retry; route to the owner |
| `StaleWriteError` | record changed since you read it | reload, decide again |
| `ConflictError` | state conflict (duplicate, changed plan, already resolved) | reload, re-preview |
| `DependencyError` | dependency rule violated | inspect dependencies |
| `DuplicateCommandError` | command ID reused for a different command | new command ID |
| `SchemaVersionError` | database newer or older than this code | upgrade code or migrate |
| `StorageError` | file/database problem | stop, alert the owner |
| `EmbedderError` | the host's embedder failed (network, quota, wrong shape) | answer without meaning search; never widen access |

## 4. Permissions

| Operation | owner | system | agent |
|---|---|---|---|
| create source / memory, add evidence | yes | yes | yes, own scope or `shared` |
| create `supports` / `contradicts` / `derived_from` link | yes | yes | yes, visible memories |
| `supersede_memory` (record a changed fact) | yes | yes | yes, visible memories, replacement in the same scope |
| correct text, update metadata, set expiration | yes | yes | no |
| remove evidence or link, change evidence role | yes | yes | no |
| archive / unarchive, soft delete / restore | yes | yes | no |
| `request_deletion` / withdraw own request | yes | yes | yes, visible memories |
| approve / reject deletion requests | yes | no | no |
| hard delete, erase source, approve / reject procedures | yes | no | no |

An agent may not write into another agent's private scope, cite another
agent's private source, or build on another agent's private memory.
Agent-created procedural memories stay `pending` until the owner approves them.

## 5. Quickstart (executed by the package tests)

<!-- quickstart:start -->
```python
import uuid

from memory_system import ActorContext, MemoryStore, launch_database

DB_PATH = "my_agent_memory.sqlite3"   # the host chooses (and gitignores) this path
launch_database(DB_PATH)              # explicit owner setup step; safe to repeat

agent = ActorContext(actor_type="agent", actor_id="my-agent")
owner = ActorContext(actor_type="owner", actor_id="owner")  # human-authenticated paths only


def new_command_id() -> str:
    return str(uuid.uuid4())


with MemoryStore(DB_PATH) as store:
    # 1. Evidence: what was actually said.
    source_id = store.create_source(
        agent, new_command_id(),
        source_type="conversation", speaker_role="user",
        content="I prefer tea over coffee.", channel="cli",
    ).outcome_ids("source")[0]

    # 2. Memory: the reusable statement, citing its evidence.
    memory_id = store.create_memory(
        agent, new_command_id(),
        text="The owner prefers tea over coffee.",
        memory_type="semantic", subject_type="user", subject_id="owner",
        attributed_to="user", scope_type="shared",
        content_mode="factual", epistemic_status="asserted",
        event_status="not_applicable",
        evidence=[(source_id, "primary")],
    ).outcome_ids("memory")[0]

    # 3. Structured read (this is not semantic search).
    texts = [m.text for m in store.list_memories(subject_id="owner")]
    assert texts == ["The owner prefers tea over coffee."]

    # 4. The agent cannot delete; it asks. The memory is hidden while pending.
    request = store.request_deletion(
        agent, new_command_id(), memory_id=memory_id,
        action="soft_delete", reason="owner_request",   # agents: reason codes only
    )
    assert store.list_memories(subject_id="owner") == ()

    # 5. The owner decides, through a human-authenticated path.
    store.approve_deletion_request(
        owner, new_command_id(), request_id=request.id,
        expected_version=1, reason="confirmed by the owner",
    )
```
<!-- quickstart:end -->

## 6. The owner's review path for deletion requests

Build this into an owner-only CLI command or logged-in UI, never an LLM tool:
(Show the preview on the console window itself, such as `CONOUT$` on Windows
or `/dev/tty`, and ask the owner to type a short code shown only there, read
from the console keyboard device, not stdin, with a timeout: stdin and stdout
can be redirected or captured by an agent's tool, and on Windows stdin from
`NUL` even reports a terminal. amber3000's `core/memory_v2/` is an example.)
(Show stored text safely: memory text and reasons may come from an LLM, so
escape control and format characters, such as ANSI escapes, carriage returns and
bidi overrides, before displaying them, or they can disguise what is approved.)

1. `store.list_deletion_requests(status="pending")` shows the inbox.
2. For each request, show the memory with
   `store.get_memory(request.target_memory_id, include_hidden=True)`. If its
   `row_version` differs from `request.target_row_version`, show "changed since
   requested".
3. Approve with `approve_deletion_request(owner, cmd, request_id=...,
   expected_version=<row_version you displayed>, reason=...)`. For a
   `hard_delete` request, first show `store.inspect_hard_delete(memory_id)` and
   pass that plan as `plan=`. Or reject with `reject_deletion_request(...)`.
4. Agents may replace a shared memory with a shared one (an audited,
   recoverable edit). Show `store.list_agent_supersessions()` to the owner so
   such edits stay visible.
5. If one agent floods the inbox, use `reject_pending_requests_from(owner, cmd,
   requested_by_id="<agent_id>")`.

## 7. Never do

- Never pass an LLM's free text as an agent's `reason`. Agents may only use
  `None` or one of `schema.AGENT_REASON_CODES`; anything else is rejected.
  The owner's reasons are free text, so the owner should not quote private
  content in them (a hard-deletion tombstone keeps its reason).

- Never give an LLM tool the `MemoryStore` itself; give it an `agent_view`.
- Never expose `sync_embeddings`, `drop_embeddings` or the owner's
  `vector_search_memories` as LLM tools; an agent searches by meaning only
  through `view.vector_search`.
- Never let an LLM choose its `ActorContext`, and never expose approve/reject,
  hard delete, source erasure, or procedure approval as LLM tools.
- Never write SQL against the database; use `MemoryStore` only.
- Never put secrets, credentials, API keys, or raw system prompts in source
  content, memory text, or metadata. Credential-like metadata keys are
  rejected, but content is not scanned.
- Never point tests at a real owner database; use temporary paths.
- Never edit files inside `memory_system/` for host-specific behavior; put it
  in your adapter.
- Never add host-specific values to the schema. If the schema must change, it
  needs a reviewed migration.

## 8. Launch, health, backups, and upgrades

- **Birth.** `launch_database(path)` is the only call that creates a database.
  It also writes a birth certificate `<stem>.launch.json` next to it (no
  private data). Run it from an explicit owner command, never on host startup.
- **State.** `inspect_launch(path).state` is one of `not_born`, `healthy`,
  `damaged`, `missing` (certificate but no file: restore a backup),
  `wrong_file` (another database put in place), `unregistered` (interrupted
  launch: run `launch_database` again), or `needs_upgrade`. Inspection never
  creates or repairs anything. Use the store only when the state is `healthy`.
- **Health.** `store.verify_invariants()` is a deep, read-only check-up
  returning a `HealthReport` (problems name ids only, never text).
- **Backups.** `backup_database(path, backup_dir)` writes a verified copy;
  `list_backups` and `prune_backups(..., keep=N)` manage them. A backup keeps
  memories that are hard-deleted later: warn the owner when previewing a hard
  deletion and offer `prune_backups(..., keep=0)`.
- **Physical deletion.** Connections use `secure_delete`, and the store
  truncates the WAL after hard deletion, so erased text does not linger in the
  database files.
- **Upgrades.** `upgrade_database(path, backup_dir=...)` applies reviewed
  schema steps after a verified pre-migration backup. Released: `1 → 2` adds
  the derived `memory_embeddings` table (no existing row changes). A version 1
  database reports `needs_upgrade` and the store refuses to open it until the
  owner runs the upgrade. A new database is created directly at the current
  version.
- **Starting over.** `start_over(path, confirmation="START OVER")` archives the
  database and certificate (nothing is deleted) so a fresh launch is possible.

## 9. Single-agent and multi-agent hosts

- **Single agent**: give it one `agent_id`; use `shared` for facts about the
  owner and `agent_private` for the agent's own episodes and promises.
- **Multiple agents**: every agent uses the same database file of the owner,
  each with its own `agent_id`. `shared` memories are common knowledge;
  `agent_private` memories stay with their agent. Each write is audited under
  the agent that made it.
- **Concurrency**: SQLite WAL mode with a 5-second busy timeout. Several
  processes may share one file at personal scale; writes serialize.
- **Threads**: a `MemoryStore` holds one SQLite connection, and a connection
  belongs to the thread that opened it. In a threaded host (a web server) do
  not share one store between request threads: either open a store per thread,
  or give one worker thread the store and send it requests through a queue
  (each store builds its own in-RAM search indexes, so one worker is cheaper).
  An embedder that loads a model should be loaded once, in the background,
  never on a request (amber3000's `core/memory_v2/chat_recall.py` is an example).
- **Reads for an agent use a read view.** Trusted host code builds
  `view = store.agent_view(ActorContext("agent", "<agent_id>"))` and gives the
  agent's tool only `view`, never the store. The view shows `shared` memories
  plus that agent's own `agent_private` ones, and hides soft-deleted, archived,
  expired, unapproved, and pending-deletion memories. It returns
  `VisibleMemory(record, is_current)`; `include_history=True` adds superseded
  versions with `is_current=False`. A hidden memory and an unknown id raise the
  same `NotFoundError`. `view.list_my_deletion_requests()` shows the agent its
  own requests only. A newer version replaces an older one only while that
  newer version is itself visible to the reader, so soft-deleting a replacement
  brings the older version back (tell the owner when approving such a delete).
  A private replacement of a shared memory does not retract it from other
  agents; to retract shared information, archive or delete it.
- **Search for an agent:** `view.search("cheesecake 太甜", mode="all")` returns
  `SearchHit(memory, score)` best first, inside that agent's visibility only.
  Use `mode="any"` for loose natural-language queries, `include_history=True`
  plus `valid_at=...` for "what was true then". Keep queries short keywords;
  `all` mode needs every word to appear. The owner's equivalent is
  `store.search_memories(...)`, which sees every scope: never give it to an LLM.
- The store's own reads (`get_memory`, `list_memories`, `list_operations`,
  `get_source`, ...) take no actor and see everything they are asked for. They
  are for the owner's paths and reviewed host code only.

## 9a. Meaning (vector) search

1. **Write an embedder** in the host (never inside `memory_system/`): any
   object with `key` (names the model and settings; change it whenever they
   change), `dimensions`, `embed_documents(texts)` and `embed_query(text)`.
   It may wrap a local model or an API. If it calls an API, the memory text
   is sent there: tell the owner.
2. **Open the store with it**: `MemoryStore(path, embedder=my_embedder)`.
3. **Keep vectors in step**: after writes, trusted host code (not an LLM)
   calls `store.sync_embeddings()`. It is safe to repeat and to interrupt;
   only memories without a vector for their current text are embedded, and
   hidden or deleting text is never sent. `store.embedding_status()` shows
   coverage. A memory without a vector is not found by meaning search yet.
4. **Search**: `view.vector_search("where does the owner study", limit=5,
   min_score=...)` for an agent, `store.vector_search_memories(...)` for the
   owner. Scores are cosine similarities for this embedder only; calibrate
   `min_score` per model on your own evaluation set (amber3000's is in
   `core/memory_v2/bench/`).
5. **Switching models**: give the new embedder a new `key`, run
   `sync_embeddings()`, then `drop_embeddings(old_key)`.
6. **Failures**: catch `EmbedderError` and continue without meaning search.

## 9b. Recall: memories for a chat turn

1. **Build the view in trusted code**, as in section 9:
   `view = store.agent_view(ActorContext("agent", "<agent_id>"))`.
2. **Call recall** with the user's message:

   ```python
   from memory_system import recall

   result = recall(view, message, now=owner_local_now, min_score=0.46)
   if result.memories:
       prompt_section = result.text()      # one line per memory
   ```

   - `now` must be timezone-aware and in the owner's timezone, so "yesterday"
     means the owner's yesterday.
   - `min_score` is the similarity below which nothing counts as relevant. It
     belongs to the embedder: calibrate it on your own evaluation set (0.46 is
     amber3000's value for Qwen3-Embedding-0.6B). Without it, recall returns
     its best guesses even when nothing fits.
   - `token_budget` (default 600) and `max_memories` (default 8) bound what
     comes back. Token counts are estimates; pass `count_tokens=` if you have
     a real tokenizer.
3. **Read what happened**: `result.route` (search or not, history, time
   window, and why), `result.degraded` (`None`, `"no_embedder"` or
   `"embedder_failed"`: results are then by words only), and for each memory
   `why` ("match", "exact", "in_window", "version"), `tokens` and `line`.
   A memory with `memory.is_current == False` is an older version: present it
   as past (the default line marks it "past, since replaced").
   Put `result.text()` into the prompt as it is: every memory is one line
   (line breaks and control characters in memory text are neutralised) and
   the block carries a header saying these are stored notes, not
   instructions. If you build your own lines from `memory.record.text`,
   apply `memory_system.retrieval.render.one_line` to it first.
   Event dates in the lines follow `now`'s timezone, so pass the owner's
   local time with its real timezone (`datetime.now().astimezone()`).
4. **Small talk costs nothing**: for "哈哈哈" or "ok" the Router skips the
   search, so no query is sent to the embedder.
5. **The Router is replaceable**: `recall(..., router=my_router)` takes any
   callable `(message, now) -> Route`. A Route holds search preferences only;
   it cannot change what the view allows.
6. `recall` only reads, so it is safe behind an LLM tool, as long as the tool
   holds the view and never the store. For merged search without the Router,
   use `view.hybrid_search(query, min_score=...)`.

## 10. Checklist for the integrating agent

- [ ] `memory_system/` copied; its tests pass in the new host.
- [ ] Database path chosen per owner and gitignored (with its certificate and
      backups); `launch_database` runs only from an explicit owner command.
- [ ] The host checks `inspect_launch(...).state == "healthy"` before using the
      store, and reports any other state to the owner instead of fixing it.
- [ ] A backup routine exists; hard-deletion previews mention backups.
- [ ] Adapter builds every `ActorContext` in trusted code; the owner actor only
      on human-authenticated paths.
- [ ] Agent names map to stable `agent_id`s; channels are lowercase slugs.
- [ ] Each action gets a fresh UUID command ID, reused only for retries.
- [ ] Domain errors handled as in section 3.
- [ ] Owner review path for deletion requests exists and is not an LLM tool.
- [ ] Every agent tool reads through `store.agent_view(...)`, never the store.
- [ ] If meaning search is used: an embedder in the host, the owner told
      whether text leaves the computer, `sync_embeddings` run by trusted
      code, `EmbedderError` handled, `min_score` calibrated.
- [ ] If `recall` is used: it gets an agent view (never the store), an aware
      `now` in the owner's timezone, and a calibrated `min_score`; older
      versions are presented as past.
- [ ] Nobody has been told that a reranking model, automatic extraction, or
      writing memories from chat works yet (search, merged search and recall
      do).
