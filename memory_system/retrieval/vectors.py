"""Embedding vectors: the embedder contract, the stored format, and similarity.

Standard library only. The package never computes embeddings itself and
never imports a model or an SDK: the host supplies an *embedder*, any object
with

    key: str            names the model and its settings, for example
                        "qwen3-embedding-0.6b:1024". Vectors of different keys
                        never mix; a new key means re-embedding.
    dimensions: int     length of every vector it returns (1..4096)
    embed_documents(texts: list[str]) -> list[list[float]]
                        one vector per text, in order (memory text)
    embed_query(text: str) -> list[float]
                        one vector for a search query (some models embed
                        queries and documents differently)

Stored format: unit length (so cosine similarity is a plain dot product),
little-endian float32, 4 bytes per dimension.

Any failure inside the embedder, or a reply of the wrong shape, raises
``EmbedderError``: nothing is written, and meaning search can fail soft.
"""

from __future__ import annotations

import array
import math
import sys
from typing import List, Sequence, Tuple

from .. import schema
from ..errors import EmbedderError, ValidationError

_sumprod = getattr(math, "sumprod", None)  # Python 3.12+; C speed


def check_embedder(embedder) -> Tuple[str, int]:
    """(key, dimensions) of a host embedder, or ValidationError."""
    key = getattr(embedder, "key", None)
    dims = getattr(embedder, "dimensions", None)
    if (not isinstance(key, str) or not 1 <= len(key) <= schema.MAX_EMBEDDER_KEY_LENGTH
            or not schema.EMBEDDER_KEY_PATTERN.fullmatch(key)):
        raise ValidationError(
            "embedder.key must be 1-100 characters of letters, digits and _.:@/+- "
            "(starting with a letter or digit)")
    if (not isinstance(dims, int) or isinstance(dims, bool)
            or not 1 <= dims <= schema.MAX_EMBEDDING_DIMENSIONS):
        raise ValidationError(
            f"embedder.dimensions must be an integer 1..{schema.MAX_EMBEDDING_DIMENSIONS}")
    for name in ("embed_documents", "embed_query"):
        if not callable(getattr(embedder, name, None)):
            raise ValidationError(f"embedder has no callable {name}()")
    return key, dims


def embed_documents(embedder, texts: Sequence[str]) -> List[array.array]:
    """Unit vectors for ``texts``; any embedder problem is an EmbedderError."""
    try:
        raw = embedder.embed_documents(list(texts))
    except Exception as exc:  # the host's code: network, quota, model errors
        raise EmbedderError(f"embedder failed: {type(exc).__name__}: {exc}") from exc
    try:
        raw = list(raw)
    except TypeError as exc:
        raise EmbedderError("embedder returned no list of vectors") from exc
    if len(raw) != len(texts):
        raise EmbedderError(f"embedder returned {len(raw)} vectors for {len(texts)} texts")
    return [unit_vector(v, embedder.dimensions) for v in raw]


def embed_query(embedder, text: str) -> array.array:
    """The unit vector of a search query; any problem is an EmbedderError."""
    try:
        raw = embedder.embed_query(text)
    except Exception as exc:
        raise EmbedderError(f"embedder failed: {type(exc).__name__}: {exc}") from exc
    return unit_vector(raw, embedder.dimensions)


def unit_vector(values, dimensions: int) -> array.array:
    """``values`` scaled to length 1 as float32; EmbedderError if the shape is
    wrong, a value is not a finite number, or the vector is all zeros."""
    try:
        values = list(values)
    except TypeError as exc:
        raise EmbedderError("a vector must be a sequence of numbers") from exc
    if len(values) != dimensions:
        raise EmbedderError(f"vector has {len(values)} dimensions, expected {dimensions}")
    floats = []
    for v in values:
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            raise EmbedderError("a vector value is not a finite number")
        floats.append(float(v))
    norm = math.sqrt(dot(floats, floats))
    if norm == 0.0 or not math.isfinite(norm):
        raise EmbedderError("vector has no direction (all zeros)")
    return array.array("f", (v / norm for v in floats))


def to_blob(vector: array.array) -> bytes:
    """Little-endian float32 bytes, the stored format on every platform."""
    if sys.byteorder == "big":
        vector = array.array("f", vector)
        vector.byteswap()
    return vector.tobytes()


def from_blob(blob: bytes) -> array.array:
    vector = array.array("f")
    vector.frombytes(blob)
    if sys.byteorder == "big":
        vector.byteswap()
    return vector


def dot(a, b) -> float:
    """Dot product; for unit vectors this is the cosine similarity."""
    if _sumprod is not None:
        return _sumprod(a, b)
    return math.fsum(x * y for x, y in zip(a, b))
