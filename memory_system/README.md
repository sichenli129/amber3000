# memory_system — portable canonical memory subsystem

A self-contained, standard-library-only SQLite memory store for AI agents:
provenance, typed history links, owner-governed lifecycle, single- and
multi-agent scopes, an agent deletion-request inbox, and an append-only audit
ledger, plus bilingual (Chinese–English) full-text search, meaning (vector)
search with a host-supplied embedder, merged search, and `recall`: from a chat
message to the few memories worth putting in a prompt. Version `0.5.0` (schema
version 2). MIT licensed — see `LICENSE`.

**Wiring it into an agent host? Read `INTEGRATION.md`.**

Origin: built as Amber Memory v2 for amber3000. Design authority (in that
repository, not shipped with this folder):

- `docs/design/amber_memory_v2_design.md` — product behavior, privacy, roadmap
- `docs/design/amber_memory_v2_schema.md` — approved schema, API, migration,
  and test matrix (this package implements exactly that document)

## Portability contract

- **Standard library only**: `sqlite3`, `uuid`, `datetime`, `json`,
  `dataclasses`, `hashlib`, `unicodedata`, `os`, `re`, `array`, `math`, `sys`.
- **Never imports** Flask, shard/persona code, messaging adapters, LLM SDKs,
  or embedding providers. Meaning search uses an *embedder object the host
  passes in* (see `retrieval/vectors.py` for the four-member contract). Dependency direction is one-way: host adapter →
  `memory_system` → SQLite.
- To reuse in another agent system: copy this folder, run its tests, then
  write a thin adapter that (1) authenticates the real user and constructs
  `ActorContext`, (2) chooses the database path, (3) translates host concepts
  (identity, agent/scope, channel) into the generic store inputs.
  `INTEGRATION.md` is the step-by-step guide.

## Files (one folder per area, one concern per file)

| Folder / file | Concern |
|---|---|
| `__init__.py` | The public API: `from memory_system import ...` (stable across layout changes) |
| `models.py` | Immutable records, plans, receipts, `ActorContext` |
| `errors.py` | The ten public domain errors |
| **`schema/`** | **What the database looks like** |
| `schema/__init__.py` | Facade re-exporting every schema name (`from memory_system import schema`) |
| `schema/vocabulary.py` | Version, vocabularies, limits |
| `schema/validators.py` | Normalizers and validators |
| `schema/ddl.py` | Version 1 tables, indexes, connection settings |
| `schema/ddl_v2.py` | The version 2 vector table; structure check for any version |
| `schema/upgrade_steps.py` | The released upgrade steps (`1 → 2` adds `memory_embeddings`) |
| **`lifecycle/`** | **Creating, launching, backing up and upgrading a database file** |
| `lifecycle/launch.py` | Birth certificate, launch states, safe launch, start over |
| `lifecycle/migrations.py` | Creation (`0 → 1`, then every upgrade step) + the ordered upgrade runner |
| `lifecycle/backup.py` | Verified online backups, listing, pruning |
| **`retrieval/`** | **Pure functions from text to recalled memories** (no SQL of their own) |
| `retrieval/tokenizer.py` | Bilingual text analysis for full-text search |
| `retrieval/vectors.py` | The embedder contract, the stored vector format, cosine similarity |
| `retrieval/fusion.py` | The rule that merges full-text and meaning results |
| `retrieval/timephrases.py` | Time expressions in Chinese and English ("上周", "in 2025") as windows |
| `retrieval/router.py` | The rule Router: search or not, older versions, time window |
| `retrieval/budget.py` | Which found memories fit the prompt (margin, duplicates, count, tokens) |
| `retrieval/recall.py` | `recall(view, message)`: Router, then merged search, then selection |
| `retrieval/render.py` | How a recalled memory becomes one safe prompt line, dated in the owner's timezone |
| **`store/`** | **`MemoryStore`, the only normal gateway to the tables** |
| `store/base.py`, `common.py`, `guards.py`, `health.py` | Connection and atomic audited mutations; shared record builders; the permission model; the deep health check |
| `store/read/` | `reads` (structured reads), `visibility` (hiding and agent-scope rules), `filters` (field and time filters), `versions` (every visible version of a fact), `agent_view` (privacy-filtered reads for one agent) |
| `store/write/` | `writes` (sources, memories, evidence), `links` (typed links, supersession), `edits` (corrections, metadata, expiry, approval, archive, soft delete) |
| `store/delete/` | `deletion_requests` (agents ask, the owner decides), `deletion` (owner-only hard deletion and source erasure) |
| `store/search/` | `fulltext` (in-memory FTS5 index), `embeddings` (derived vectors), `vector` (meaning search), `hybrid` (merged search, fail-soft) |
| `tests/` | Self-contained synthetic tests in the same folders (`tests/schema/`, `tests/store/search/`, ...); helpers `testkit.py`, `fake_embedder.py` |
| `INTEGRATION.md` | Host wiring guide for AI coding agents (quickstart is tested) |
| `LICENSE` | MIT, Copyright (c) 2026 Sichen Li |

**Where to fix what.** What an agent may see: `store/read/visibility.py` (one rule
for every read and search). Ranking or merging: `retrieval/fusion.py`. Which
memories reach the prompt: `retrieval/budget.py`. Routing: `retrieval/router.py` and
`retrieval/timephrases.py`. A write or a deletion: the one file in `store/write/` or
`store/delete/` that owns that operation. `MemoryStore` is one class composed of
the store's mixins, and they share private helpers (`self._visibility_filter`,
`self._search`, ...): before changing such a helper's arguments, find every caller
with `grep -rn "_helper_name" memory_system/store memory_system/retrieval`.

## The eight tables (schema version 2)

```text
database_metadata  identifies the database copy and schema version
sources            original evidence (append-only)
memories           canonical atomic memory records
memory_sources     many-to-many evidence bridges (roles: primary/supporting/
                   contradicting/context)
memory_links       typed history links (supersedes/derived_from/supports/
                   contradicts; cycle-free where required)
operations         append-only audit ledger of every committed mutation
deletion_requests  agents' requests to delete a memory, awaiting the owner
memory_embeddings  derived vectors of memory text, one per (memory, embedder)
                   (schema version 2; rebuildable, never canonical)
```

## Usage

```python
from memory_system import ActorContext, MemoryStore, initialize_database

initialize_database("memory.sqlite3")          # migration 0 -> 1, atomic
owner = ActorContext(actor_type="owner", actor_id="owner")

with MemoryStore("memory.sqlite3") as store:
    r1 = store.create_source(
        owner, "cmd-0001",                     # command_id = idempotency key
        source_type="conversation", speaker_role="user",
        content="I am currently an NTU master's student.", channel="web",
    )
    source_id = r1.outcome_ids("source")[0]

    r2 = store.create_memory(
        owner, "cmd-0002",
        text="The owner is currently an NTU master's student.",
        memory_type="semantic", subject_type="user", subject_id="owner",
        attributed_to="user", scope_type="shared",
        content_mode="factual", epistemic_status="asserted",
        event_status="not_applicable",
        evidence=[(source_id, "primary")],
    )
```

## Rules the store enforces

- Every mutation commits atomically with its `operations` audit rows.
- Every canonical memory needs at least one `primary` source before commit;
  the final primary bridge can never be removed from a surviving memory.
- Mutations of existing memories require `expected_version`
  (optimistic concurrency → `StaleWriteError` on staleness).
- `command_id` is the idempotency key: an identical retry returns the
  committed receipt; conflicting reuse raises `DuplicateCommandError`.
  The actor gate runs before that lookup, so a known command_id is not an
  existence oracle. The lookup itself runs inside `BEGIN IMMEDIATE` so two
  writers with the same command_id serialize rather than both inserting.
- Meaningful changes use `supersede_memory` (new record + `supersedes` link);
  history is never rewritten. Typos use `correct_memory_text` (audited).
- Procedural memories start `pending`; only the owner approves/rejects.
- Actor `agent` (an LLM agent's write, authenticated by the host) may only add
  knowledge: create sources/memories, add evidence, create non-`supersedes`
  links, and `supersede_memory`, in `shared` scope or its own `agent_private`
  scope. A replacement must stay in the old memory's scope, so a private
  replacement can never hide a shared memory. It may not edit, hide, delete,
  or approve anything. The command
  fingerprint binds the actor, so one actor cannot replay another's command.
- An agent deletes nothing: `request_deletion` files a request and hides the
  memory from ordinary reads while pending. Only the owner approves
  (`approve_deletion_request`, which runs the deletion) or rejects; the
  requester may withdraw. Hard deletion removes every request row of the
  deleted memories, and the requester's free-text reason never enters the
  audit ledger.
- Reads for an LLM agent go through `store.agent_view(ActorContext("agent", id))`,
  never the store itself. The view shows `shared` memories plus the agent's own
  `agent_private` ones, and never a soft-deleted, archived, expired, unapproved,
  or pending-deletion memory; `include_history=True` adds superseded versions
  marked `is_current=False`. A hidden memory and an unknown id raise the same
  `NotFoundError`. The store's own reads stay owner/trusted-host reads.
- Full-text search (`store.search_memories(query)` for the owner,
  `view.search(query)` for an agent) works for Chinese, English, and mixed text:
  text is NFKC-normalized and case-folded; Chinese is indexed as single
  characters plus neighbor pairs, other words whole (4+ letters also match as
  prefixes). Mode `all` needs every word, `any` ranks by overlap. The index is
  derived data kept only in RAM (FTS5 tables in the connection's TEMP schema),
  built from the `memories` table alone, brought up to date on the first
  search after a change by comparing it with the rows its reader may see
  (rows whose text was erased or corrected make it rebuild), and dropped at
  once after a permanent deletion by this store. It never touches
  the database file, so the schema is unchanged. There is one index per reader
  (the owner, or one agent; with or without history) holding only what that
  reader may see, so hidden or other agents' private text never changes a
  result's score or order. Every result is also re-checked against the
  canonical visibility rules (and an agent's scope).
- A memory counts as superseded only while a newer version along its
  `supersedes` chain is live for the same reader (not deleted, archived,
  expired or unapproved, not retracted by its own author, and inside an
  agent's scope). A hidden replacement therefore never hides the fact it
  replaced: an unapproved replacement procedure takes effect only when
  approved, and soft-deleting a replacement makes the older version current
  again (restore reverses it). A pending deletion request brings the older
  version back only when the replacement's own author filed it; anyone else's
  request hides the replacement but keeps it in force, so an outdated fact is
  never shown as current while the owner decides. Hard deletion archives the
  older version only if it is not already current.
- Replacing a shared memory with a private one replaces it only for the agent
  that can see the private version; other agents still see the shared one. To
  retract shared information, archive or delete it.
- Time filters on listing, views, and search: `valid_at` (the fact held at that
  moment), `event_after` / `event_before`. Explicit `valid_from` / `valid_until`
  win; without them a replacement starts when it superseded, and a superseded
  version ends when a live newer version replaced it. With
  `include_history=True` they answer "what was true then".
- Soft deletion hides without cascading and is restorable. Hard deletion and
  privacy-source erasure are owner-only, preview-then-confirm
  (`inspect_hard_delete` / `inspect_source_erasure`), recomputed before
  commit (`ConflictError` if the dependency plan changed), and leave only
  non-sensitive tombstones in the audit ledger. Older versions that only
  the deleted memories superseded are archived in the same transaction
  (listed in the plan as `archived_older_ids`), so deleting a new fact never
  silently makes an old one current again.
- Identifier fields are short ids, not sentences: `subject_id` and
  `conversation_id` must match `[A-Za-z0-9_.-]` (alphanumeric first, at most
  64 characters); `source_reference` is at most 200 characters and never
  enters audit snapshots. Permanent deletion also removes `subject_id`,
  `conversation_id` and `source_reference` from earlier snapshots of the
  deleted records. `MemoryStore.find_identifier_rule_violations()` is a
  read-only check for databases written before these rules.
- Agents never write free-text reasons: `reason` is `None` or one of the
  fixed `schema.AGENT_REASON_CODES` for every agent-callable operation.
- The one deliberate exception to append-only: hard deletion and source
  erasure blank the `reason` of earlier operations about the deleted records
  (the tombstone keeps the owner's deletion reason and counts the blanked
  rows). The same deletion drops `content_hash` from earlier snapshots of
  the deleted records and replaces their transactions' fingerprints with
  `schema.REDACTED_FINGERPRINT`, so no guessable hash of deleted text
  survives; an identical retry of such a command is then rejected.
  `verify_invariants` reports any reason or hash that survives a deletion.
- Audit snapshots never contain memory text, source content, or metadata
  payloads — only structural/status fields and irreversible hashes.
- Foreign keys are enforced (`RESTRICT`); WAL + bounded busy timeout;
  `secure_delete` plus a WAL truncation after hard deletion, so erased text
  does not linger in the database files.
- Only `launch_database` creates a database; `inspect_launch` reports its
  state and never repairs. `verify_invariants` is the deep check-up.

## Meaning (vector) search

- The host gives the store an embedder: `MemoryStore(path, embedder=e)`, where
  `e` has `key`, `dimensions`, `embed_documents(texts)` and `embed_query(text)`
  (`retrieval/vectors.py`). The package itself never loads a model or calls a network.
- `store.sync_embeddings()` embeds memories that have no vector for their
  current text. Only memories that are not deleted, archived, expired,
  rejected, or awaiting a deletion decision are ever sent to the embedder
  (which may be a remote API). Network calls run outside transactions; a
  memory corrected or deleted during the call is skipped, never stored stale.
  `embedding_status()` reports coverage; `drop_embeddings(key)` removes one
  model's vectors. These are owner / trusted-host methods, never LLM tools.
- `store.vector_search_memories(query, ...)` (owner) and
  `view.vector_search(query, ...)` (agent) return `SearchHit`s whose score is
  the cosine similarity (-1..1), best first. They take the same filters as
  full-text search plus `min_score`. **Filter first, rank second:** only rows
  the reader may see (same hiding, current and scope rules) are scored, so a
  hidden memory never takes a top-k place, never changes how many results
  come back, and never changes a visible score.
- Vectors are derived data in `memory_embeddings`, stored as unit float32.
  A text correction deletes the memory's vectors in the same transaction;
  hard deletion, an approved hard-delete request and source erasure delete
  them in the deletion transaction (the RESTRICT foreign key makes a
  forgotten path fail), followed by the WAL truncation. No vector is cached
  between searches, so a deletion by any instance is effective at once.
  Soft deletion keeps the vector (restoring needs no re-embedding).
- A memory without a fresh vector for the store's embedder is simply not
  found by meaning search (a miss, never a wrong result). Vectors of another
  embedder key are ignored.
- An embedder failure raises `EmbedderError`; nothing is written. A host
  should fail soft (answer without meaning search), never widen access.

## Merged search and recall

- `store.hybrid_search_memories(query, ...)` (owner) and
  `view.hybrid_search(query, ...)` (agent) run full-text and meaning search
  for the same reader and merge them into one list (`MergedSearch.hits`,
  best first). Meaning leads: a result's base score is its cosine similarity;
  a full-text match adds a small bonus; a memory containing *every* word of
  the query is kept even when its similarity is low or it has no vector yet
  (`MergedHit.exact`). With `min_score` (calibrate it per embedder), nothing
  is returned when nothing is close.
- **Fail soft, never wide.** Without an embedder, or when it fails, the
  result is full-text only and says so (`MergedSearch.degraded`). Merging
  only reorders and drops what the two searches returned for that reader.
- `recall(view, message, now=..., min_score=...)` is the whole read path for
  one chat message. It accepts only an agent view. The Router (`retrieval/router.py`,
  rules, no model) decides whether to search at all (small talk does not),
  whether older versions are wanted ("以前", "used to", a named past month),
  and which time window the message is about ("上周", "in 2025"). Then merged
  search runs; dated events inside the window get a bonus (or are simply
  listed, when nothing but the time is asked); for questions about the past,
  the other versions of the best matches are added, the older ones marked
  "past, since replaced". `retrieval/budget.py` keeps what is close to the best match
  and fits `token_budget` / `max_memories`. `result.text()` gives the
  prompt section; `result.route`, `result.degraded` and each memory's `why`
  say how it was produced.
- **Safe prompt lines** (`retrieval/render.py`): each memory is exactly one
  line, whatever its text contains. Line breaks inside a memory become
  " ｜ ", control characters and text-direction tricks are dropped (emoji
  joiners stay), and `result.text()` wraps the lines in a header and footer
  that mark them as stored notes, not instructions. Stored text is never
  changed. This stops a memory from starting a fake "SYSTEM:" line; it
  cannot stop a model from being persuaded by what a memory says.
- **Dates in the owner's timezone:** an event stored to the minute or second
  is shown on the date of `now`'s timezone (07:00 in Singapore is not "the
  day before"); an event stored to the day, month or year is a calendar date
  and is shown as stored. Time windows ("today", "上周") already use `now`'s
  timezone.
- The Router and the budget choose among memories the view already allows,
  so a wrong decision can only miss a memory. `recall` never writes.
- A host may pass its own `router` (any callable `(message, now) -> Route`)
  and its own `count_tokens`.
- `view.versions(memory_ids, valid_at=None)` returns every version of those
  facts the agent may see, newest first; a version hidden from the agent is
  never returned and never used to reach others.

## Known limits (documented, accepted for personal scale)

- Permanent deletion blanks earlier audit reasons with one `LIKE '%id%'`
  scan of `operations` per deleted memory, inside the write lock. Fine for a
  personal database; very large erasures would be slow.
- The first search by a reader builds its in-memory index (about 0.2 s for
  5,000 short memories on the development PC). After a change, the next search
  patches the index instead (about 30 ms at 5,000, of which a scan of the
  reader's visible ids is the part that grows with the database); a warm
  search takes 10–15 ms. A text correction or a permanent deletion makes the
  indexes rebuild. Each reader (owner, each agent, with or without history)
  has its own index, so memory use grows with the number of readers.
- A row patched out of an index (soft-deleted, superseded, expired) leaves
  its tokens in that index's RAM pages until the index is rebuilt; the text
  still exists in the database, and the index is rebuilt as soon as that text
  is erased or corrected, or when removed rows outnumber live ones.
- Merged search and recall have no reranking model, and the token counts are
  estimates. With full-text only (no embedder), recall cannot tell "nothing
  relevant" from a weak match and returns more, less relevant memories.
- The rule Router knows common time expressions and past-tense cues in
  Chinese and English only; what it does not recognize is searched without a
  time preference (holiday names and weekdays such as "上周三" are not
  recognized).
- Search needs an SQLite build with FTS5 (standard in CPython's builds) that
  can keep temporary tables in RAM (not compiled with `TEMP_STORE=0`);
  otherwise search raises `StorageError` and everything else still works.
- A permanent deletion drops the search indexes of the store instance that ran
  it at once. Another open instance (another process) drops its indexes on its
  own next search, and until then holds the erased text's tokens in RAM.
- Meaning search scores every visible vector in Python (no approximate
  index): about 150 ms for 5,000 memories × 1024 dimensions on the
  development PC, growing linearly. Fine at personal scale; an index can come
  later without changing the API.
- Vectors are also in backups (they are derived from text the backups
  already hold).
- When another actor already has a pending deletion request on a memory,
  `request_deletion` raises `ConflictError`: that reveals that *a* request
  exists, but never who filed it or why.

## What this version deliberately does NOT include

No built-in embedding model (the host supplies one),
no approximate-nearest-neighbour index, no LLM extraction, no reranking model
or graph RAG, no `remember` (write) facade, no LLM tool definitions, no MCP
server, no UI, and no import of existing memories. Those are later roadmap stages built on
top of this store.

## Code structure rule (for anyone extending this package)

- **One file = one concern.** If a file can't be described in one short sentence,
  split it.
- **Soft limit ~400 lines per file.** Above that, split before adding more code.
- **Split by responsibility**, never into grab-bag `utils` files. Keep the public
  entry points (`MemoryStore`, the names in `__init__.py`) stable.
- **Tests mirror the structure:** one test file per concern.
- **A structural split is its own change** with zero behavior change, proven by
  the unchanged test suite.

## Tests

Synthetic tests travel with the package in `memory_system/tests/` (stdlib
`unittest`, temporary databases only, fictional data, fixed clocks,
deterministic UUIDs; no network, no LLM, and never a host's real database).
From the folder that contains `memory_system/`:

```text
python -m unittest discover -s memory_system/tests -t . -v
```

A host may also pull them into its own suite (amber3000 does this in
`tests/test_memory_v2_amber.py` via `load_tests`).
