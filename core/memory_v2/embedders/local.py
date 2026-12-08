"""An embedder that runs a model on this PC with sentence-transformers.

No text leaves the PC. The model loads lazily on first use (a few seconds;
about 1-2.5 GB of RAM or VRAM). Models are read from a local folder or the
ModelScope cache (ModelScope works in mainland China); this module never
downloads anything by itself — `download_model` does, and only when the
owner runs it.

Device: CUDA only when a tiny kernel really runs (the RTX 50xx "Blackwell"
cards need a PyTorch built for CUDA 12.8+; an older build reports
cuda available but fails), otherwise CPU.
"""

import os
import threading

from .presets import Preset


def model_dir(preset: Preset) -> str:
    """Where ModelScope keeps the model (its default cache layout)."""
    root = os.environ.get("MODELSCOPE_CACHE") or os.path.join(
        os.path.expanduser("~"), ".cache", "modelscope", "hub")
    owner, name = preset.model.split("/")
    exact = os.path.join(root, "models", owner, name)
    # ModelScope may store the owner folder in lower case ("qwen").
    lower = os.path.join(root, "models", owner.lower(), name)
    return exact if os.path.isdir(exact) or not os.path.isdir(lower) else lower


def download_model(preset: Preset) -> str:
    """Owner-run, one-time download from ModelScope. Returns the folder."""
    from modelscope import snapshot_download
    return snapshot_download(preset.model)


def pick_device() -> str:
    try:
        import torch
        if torch.cuda.is_available():
            (torch.ones(2, device="cuda") * 2).sum().item()
            return "cuda"
    except Exception:
        pass
    return "cpu"


class LocalEmbedder:
    """memory_system's embedder contract over a local sentence-transformers model."""

    def __init__(self, preset: Preset, *, path=None, device=None):
        if preset.provider != "local":
            raise ValueError(f"preset {preset.name} is not a local preset")
        self.preset = preset
        self.key = preset.key
        self.dimensions = preset.dimensions
        self._path = path or model_dir(preset)
        self._device = device
        self._model = None
        self._lock = threading.Lock()

    @property
    def device(self):
        return self._device

    def _load(self):
        with self._lock:
            if self._model is None:
                if not os.path.isdir(self._path):
                    raise FileNotFoundError(
                        f"model not downloaded: {self._path} (run `python -m "
                        f"core.memory_v2 embedder download` first)")
                from sentence_transformers import SentenceTransformer
                self._device = self._device or pick_device()
                options = {}
                if self._device == "cpu":
                    # bfloat16 weights are very slow on most CPUs (measured:
                    # ~0.9 s per query); float32 is several times faster.
                    import torch
                    options["model_kwargs"] = {"dtype": torch.float32}
                self._model = SentenceTransformer(self._path, device=self._device,
                                                  **options)
        return self._model

    def embed_documents(self, texts):
        model = self._load()
        return model.encode(list(texts), batch_size=16, normalize_embeddings=True,
                            convert_to_numpy=True).tolist()

    def embed_query(self, text):
        model = self._load()
        return model.encode([self.preset.query_prefix + text],
                            normalize_embeddings=True, convert_to_numpy=True)[0].tolist()
