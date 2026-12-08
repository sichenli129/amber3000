"""
secrets_util.py — load API keys from the project-root secrets.json.

Extracted from app.py (2026-07) as the first step of the blueprint refactor.
secrets.json is gitignored; a missing or malformed file yields {} so callers
degrade gracefully instead of crashing.
"""

import json
import os


def load_secrets() -> dict:
    """Load secrets.json from the project root. Returns {} on any error."""
    secrets_path = os.path.join(os.path.dirname(__file__), "..", "secrets.json")
    try:
        with open(os.path.normpath(secrets_path), "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}
