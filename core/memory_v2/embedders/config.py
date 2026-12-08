"""Which embedder Memory v2 uses: the owner's choice, stored next to the database.

``memory_v2_embedder.json`` in the Memory v2 home holds the preset name and,
optionally, a different ``base_url`` (for example DashScope's mainland
endpoint). No file means no embedder: meaning search is simply unavailable.

API keys never go in that file. They resolve like core/llm_keys.py: the
environment variable AMBER_<SECRET>_API_KEY first, then secrets.json
(``{"<secret>": {"api_key": "..."}}``); placeholder text counts as absent.
"""

import json
import os
from dataclasses import dataclass
from typing import Optional

from ..paths import MemoryV2Paths
from .presets import Preset, get_preset

CONFIG_FILE = "memory_v2_embedder.json"
_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))
SECRETS_PATH = os.path.join(_PROJECT_ROOT, "secrets.json")


@dataclass(frozen=True)
class EmbedderChoice:
    preset: Preset
    base_url: Optional[str] = None


def config_path(paths: MemoryV2Paths) -> str:
    return os.path.join(paths.home, CONFIG_FILE)


def read_choice(paths: MemoryV2Paths) -> Optional[EmbedderChoice]:
    """The owner's choice, or None (no file). A broken file raises ValueError."""
    try:
        with open(config_path(paths), encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        return None
    if not isinstance(data, dict) or not isinstance(data.get("preset"), str):
        raise ValueError(f"{config_path(paths)} must hold {{\"preset\": \"...\"}}")
    base_url = data.get("base_url")
    if base_url is not None and not (isinstance(base_url, str)
                                     and base_url.startswith("https://")):
        raise ValueError("base_url must be an https:// address")
    return EmbedderChoice(get_preset(data["preset"]), base_url)


def write_choice(paths: MemoryV2Paths, preset_name: str,
                 base_url: Optional[str] = None) -> None:
    get_preset(preset_name)  # validate first
    os.makedirs(paths.home, exist_ok=True)
    payload = {"preset": preset_name}
    if base_url:
        payload["base_url"] = base_url
    tmp = config_path(paths) + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(payload, fh, indent=2)
        fh.write("\n")
    os.replace(tmp, config_path(paths))


def load_api_key(secret: str, *, secrets_path: str = SECRETS_PATH) -> str:
    """The API key for ``secret`` or "" (never printed by callers)."""
    def clean(value):
        value = (value or "").strip() if isinstance(value, str) else ""
        return "" if not value or "PASTE" in value.upper() else value

    key = clean(os.environ.get(f"AMBER_{secret.upper()}_API_KEY"))
    if key:
        return key
    try:
        with open(secrets_path, encoding="utf-8") as fh:
            section = json.load(fh).get(secret) or {}
        return clean(section.get("api_key")) if isinstance(section, dict) else ""
    except (OSError, ValueError):
        return ""


def build_embedder(choice: EmbedderChoice, *, secrets_path: str = SECRETS_PATH):
    """An embedder object for the store, or ValueError explaining what is missing."""
    preset = choice.preset
    if preset.provider == "local":
        from .local import LocalEmbedder
        return LocalEmbedder(preset)
    key = load_api_key(preset.secret, secrets_path=secrets_path)
    if not key:
        raise ValueError(
            f"no API key for {preset.name}: put it in secrets.json as "
            f'{{"{preset.secret}": {{"api_key": "..."}}}} or set '
            f"AMBER_{preset.secret.upper()}_API_KEY")
    from .api import ApiEmbedder
    return ApiEmbedder(preset, key, base_url=choice.base_url)
