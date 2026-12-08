"""Bilingual full-text search over memory text (Stage 3; incremental since Stage 5).

The index is derived data that lives only in RAM: FTS5 tables in this
connection's TEMP schema (temp_store = MEMORY), built only from the
canonical memories table with the bilingual tokenizer. They are never
written to the database file, its WAL, or backups, and the schema is
unchanged.

One index per read scope (the owner, or one agent; with or without
history), holding only the memories that scope may read. Ranking (BM25)
uses statistics of the whole index it runs on, so a shared index would let
hidden or other agents' private text change a visible result's score and
order. A scoped index keeps the scores built from visible rows alone.

Freshness (Stage 5): each index remembers a stamp (PRAGMA data_version,
which changes when another connection commits, plus this connection's
total_changes). A search whose index has an older stamp, or whose next
expiry has passed, brings that index up to date by comparing instead of
rebuilding: it asks the database which memories this reader may see now
(the same visibility filter every read uses), removes the indexed rows that
are no longer on that list and adds the missing ones. Membership is decided
by that one filter alone, so every way a memory can enter or leave a
reader's sight (new versions, soft deletion, expiry, deletion requests,
another process) is covered without a special case, and the results are the
same as a fresh build's (tests/store/search/test_search_incremental.py).

Erased text is the exception. FTS5 keeps a removed row's tokens in its
pages, so removing a row is only acceptable while its text still exists in
the database. Each index therefore remembers the content hash of every
memory it has held since it was built; when one of them is gone from the
memories table or has another hash (hard deletion, source erasure, or a
text correction, by any connection), every index of this store is dropped
and the searched one is built again from nothing.

A permanent deletion drops every index of the store instance that ran it at
once. Another open instance (another process, or a second store object)
drops its indexes on its own next search and until then keeps the erased
text's tokens in its RAM (review M2). Dropped pages are zeroed
(temp.secure_delete).

Privacy: the index only proposes candidates. Every search still joins them
back to the canonical memories table and applies the same visibility rules
as ordinary reads (and, for an agent view, the agent's scope), so a stale
or wrong index can only miss a memory, never show a hidden one.
"""

from __future__ import annotations

import sqlite3
from typing import Tuple

from ...errors import StorageError
from ...models import SearchHit
from ...retrieval.tokenizer import index_tokens, match_expression
from ..common import _visible_memory
from ..read.filters import (OWNER_FILTERS, _check_filter_names, _check_limit,
                            _memory_field_filters)

_INDEX_PREFIX = "memory_search_"
_TOKENS_FUNCTION = "memory_search_tokens"
# An index is built again once it has held this many more memories than
# twice its live rows (removed rows' tokens stay in its pages until then).
_GHOST_ALLOWANCE = 256


class _ScopeIndex:
    """One reader's index: its table and what it holds."""

    __slots__ = ("table", "stamp", "horizon", "rows", "known", "next_rowid")

    def __init__(self, table: str) -> None:
        self.table = table
        self.stamp = None       # database state this index was last matched to
        self.horizon = None     # the next expiry of any memory, or None
        self.rows = {}          # memory id -> its row in the table
        self.known = {}         # every id held since the build -> content hash
        self.next_rowid = 1


class SearchMixin:
    """In-memory full-text indexes (one per read scope) and the shared search query."""

    _search_stamp = None      # stamp of the index the last search used
    _search_prepared = False
    _search_indexes = None    # scope key -> _ScopeIndex
    _search_tables_made = 0

    def search_memories(
        self,
        query: str,
        *,
        mode: str = "all",
        include_history: bool = False,
        limit: int = 20,
        **filters,
    ) -> Tuple[SearchHit, ...]:
        """Owner / trusted-host search across every scope, best match first.

        Hides what ordinary reads hide; include_history adds superseded
        versions (is_current=False). ``filters`` are the list_memories field
        and time filters. Never give this method to an LLM tool; agents
        search through ``agent_view(...).search``.
        """
        _check_filter_names(filters, OWNER_FILTERS)
        hidden, params = self._visibility_filter(include_superseded=include_history)
        return self._search(query, mode=mode, scope=("owner", include_history),
                            reader=None, hidden=hidden, hidden_params=params,
                            filters=filters, limit=limit)

    def _search(self, query, *, mode, scope, reader, hidden, hidden_params, filters,
                limit):
        """``scope`` keys the reader's index; ``reader`` is the agent id (None
        for the owner); ``hidden`` is that reader's visibility filter. The
        index holds exactly those rows."""
        expression = match_expression(query, mode)
        _check_limit(limit)
        clauses, params = _memory_field_filters(
            **filters, live_chain=lambda seed: self._live_chain_sql(seed, reader))
        table = self._ensure_search_index(scope, hidden, hidden_params)
        current, current_params = self._current_sql(reader)
        where = " AND ".join([f"{table} MATCH ?", *hidden, *clauses])
        rows = self._require_open().execute(
            f"SELECT memories.*, {current} AS is_current, "
            f"bm25({table}) AS search_rank "
            f"FROM temp.{table} JOIN memories ON memories.id = {table}.memory_id "
            f"WHERE {where} "
            "ORDER BY search_rank, memories.created_at DESC, memories.id LIMIT ?",
            (*current_params, expression, *hidden_params, *params, limit),
        ).fetchall()
        return tuple(_hit(row) for row in rows)

    def _ensure_search_index(self, scope, hidden, hidden_params) -> str:
        """The name of an up-to-date index for ``scope``: reused when nothing
        changed, otherwise patched (or built) to hold the reader's rows."""
        conn = self._require_open()
        if self._search_indexes is None:
            self._search_indexes = {}
        index = self._search_indexes.get(scope)
        # Read before the snapshot below (review M1): a commit by another
        # connection while this runs then leaves the stamp behind, so the
        # next search compares again instead of trusting an index without it.
        before = _stamp(conn)
        if (index is not None and index.stamp == before
                and (index.horizon is None or self._now() < index.horizon)):
            self._search_stamp = index.stamp
            return index.table
        try:
            self._prepare_search(conn)
            conn.execute("BEGIN")
            try:
                index = self._refresh_index(conn, scope, " AND ".join(hidden),
                                            hidden_params)
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise
        except sqlite3.Error as exc:
            self._forget_search_index()
            raise StorageError(f"could not build the search index: {exc}") from exc
        except BaseException:
            self._forget_search_index()   # never keep a half-patched index
            raise
        # This refresh wrote to TEMP tables only, which moved total_changes.
        # The indexes that matched the database before it still match it.
        after = (before[0], conn.total_changes)
        for other in self._search_indexes.values():
            if other.stamp == before:
                other.stamp = after
        index.stamp = self._search_stamp = after
        return index.table

    def _prepare_search(self, conn) -> None:
        if self._search_prepared:
            return
        if not _temp_tables_can_live_in_ram(conn):
            raise StorageError(
                "this SQLite build keeps temporary tables in files "
                "(TEMP_STORE=0); search is disabled so memory text never "
                "reaches a temp file")
        # Must precede the first TEMP table: keeps the index in RAM, and
        # zeroes the pages of dropped indexes (review M2).
        conn.execute("PRAGMA temp_store = MEMORY")
        conn.execute("PRAGMA temp.secure_delete = ON")
        conn.create_function(_TOKENS_FUNCTION, 1, index_tokens, deterministic=True)
        self._search_prepared = True

    def _refresh_index(self, conn, scope, visible_sql, visible_params) -> _ScopeIndex:
        """Inside one read snapshot: make ``scope``'s index hold exactly the
        rows its reader may see."""
        canonical = {row[0]: row[1] for row in conn.execute(
            "SELECT id, content_hash FROM memories")}
        if any(canonical.get(memory_id) != content_hash
               for held in self._search_indexes.values()
               for memory_id, content_hash in held.known.items()):
            # Some indexed text no longer exists: no index may keep its tokens.
            self._forget_search_index()
        index = self._search_indexes.get(scope)
        visible = None
        if index is not None:
            visible = {row[0] for row in conn.execute(
                f"SELECT id FROM memories WHERE {visible_sql}", visible_params)}
            if len(index.known) > 2 * len(visible) + _GHOST_ALLOWANCE:
                # Mostly removed rows by now: start clean instead of patching.
                conn.execute(f"DROP TABLE IF EXISTS temp.{index.table}")
                index = None
        if index is None:
            index = self._build_index(conn, visible_sql, visible_params, canonical)
            self._search_indexes[scope] = index
        else:
            self._patch_index(conn, index, visible, canonical)
        # The next expiry of any memory: past it, compare again. An expiring
        # row leaves the index, and an expiring replacement brings the older
        # version back (review H2), so every row counts.
        index.horizon = conn.execute(
            "SELECT min(expires_at) FROM memories WHERE expires_at > ?",
            (self._now(),)).fetchone()[0]
        return index

    def _build_index(self, conn, visible_sql, visible_params, canonical) -> _ScopeIndex:
        # Table names come from a counter, never from an agent id.
        index = _ScopeIndex(f"{_INDEX_PREFIX}{self._search_tables_made}")
        self._search_tables_made += 1
        conn.execute(f"DROP TABLE IF EXISTS temp.{index.table}")
        conn.execute(
            f"CREATE VIRTUAL TABLE temp.{index.table} USING "
            "fts5(memory_id UNINDEXED, tokens, tokenize = 'unicode61')")
        conn.execute(
            f"INSERT INTO temp.{index.table} (memory_id, tokens) "
            f"SELECT id, {_TOKENS_FUNCTION}(text) FROM memories WHERE {visible_sql}",
            visible_params)
        for rowid, memory_id in conn.execute(
                f"SELECT rowid, memory_id FROM temp.{index.table}").fetchall():
            index.rows[memory_id] = rowid
            index.known[memory_id] = canonical[memory_id]
            index.next_rowid = max(index.next_rowid, rowid + 1)
        return index

    def _patch_index(self, conn, index, visible, canonical) -> None:
        """Remove the rows the reader no longer sees; add the ones it now does."""
        gone = [memory_id for memory_id in index.rows if memory_id not in visible]
        conn.executemany(f"DELETE FROM temp.{index.table} WHERE rowid = ?",
                         [(index.rows.pop(memory_id),) for memory_id in gone])
        added = []
        for memory_id in sorted(visible - index.rows.keys()):
            added.append((index.next_rowid, memory_id))
            index.rows[memory_id] = index.next_rowid
            index.known[memory_id] = canonical[memory_id]
            index.next_rowid += 1
        conn.executemany(
            f"INSERT INTO temp.{index.table} (rowid, memory_id, tokens) "
            f"SELECT ?, id, {_TOKENS_FUNCTION}(text) FROM memories WHERE id = ?", added)

    def _forget_search_index(self) -> None:
        """Drop every in-memory index (each is built again on its next search)."""
        self._search_stamp = None
        self._search_indexes = {}
        if self._conn is not None and self._search_prepared:
            try:
                # Found by name, so a table this object lost track of goes too.
                tables = [row[0] for row in self._conn.execute(
                    "SELECT name FROM sqlite_temp_master WHERE type = 'table' "
                    "AND sql LIKE 'CREATE VIRTUAL TABLE%'")]
                for table in tables:
                    if table.startswith(_INDEX_PREFIX):
                        self._conn.execute(f"DROP TABLE IF EXISTS temp.{table}")
            except sqlite3.Error:
                pass

    def _flush_wal_after_erasure(self) -> None:
        # A permanent deletion also drops the indexes at once, so the erased
        # text's tokens do not wait in memory for the next search.
        self._forget_search_index()
        super()._flush_wal_after_erasure()

    def close(self) -> None:
        self._search_stamp = None
        self._search_prepared = False
        self._search_indexes = None
        self._search_tables_made = 0
        super().close()


def _temp_tables_can_live_in_ram(conn) -> bool:
    """False on SQLite builds compiled with TEMP_STORE=0, which ignore
    PRAGMA temp_store = MEMORY and always use temp files (review L2)."""
    options = {row[0] for row in conn.execute("PRAGMA compile_options")}
    return "TEMP_STORE=0" not in options


def _stamp(conn) -> Tuple[int, int]:
    return conn.execute("PRAGMA data_version").fetchone()[0], conn.total_changes


def _hit(row) -> SearchHit:
    return SearchHit(memory=_visible_memory(row, extra=("search_rank",)),
                     score=-float(row["search_rank"]))
