# Design note — hashes that outlive deletion (review finding M3)

Status: **Option B approved by the owner and implemented (2026-10-19).** Option A
remains the documented path if the database is ever shared, synced, or copied off
this PC.
Date: 2026-10-19. Source: `docs/memory_v2/DoubleCheck/Stage2/stage2_review_findings.md` (M3).

## The problem in one paragraph

`content_hash` (plain SHA-256 of the normalized text) is copied into `create`
audit snapshots, and `command_fingerprint` is the SHA-256 of a payload that
contains the full text. Both survive hard deletion. For short, guessable
memories ("The owner is HIV positive"), anyone holding the file can hash
candidate sentences and confirm which one was deleted. So these are not truly
"irreversible" for private, low-entropy text.

## What the hashes are used for

- `content_hash` on live rows: duplicate-ingestion detection (indexed).
- `content_hash` in `create` snapshots: audit evidence of what was created.
- `command_fingerprint`: idempotency — an identical retry returns the committed
  receipt; a different command with the same ID is rejected.

## Option A — keyed hashes (HMAC) with a per-database secret

- Replace `SHA-256(text)` with `HMAC-SHA-256(key, text)` for `content_hash` and the
  fingerprint. The key is random per database and stored **outside the readable
  tables** (e.g. a key file next to the database, gitignored, or OS keyring via the
  host).
- Effect: a copied database without the key reveals nothing guessable.
- Costs:
  - The key becomes critical state: losing it breaks duplicate detection and
    retry recognition (not the data itself). Backups must include it or be
    documented as "data-only".
  - **Schema/migration impact:** values change meaning, so existing rows need
    re-hashing in a reviewed `1 → 2` upgrade step (no column changes; data rewrite
    of `memories.content_hash`, `sources.content_hash`, and audit snapshots). The
    runtime database is currently empty, so the rewrite is trivial now and grows
    with data.
  - Portability: hosts must manage one more secret (documented in INTEGRATION.md).

## Option B — drop hashes from surviving audit rows on deletion

- Keep plain SHA-256, but when a memory group is hard-deleted or a source erased,
  blank `content_hash` inside earlier snapshots that reference them and replace
  their `command_fingerprint` with a constant tombstone marker (the same deliberate
  exception to append-only already approved for `reason`, H2).
- Effect: nothing guessable survives deletion; live rows keep plain hashes.
- Costs:
  - Idempotent replay of an already-deleted command can no longer be recognized
    (a retry after deletion would be treated as a conflicting reuse). Acceptable:
    retries happen seconds later, deletion much later.
  - Live (not deleted) rows remain guessable to someone holding the file. The
    database file is already the owner's private data, so this mainly matters for
    copies and backups.
  - **Schema/migration impact:** none (no DDL, no data rewrite); code only, plus a
    `verify_invariants` rule.

## Recommendation

**Option B now** (code-only, no migration, matches the H2 mechanism), and
**revisit Option A** if the database is ever shared, synced to the cloud, or copied
off this PC. Decide before real private data accumulates.

## Owner decision needed

1. Approve Option B now? (Y/N)
2. Should backups be counted as "copies" that justify Option A later? (Y/N)
