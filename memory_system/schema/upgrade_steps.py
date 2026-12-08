"""Released schema upgrade steps (immutable once released).

``UPGRADE_STEPS[n]`` upgrades schema version n to n + 1. A step receives a
connection inside an exclusive transaction and changes structure only; the
runner in ``migrations.py`` records the new version and the audit row, and
verifies the result before it commits.

Released:
- 1 -> 2 (Stage 4): add ``memory_embeddings``, the derived vector table, and
  its index. Adds a table only; no existing row or column changes, so the
  step cannot lose or alter canonical data.
"""

from __future__ import annotations

import sqlite3
from typing import Callable, Dict

from .ddl_v2 import CREATE_INDEX_STATEMENTS_V2_ADDED, CREATE_TABLE_STATEMENTS_V2_ADDED


def _upgrade_1_to_2(conn: sqlite3.Connection) -> None:
    for statement in CREATE_TABLE_STATEMENTS_V2_ADDED.values():
        conn.execute(statement)
    for statement in CREATE_INDEX_STATEMENTS_V2_ADDED.values():
        conn.execute(statement)


UPGRADE_STEPS: Dict[int, Callable[[sqlite3.Connection], None]] = {
    1: _upgrade_1_to_2,
}
