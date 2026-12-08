"""The chat recall log: what recall did on each chat turn (Stage 6).

One JSON line per turn in ``memory_v2_recall_log.jsonl`` next to the database
(gitignored with the other Memory v2 runtime files). It is how the owner
checks shadow mode: `python -m core.memory_v2 recall-log`.

The log holds NO chat text and NO memory text: only the time, shard, channel,
mode, outcome, the Router's reason, and the chosen memories' ids, reasons,
scores and token counts. Text is looked up from the database when the log is
shown, so a memory deleted later leaves nothing readable behind here.

Only the newest KEEP_LINES entries are kept.
"""

import json
import os
import threading

from .paths import MemoryV2Paths

LOG_FILE = "memory_v2_recall_log.jsonl"
KEEP_LINES = 500
_lock = threading.Lock()


def log_path(paths: MemoryV2Paths) -> str:
    return os.path.join(paths.home, LOG_FILE)


def append(paths: MemoryV2Paths, entry: dict) -> None:
    """Add one entry; trim the file once it holds twice KEEP_LINES."""
    line = json.dumps(entry, ensure_ascii=False, separators=(",", ":"))
    path = log_path(paths)
    with _lock:
        os.makedirs(paths.home, exist_ok=True)
        with open(path, "a", encoding="utf-8", newline="\n") as fh:
            fh.write(line + "\n")
        with open(path, encoding="utf-8") as fh:
            lines = fh.readlines()
        if len(lines) > 2 * KEEP_LINES:
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
                fh.writelines(lines[-KEEP_LINES:])
            os.replace(tmp, path)


def read_last(paths: MemoryV2Paths, limit: int = 20) -> list:
    """The newest ``limit`` entries, oldest first. Unreadable lines are skipped."""
    try:
        with open(log_path(paths), encoding="utf-8") as fh:
            lines = fh.readlines()
    except OSError:
        return []
    entries = []
    for line in lines[-max(0, limit):] if limit else []:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict):
            entries.append(entry)
    return entries
