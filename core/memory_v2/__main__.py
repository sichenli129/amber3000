"""Entry point: python -m core.memory_v2 <command>"""

import sys

from .cli import main

# Only the command-line entry point owns the process's console encoding:
# Windows consoles otherwise garble Chinese memory text.
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

sys.exit(main())
