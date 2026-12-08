"""agent_eval — headless, scored, repeatable evaluation for the agent loop.

This package is the "dashboard": it measures how reliably a shard completes
real multi-step tasks, so that hardening work (and weaker-tool tuning later)
can be judged by a number instead of a vibe.

  harness.py  — the runner (python -m agent_eval.harness)
  tasks.py    — the task set (deterministic, objectively-checkable)
  results/    — timestamped JSON score files (gitignored runtime data)

Nothing here touches shard memory: run_task uses prepare_turn only, which is
side-effect-free. Nothing here lowers a tool's risk: tasks use only the SAFE
jailed file tools, and the confirm gate auto-denies everything else.
"""
