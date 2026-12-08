"""A deterministic stand-in embedder for tests (no model, no network).

``HashingEmbedder`` turns text into the bilingual search tokens, optionally
maps synonyms onto one concept word (so "coffee", "latte" and "咖啡" can mean
the same thing, the way a real model would place them close together), and
hashes each token into a fixed number of dimensions. Equal or overlapping
texts get similar vectors; unrelated texts get nearly orthogonal ones.

It records every text it was asked to embed, so tests can prove what was
(and was not) sent to the embedder.

Not collected by unittest discovery (filename does not start with `test`).
"""

import hashlib

from memory_system.retrieval.tokenizer import index_tokens


class HashingEmbedder:
    def __init__(self, key="test-hash:64", dimensions=64, synonyms=None):
        self.key = key
        self.dimensions = dimensions
        self.synonyms = dict(synonyms or {})
        self.documents_seen = []
        self.queries_seen = []
        self.fail_with = None      # set to an exception to simulate an outage
        self.override = None       # callable(texts) -> vectors, for bad replies

    def embed_documents(self, texts):
        if self.fail_with is not None:
            raise self.fail_with
        self.documents_seen.extend(texts)
        if self.override is not None:
            return self.override(texts)
        return [self._vector(t) for t in texts]

    def embed_query(self, text):
        if self.fail_with is not None:
            raise self.fail_with
        self.queries_seen.append(text)
        return self._vector(text)

    def _vector(self, text):
        # Synonyms are whole phrases replaced before tokenizing.
        lowered = text.casefold()
        for phrase, concept in self.synonyms.items():
            lowered = lowered.replace(phrase.casefold(), f" {concept} ")
        vector = [0.0] * self.dimensions
        for token in index_tokens(lowered).split():
            digest = hashlib.sha256(token.encode("utf-8")).digest()
            index = int.from_bytes(digest[:4], "little") % self.dimensions
            vector[index] += 1.0 if digest[4] & 1 else -1.0
        if not any(vector):
            vector[0] = 1.0  # empty text still has a direction
        return vector
