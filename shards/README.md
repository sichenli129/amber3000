# shards/

One folder per AI persona ("shard"). Each shard has its own personality files,
isolated memory, diary and UI theme.

- `Ivy/`: the original shard, on a fully custom Python stack (`ivy_core.py`,
  `speaker.py`, `utils.py`).
- `Nomi/`: a data-only shard that runs on the generic engine in `core/shard_session.py`.

**The persona texts are intentionally blank in this public repo** (`persona.txt`,
`core_rules.txt`, `relationships.txt`, `diary_prompt.txt`, the QQ persona files),
and the emotion portraits, voice samples and memories are not included. Write your
own to create a shard. `readme_for_ai.txt` describes every file in detail.
