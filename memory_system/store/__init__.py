"""MemoryStore — the only normal application gateway to the memory database.

Deterministic Python, no LLM. Callers provide semantic inputs; the store
generates UUIDs, normalized hashes, system timestamps, row versions,
transaction IDs, and committed audit rows.

Guarantees enforced here (see docs/design/amber_memory_v2_schema.md):
- every mutation commits atomically with its append-only operations rows;
- every mutation of an existing memory requires expected_version;
- every mutation takes a caller command_id used as the idempotency key:
  actor authorization runs first; then the lookup runs inside
  BEGIN IMMEDIATE so two writers serialize. An identical authorized
  retry returns the committed receipt; conflicting reuse raises
  DuplicateCommandError;
- destructive operations require an explicit reason and (for hard deletion
  and privacy erasure) a preview plan that is recomputed before commit;
- audit snapshots never contain memory text, source content, or metadata
  payloads — only structural/status fields and irreversible hashes — so a
  later hard deletion never leaves private text behind in the ledger.

Package layout (one folder per area, one concern per file; MemoryStore
composes the mixins):

- base.py                      connection lifecycle, atomic audited mutations, row helpers
- common.py                    snapshot whitelists, transaction context, record builders
- guards.py                    permission model: actor groups and agent guards
- health.py                    deep read-only health check
- read/reads.py                structured reads (not semantic search)
- read/visibility.py           the SQL hiding rule shared by every read path
- read/filters.py              optional field and time filters, limit checks for reads
- read/versions.py             every visible version of a changed fact (supersedes chains)
- read/agent_view.py           privacy-filtered read views for one agent (what LLM tools hold)
- write/writes.py              sources, memories, evidence bridges
- write/links.py               typed links and supersession
- write/edits.py               corrections, metadata, expiration, approval, archive, soft delete
- delete/deletion_requests.py  agents request deletion; the owner decides
- delete/deletion.py           owner-only hard deletion and privacy-source erasure
- search/fulltext.py           bilingual full-text search over an in-memory derived index
- search/embeddings.py         derived vectors: sync with memory text, status, drop, purge
- search/vector.py             meaning search: filter to the reader's rows, then rank by cosine
- search/hybrid.py             merged search: both searches for one reader, fused, fail-soft
"""

from .read.agent_view import AgentReadView, AgentViewMixin
from .base import StoreBase
from .delete.deletion import DeletionMixin
from .delete.deletion_requests import DeletionRequestsMixin
from .write.edits import EditsMixin
from .search.embeddings import EmbeddingsMixin
from .health import HealthMixin
from .search.hybrid import HybridSearchMixin
from .write.links import LinksMixin
from .read.reads import ReadsMixin
from .search.fulltext import SearchMixin
from .search.vector import VectorSearchMixin
from .read.versions import VersionsMixin
from .read.visibility import VisibilityMixin
from .write.writes import WritesMixin


# Order matters: SearchMixin must come before StoreBase, because it extends
# StoreBase's close() and _flush_wal_after_erasure() (dropping the in-memory
# search indexes) through super(). The search privacy tests fail otherwise.
class MemoryStore(
    ReadsMixin,
    AgentViewMixin,
    SearchMixin,
    EmbeddingsMixin,
    VectorSearchMixin,
    HybridSearchMixin,
    VersionsMixin,
    VisibilityMixin,
    WritesMixin,
    LinksMixin,
    EditsMixin,
    DeletionRequestsMixin,
    DeletionMixin,
    HealthMixin,
    StoreBase,
):
    """Deterministic gateway to one Memory v2 SQLite database.

    The only normal application gateway to the tables. Each capability lives
    in its own mixin module (see the package docstring); this class only
    composes them, so the public API is unchanged.
    """


__all__ = ["AgentReadView", "MemoryStore"]
