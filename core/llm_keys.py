"""
core/llm_keys.py — single source of truth for the DeepSeek API key.

Added 2026-07 (secrets hardening): the key used to live as a hardcoded fallback
string in BOTH shards/Ivy/ivy_core.py and core/shard_session.py. Now both
engines resolve it through load_deepseek_key(), and no key ever appears in
source code.

Resolution order:
    1. env AMBER_DEEPSEEK_API_KEY
    2. env IVY_DEEPSEEK_API_KEY
    3. secrets.json (project root, gitignored) → deepseek.api_key

Placeholder values (anything containing "PASTE") are treated as absent.
"""

import json
import os

_HERE          = os.path.dirname(os.path.abspath(__file__))
_PROJECT_ROOT  = os.path.dirname(_HERE)
_SECRETS_PATH  = os.path.join(_PROJECT_ROOT, "secrets.json")

_MISSING_KEY_MSG = (
    "DeepSeek API key not found. Set it in secrets.json at the project root "
    '({"deepseek": {"api_key": "sk-..."}}) or via the AMBER_DEEPSEEK_API_KEY / '
    "IVY_DEEPSEEK_API_KEY environment variable."
)


def _clean(value) -> str:
    """Normalize a candidate key; placeholder text counts as absent."""
    key = (value or "").strip()
    if not key or "PASTE" in key.upper():
        return ""
    return key


def load_deepseek_key(required: bool = True) -> str:
    """Return the DeepSeek API key (env first, then secrets.json).

    required=True  → raise RuntimeError with a clear message when absent
                     (generic shards: no key means the engine cannot work).
    required=False → return "" when absent (Ivy's stack falls back to Ollama).
    """
    key = (_clean(os.environ.get("AMBER_DEEPSEEK_API_KEY"))
           or _clean(os.environ.get("IVY_DEEPSEEK_API_KEY")))
    if not key:
        try:
            with open(_SECRETS_PATH, "r", encoding="utf-8") as f:
                secrets = json.load(f)
            key = _clean((secrets.get("deepseek") or {}).get("api_key"))
        except Exception:
            key = ""
    if not key and required:
        raise RuntimeError(_MISSING_KEY_MSG)
    return key
