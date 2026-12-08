# QQ Privacy Boundary

Status: implemented for the current Amber text-memory system; live multi-account
verification is pending. Future RAG integration is specified here but not built.

## Purpose

Ivy's normal `prepare_turn()` contains private Amber memory, recent owner chat
history, dynamic relationship state, and internal behavior rules. It must never be
used for an ordinary external QQ contact. The QQ bridge therefore selects an access
profile from trusted OneBot identifiers before it constructs any LLM prompt.

The primary confidentiality guarantee is data isolation, not a request that the LLM
"please keep a secret": a public-profile model call cannot disclose private context
that was never placed in its context window.

## Non-negotiable invariants

1. Only an owner **private** message uses Ivy's normal full prompt.
2. Every non-owner/private-group turn goes through
   `core/im/qq_external_prompt.py`; it never calls `session.prepare_turn()`.
3. Public turns never read Amber, owner chat history, schedules, secrets, account
   identifiers, private configuration, resin, or IvyBrain state.
4. QQ user/group identifiers are server-side routing keys only and never label an
   LLM prompt.
5. A privileged group requires both an authorized sender and an authorized group.
   Missing either side falls closed to the public profile.
6. The owner identity comes only from `secrets.json`, is implicitly trusted, is
   never returned by `/api/qq/access`, and cannot be added to editable user lists.
7. Legacy pre-boundary QQ histories are preserved but never loaded.

## Authorization matrix

| Channel | Identity | Prompt profile | Conversation write |
|---|---|---|---|
| Private | owner | Normal full Ivy | Ivy `memory_logs.json` |
| Private | `super_users` | Privileged external | That contact's isolated history |
| Private | friend or `whitelist` | Public external | That contact's isolated history |
| Private | all others | No reply | None |
| Group | trusted sender + `super_groups` | Privileged external | That group's isolated history |
| Group | otherwise allowed sender | Public external | That group's isolated history |
| Group | blocked sender or no mention/name trigger | No reply | None |

For group privilege, a trusted sender means the immutable owner or a member of
`super_users`. The owner in an ordinary, non-super group still receives the public
profile because other group members can read the response.

Access admission order is owner → blacklist → super user → whitelist → QQ friend →
deny. The UI rejects overlaps between super users and normal white/black lists.

## Prompt profiles

### Owner private

Full private path, with delivery-aware finalization:

```text
OneBot owner private event
  → Ivy Session.prepare_turn(source="qq")
  → full Ivy persona/core/resin/Amber/recent owner history/private state
  → QQ delivery
  → Ivy Session.finish_turn(...)
  → memory_logs write + normal crystallization
```

Only the owner-private route may call this full Ivy prompt path. Delaying
`finish_turn` until delivery lets sticker-only replies record the actual sticker action
or the text fallback without changing the privacy boundary.

Owner-private poke micro-interactions are a narrower exception, not a new external
retrieval path. Incoming and post-idle poke/sticker selection receives only Ivy's
public QQ persona, the approved sticker intent names, and a fixed event description;
it does not receive Amber, owner chat history, identifiers, or private configuration,
and it writes no permanent conversation round. Python verifies owner and bot ids
before this prompt and supplies the immutable action target server-side. Non-owner
and group poke notices are ignored.

### Public external

Contains only:

- `shards/Ivy/qq_public_persona.txt`
- `shards/Ivy/qq_public_facts.txt` (comments and blank lines ignored)
- that contact or group's `conversation_public_v1.json` history
- current nickname/display name, never the QQ identifier
- current message
- privacy-refusal and `[EMOTION]`/`[QQ_VOICE]`/QQ sticker output instructions

It does not read Ivy's private `persona.txt`, `core_rules.txt`, `memory_logs.json`,
Amber files, resin, schedules, secrets, other contacts, or private configuration.
The refusal rules are defense in depth: even if a jailbreak changes Ivy's behavior,
the private sources are absent.

### Privileged external

Uses the public persona and that contact/group's isolated history, plus the currently
authorized memory source:

- full `memories/amber.txt`
- last five non-empty lines of `memories/amber_memory.txt`

It still does not receive raw owner `chat_history`, `memory_logs.json`, secrets,
account identifiers, or private configuration. This loader is the temporary seam
that a future authorization-filtered RAG retriever will replace.

## Storage and migration

`shared_state/qq_access.json`:

```json
{
  "whitelist": [],
  "blacklist": [],
  "super_users": [],
  "super_groups": []
}
```

Writes are atomic. Missing super-list keys load as empty for backward compatibility.

New external history uses:

```text
shards/Ivy/contacts/qq_<server-side-id>/conversation_public_v1.json
shards/Ivy/contacts/qq_group_<server-side-id>/conversation_public_v1.json
```

The identifiers appear in local directory names for stable routing but never enter
the prompt. Old `conversation.json` files remain untouched and are deliberately
ignored because a reply generated before this boundary may already contain leaked
private context.

## Authenticated web control

`GET /api/qq/access` and `POST /api/qq/access` require the existing authenticated
Flask session. GET returns only:

```text
enabled, whitelist, blacklist, super_users, super_groups
```

It never returns owner or bot identifiers. POST rejects the owner in all editable
user lists at both the route and storage layers.

## Future RAG contract

RAG retrieval and memory ingestion are separate authorities:

```text
OneBot event
  → immutable server-side identity classification
  → access profile
  → query only authorized memory namespaces
  → place returned snippets in the prompt
```

Required behavior:

- normal contacts/groups do not call the private retriever at all;
- owner private may retrieve and ingest owner-private memories;
- super users and qualifying super groups may read the authorized owner-memory
  namespace, but their conversations do not write into it;
- ordinary and privileged external turns retain only their isolated short history;
- secrets, account identifiers, system configuration, and raw prompts are never
  indexed;
- database metadata filters apply before vector search results are returned;
- missing identity, retrieval errors, or missing policy fail closed;
- retrieval caches are keyed by access profile and principal and never cross tiers.

Canary RAG tests must place unique secrets in forbidden namespaces and prove both
that the retriever did not return them and that the final LLM messages omit them.

## Verification

Automated:

- `tests/test_qq_policy.py` — admission and two-key super-group policy
- `tests/test_qq_access_routes.py` — authentication, metadata hiding, immutable owner
- `tests/test_qq_privacy.py` — private/group canaries, no `prepare_turn()`, legacy
  history quarantine, explicit privileged-memory loading
- complete suite: `python -m unittest discover -s tests -t . -v`

Live verification remains necessary for real NapCat identities, friend status, group
membership, and end-to-end responses. See `docs/testing/tier4_manual_test_plan.md`.
