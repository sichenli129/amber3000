"""amber3000-specific protections for Memory v2, plus the package-test hook.

The generic memory_system tests live inside the portable package
(memory_system/tests/) so they travel with it. This host file:

- pulls those package tests into amber3000's normal test command
  (`python -m unittest discover -s tests -t . -v`) via load_tests;
- checks amber3000-only rules: the runtime files are gitignored, the runtime
  database never exists without its birth certificate, the package never
  references Amber memory files, and chat code reaches Memory v2 only through
  the one read-only door built in Stage 6 (webui_public/memory_context.py).

Run: python -m unittest discover -s tests -t . -v
"""

import importlib
import os
import pkgutil
import re
import unittest

import memory_system.tests as package_tests

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PACKAGE_DIR = os.path.join(REPO_ROOT, "memory_system")

# amber3000's planned runtime database (created only in Stage 2, on command).
RUNTIME_DB_RELATIVE = os.path.join("shared_state", "memory_v2.sqlite3")


def load_tests(loader, standard_tests, pattern):
    """Add every memory_system/tests/test_*.py module to this run."""
    suite = unittest.TestSuite([standard_tests])
    for info in pkgutil.walk_packages(package_tests.__path__,
                                      prefix=f"{package_tests.__name__}."):
        if info.name.rsplit(".", 1)[-1].startswith("test"):
            module = importlib.import_module(info.name)
            suite.addTests(loader.loadTestsFromModule(module))
    return suite


class RuntimeDatabaseProtectionTests(unittest.TestCase):
    def test_runtime_database_exists_only_with_its_birth_certificate(self):
        # Stage 2 rule: only the owner's `python -m core.memory_v2 init` creates
        # the runtime database, and it always writes the birth certificate.
        # A database without a certificate means something else created it.
        runtime_path = os.path.join(REPO_ROOT, RUNTIME_DB_RELATIVE)
        certificate = os.path.join(REPO_ROOT, "shared_state", "memory_v2.launch.json")
        if os.path.exists(runtime_path):
            self.assertTrue(os.path.exists(certificate),
                            "runtime database exists without its birth certificate")

    def test_runtime_files_are_gitignored(self):
        with open(os.path.join(REPO_ROOT, ".gitignore"), encoding="utf-8") as fh:
            gitignore = fh.read()
        for entry in ("shared_state/memory_v2.sqlite3",
                      "shared_state/memory_v2.launch.json",
                      "shared_state/memory_v2_settings.json",
                      "shared_state/memory_v2_backups/",
                      "shared_state/memory_v2*"):
            self.assertIn(entry, gitignore)

    def test_package_never_references_amber_memory_files(self):
        # The portable package (including its tests) knows nothing about Amber
        # paths. A docstring pointer to docs/design/amber_memory_v2_*.md is
        # fine; runtime memory FILE names and shard folders are not.
        for folder, _dirs, names in os.walk(PACKAGE_DIR):
            for name in names:
                if not name.endswith(".py"):
                    continue
                with open(os.path.join(folder, name), encoding="utf-8") as fh:
                    text = fh.read()
                for fragment in ("amber.txt", "amber_memory.txt", "memory_logs.json",
                                 "memory_stories", "shards/", "shards\\",
                                 "shared_state"):
                    self.assertNotIn(fragment, text,
                                     f"{folder}/{name} references {fragment}")


# Folders whose code runs chat or serves the UI.
_CHAT_CODE_DIRS = ("shards", "webui_public", "skills_public", "agent_eval",
                   os.path.join("core", "im"))
# Stage 6 (read-only integration) opened exactly one door from chat to Memory
# v2: the recall injector. It only reads, and only for the owner's web chat.
_THE_DOOR = os.path.join("webui_public", "memory_context.py")
# The only chat files that may use the door: the web chat route (injects the
# recalled memories) and the web entry point (warms the model up at boot).
# QQ, WeChat, calls, the agent layer and shard code must not appear here
# without a reviewed design (docs/design/qq_privacy_boundary.md).
_DOOR_USERS = {_THE_DOOR,
               os.path.join("webui_public", "routes", "chat.py"),
               os.path.join("webui_public", "app.py")}
# Any reference counts, not only `import` lines: importlib.import_module,
# __import__, or launching `python -m core.memory_v2` as a subprocess would all
# wire Memory v2 into chat. Chat code must not name these modules at all.
_DIRECT_WIRING = re.compile(
    r"\bcore\.memory_v2\b"
    r"|\bmemory_system\b"
    r"|^\s*from\s+core\s+import\s+[^#\n]*\bmemory_v2\b",
    re.M,
)
_DOOR_NAME = re.compile(r"\bmemory_context\b")


def _python_files_outside_memory_wiring():
    for folder in _CHAT_CODE_DIRS:
        for root, _dirs, files in os.walk(os.path.join(REPO_ROOT, folder)):
            for name in files:
                if name.endswith(".py"):
                    yield os.path.join(root, name)
    for name in os.listdir(os.path.join(REPO_ROOT, "core")):
        if name.endswith(".py"):
            yield os.path.join(REPO_ROOT, "core", name)
    for name in os.listdir(REPO_ROOT):
        if name.endswith(".py"):
            yield os.path.join(REPO_ROOT, name)


def _files_matching(pattern):
    found = set()
    for path in _python_files_outside_memory_wiring():
        with open(path, encoding="utf-8", errors="replace") as fh:
            if pattern.search(fh.read()):
                found.add(os.path.relpath(path, REPO_ROOT))
    return found


class OneDoorTests(unittest.TestCase):
    def test_only_the_door_names_memory_v2(self):
        self.assertEqual(_files_matching(_DIRECT_WIRING), {_THE_DOOR},
                         "chat code may reach Memory v2 only through "
                         "webui_public/memory_context.py")

    def test_only_the_web_chat_route_and_entry_point_use_the_door(self):
        self.assertEqual(_files_matching(_DOOR_NAME), _DOOR_USERS,
                         "a new chat path is using Memory v2 recall; channels "
                         "beyond the owner's web chat need a reviewed design")

    def test_the_door_only_reads(self):
        with open(os.path.join(REPO_ROOT, _THE_DOOR), encoding="utf-8") as fh:
            imports = [line.strip() for line in fh
                       if line.startswith(("import ", "from "))]
        self.assertEqual(imports, ["from core.memory_v2.chat_recall import get_service"])
        with open(os.path.join(REPO_ROOT, "core", "memory_v2", "chat_recall.py"),
                  encoding="utf-8") as fh:
            service = fh.read()
        # The service reads as the shard's agent, never as the owner, and
        # calls no writing or owner-only method.
        for forbidden in ("cli_owner_actor", "create_memory", "create_source",
                          "supersede_memory", "sync_embeddings", "request_deletion",
                          "approve_", "hard_delete", "search_memories",
                          "vector_search_memories", "hybrid_search_memories"):
            self.assertNotIn(forbidden, service)

    def test_guard_pattern_catches_the_import_forms(self):
        for line in ("from core.memory_v2 import settings",
                     "import memory_system",
                     "from memory_system.store import MemoryStore",
                     "from core import memory_v2",
                     # review finding L6: indirect forms must be caught too
                     "mod = importlib.import_module('core.memory_v2.settings')",
                     "store = __import__(\"memory_system\")",
                     "subprocess.run([sys.executable, '-m', 'core.memory_v2', 'approve'])"):
            self.assertRegex(line, _DIRECT_WIRING)
        for unrelated in ("from core import plaza", "memory_systems_note = 1",
                          "import core.memory_v3"):
            self.assertNotRegex(unrelated, _DIRECT_WIRING)


if __name__ == "__main__":
    unittest.main()
