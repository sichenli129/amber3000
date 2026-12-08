"""The embedding models amber3000 knows how to use (Stage 4).

One preset = one model with fixed settings. Its ``key`` is what the store
records next to every vector, so changing a preset's model, dimensions or
query instruction must change its key (vectors of different keys never mix).

Access notes (owner travels between Singapore and mainland China; a VPN is
acceptable, data must stay stored on this PC — only text is sent to an API):
- local presets run on this PC: no network after the one-time download
  (from ModelScope, which works in mainland China), no text leaves the PC;
- DashScope (Alibaba Model Studio): an international key works only with the
  international (Singapore) endpoint, a mainland key only with the mainland
  endpoint; both are reachable from mainland China;
- SiliconFlow: reachable from mainland China (.cn) and abroad (.com);
- Gemini / OpenAI: need a VPN from mainland China.
"""

from dataclasses import dataclass
from typing import Optional

# Qwen3-Embedding is instruction-aware: queries get a one-line task, memory
# text gets none (as its model card recommends).
QWEN3_QUERY_INSTRUCTION = (
    "Instruct: Given a question or topic, retrieve personal memories that "
    "answer or relate to it\nQuery: ")


@dataclass(frozen=True)
class Preset:
    name: str
    key: str                  # stored with every vector; change it on any change
    provider: str             # "local" or "api"
    model: str                # model id (Hugging Face / ModelScope id, or API model)
    dimensions: int
    query_prefix: str = ""    # prepended to queries only
    base_url: Optional[str] = None
    secret: Optional[str] = None      # secrets.json section holding api_key
    max_batch: int = 32               # texts per API call
    send_dimensions: bool = False     # pass `dimensions` to the API (MRL models)
    note: str = ""
    # Cosine score below which a hit is treated as "no real match",
    # calibrated with core/memory_v2/bench (None: not measured yet).
    min_score: Optional[float] = None


PRESETS = {p.name: p for p in (
    Preset("local-qwen3-0.6b", "qwen3-embedding-0.6b:1024", "local",
           "Qwen/Qwen3-Embedding-0.6B", 1024, query_prefix=QWEN3_QUERY_INSTRUCTION,
           note="runs on this PC; ~1.2 GB download from ModelScope",
           min_score=0.46),   # re-calibrated on the Stage 5 recall evaluation
    Preset("local-bge-m3", "bge-m3:1024", "local", "BAAI/bge-m3", 1024,
           note="runs on this PC; ~2.3 GB download from ModelScope",
           min_score=0.65),
    Preset("dashscope-v4", "dashscope-text-embedding-v4:1024", "api",
           "text-embedding-v4", 1024,
           base_url="https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
           secret="dashscope", max_batch=10, send_dimensions=True,
           note="Alibaba Model Studio, international endpoint (Singapore)"),
    Preset("dashscope-v4-cn", "dashscope-text-embedding-v4:1024", "api",
           "text-embedding-v4", 1024,
           base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
           secret="dashscope_cn", max_batch=10, send_dimensions=True,
           note="same model, mainland endpoint (needs a mainland key)"),
    Preset("siliconflow-qwen3-8b", "siliconflow-qwen3-embedding-8b:1024", "api",
           "Qwen/Qwen3-Embedding-8B", 1024, query_prefix=QWEN3_QUERY_INSTRUCTION,
           base_url="https://api.siliconflow.cn/v1", secret="siliconflow",
           max_batch=32, send_dimensions=True,
           note="SiliconFlow; use api.siliconflow.com with an international key",
           min_score=0.46),   # calibrated on the Stage 5 recall evaluation (2026-11-14)
    Preset("gemini-embedding", "gemini-embedding-001:1536", "api",
           "gemini-embedding-001", 1536,
           base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
           secret="gemini", max_batch=100, send_dimensions=True,
           note="Google; needs a VPN from mainland China"),
)}


def get_preset(name: str) -> Preset:
    try:
        return PRESETS[name]
    except KeyError:
        raise ValueError(f"unknown embedder preset {name!r}; "
                         f"known: {', '.join(sorted(PRESETS))}") from None
