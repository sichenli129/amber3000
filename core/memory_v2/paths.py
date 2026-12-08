"""Where amber3000 keeps its Memory v2 runtime files.

Default home is <project>/shared_state/ (all gitignored). Every function takes
an explicit home so tests use temporary folders and never touch shared_state/.
The AMBER_MEMORY_V2_HOME environment variable can redirect the command line.
"""

import os
from dataclasses import dataclass
from typing import Optional

from memory_system.lifecycle.launch import certificate_path_for

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DEFAULT_HOME = os.path.join(_PROJECT_ROOT, "shared_state")
HOME_ENV = "AMBER_MEMORY_V2_HOME"

DATABASE_FILE = "memory_v2.sqlite3"
SETTINGS_FILE = "memory_v2_settings.json"
BACKUP_DIR = "memory_v2_backups"


@dataclass(frozen=True)
class MemoryV2Paths:
    home: str
    database: str
    certificate: str   # birth certificate: memory_v2.launch.json
    settings: str      # on/off switch: memory_v2_settings.json
    backups: str       # memory_v2_backups/


def resolve_paths(home: Optional[str] = None) -> MemoryV2Paths:
    """Explicit ``home`` wins, then AMBER_MEMORY_V2_HOME, then shared_state/."""
    home = os.path.abspath(home or os.environ.get(HOME_ENV) or DEFAULT_HOME)
    database = os.path.join(home, DATABASE_FILE)
    return MemoryV2Paths(
        home=home,
        database=database,
        certificate=certificate_path_for(database),
        settings=os.path.join(home, SETTINGS_FILE),
        backups=os.path.join(home, BACKUP_DIR),
    )
