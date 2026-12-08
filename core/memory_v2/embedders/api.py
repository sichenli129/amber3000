"""An embedder for any OpenAI-compatible /embeddings endpoint (DashScope,
SiliconFlow, Gemini, OpenAI...), through the already-installed `openai` SDK.

Sends memory text (and queries) to that service; stores nothing itself.
The API key is passed in by the caller and never printed or logged.
"""

from .presets import Preset


class ApiEmbedder:
    """memory_system's embedder contract over an OpenAI-compatible API."""

    def __init__(self, preset: Preset, api_key: str, *, base_url=None,
                 timeout: float = 30.0, client=None):
        if preset.provider != "api":
            raise ValueError(f"preset {preset.name} is not an API preset")
        self.preset = preset
        self.key = preset.key
        self.dimensions = preset.dimensions
        if client is None:
            from openai import OpenAI  # imported lazily: only API presets need it
            client = OpenAI(api_key=api_key, base_url=base_url or preset.base_url,
                            timeout=timeout, max_retries=2)
        self._client = client

    def embed_documents(self, texts):
        vectors = []
        size = self.preset.max_batch
        for start in range(0, len(texts), size):
            vectors.extend(self._embed(texts[start:start + size]))
        return vectors

    def embed_query(self, text):
        return self._embed([self.preset.query_prefix + text])[0]

    def _embed(self, texts):
        options = {"model": self.preset.model, "input": list(texts)}
        if self.preset.send_dimensions:
            options["dimensions"] = self.dimensions
        if self.preset.base_url and "dashscope" in self.preset.base_url:
            options["encoding_format"] = "float"
        response = self._client.embeddings.create(**options)
        # Gemini's compatible endpoint leaves index 0 out (None), so a missing
        # index means 0; anything but each position exactly once is refused.
        data = sorted(response.data, key=lambda item: item.index or 0)
        if [item.index or 0 for item in data] != list(range(len(texts))):
            raise ValueError("the API reply does not hold one vector per text")
        return [item.embedding for item in data]
