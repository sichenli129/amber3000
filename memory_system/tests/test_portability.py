"""Portability and isolation of the memory_system package.

Proves:
- importing memory_system pulls in NO forbidden dependency (web frameworks,
  host agent code, LLM SDKs, embedding providers);
- the package source contains only standard-library imports;
- the package tests themselves depend only on the standard library and
  memory_system, so a copied folder can check itself in any host.

Host-specific protections (for example "the host's runtime database was never
created") belong in the host's own tests, not here.

Run (from the folder that contains memory_system/):
    python -m unittest discover -s memory_system/tests -t . -v
"""

import ast
import json
import os
import subprocess
import sys
import unittest

import memory_system

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
PACKAGE_DIR = os.path.dirname(TESTS_DIR)
HOST_ROOT = os.path.dirname(PACKAGE_DIR)  # the folder memory_system/ was dropped into

# Code structure rule (README): soft limit ~400 lines; this hard ceiling only
# catches a file that has clearly outgrown "one concern".
MAX_SOURCE_LINES = 650

# Module prefixes that must never be imported by the portable package.
# (Includes amber3000's own top-level packages as a concrete host example.)
FORBIDDEN_MODULE_PREFIXES = (
    "flask", "webui_public", "core", "shards", "openai", "requests",
    "numpy", "torch", "transformers", "anthropic",
)

# The complete allowlist of top-level imports permitted inside the package.
ALLOWED_STDLIB_IMPORTS = {
    "sqlite3", "uuid", "datetime", "json", "dataclasses", "hashlib",
    "unicodedata", "os", "re", "typing", "contextlib", "__future__",
    # Stage 4 vectors: float32 storage, unit length and dot products, byte order.
    "array", "math", "sys",
    "memory_system",  # intra-package absolute references, if any
}

# Package tests may additionally use these standard-library testing helpers.
ALLOWED_TEST_IMPORTS = ALLOWED_STDLIB_IMPORTS | {
    "unittest", "tempfile", "ast", "subprocess", "sys",
    "random",  # seeded random walks (test_search_incremental)
}


def _top_level_imports(path):
    with open(path, encoding="utf-8") as fh:
        tree = ast.parse(fh.read(), filename=path)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            yield node.module or ""


def _py_files(directory):
    """Every .py file under ``directory``, subfolders included."""
    for root, dirs, names in os.walk(directory):
        dirs[:] = sorted(d for d in dirs if d != "__pycache__")
        for name in sorted(names):
            if name.endswith(".py"):
                yield os.path.join(root, name)


def _source_files():
    """The package's own code: everything except its tests."""
    return [p for p in _py_files(PACKAGE_DIR)
            if os.path.commonpath([p, TESTS_DIR]) != TESTS_DIR]


# The package layout: one folder per area, one concern per file.
EXPECTED_SOURCE_FILES = {
    "__init__.py", "models.py", "errors.py",
    "schema/__init__.py", "schema/vocabulary.py", "schema/validators.py",
    "schema/ddl.py", "schema/ddl_v2.py", "schema/upgrade_steps.py",
    "lifecycle/__init__.py", "lifecycle/launch.py", "lifecycle/backup.py",
    "lifecycle/migrations.py",
    "retrieval/__init__.py", "retrieval/tokenizer.py", "retrieval/vectors.py",
    "retrieval/fusion.py", "retrieval/timephrases.py", "retrieval/router.py",
    "retrieval/budget.py", "retrieval/recall.py", "retrieval/render.py",
    "store/__init__.py", "store/base.py", "store/common.py", "store/guards.py",
    "store/health.py",
    "store/read/__init__.py", "store/read/reads.py", "store/read/agent_view.py",
    "store/read/versions.py", "store/read/visibility.py", "store/read/filters.py",
    "store/write/__init__.py", "store/write/writes.py", "store/write/links.py",
    "store/write/edits.py",
    "store/delete/__init__.py", "store/delete/deletion_requests.py",
    "store/delete/deletion.py",
    "store/search/__init__.py", "store/search/fulltext.py", "store/search/vector.py",
    "store/search/hybrid.py", "store/search/embeddings.py", "store/search/arguments.py",
}


class StaticImportTests(unittest.TestCase):
    def test_package_source_uses_only_allowed_imports(self):
        for path in _source_files():
            for module in _top_level_imports(path):
                self.assertIn(module.split(".")[0], ALLOWED_STDLIB_IMPORTS,
                              f"{path} imports {module}")

    def test_package_tests_are_self_contained(self):
        for path in _py_files(TESTS_DIR):
            for module in _top_level_imports(path):
                top = module.split(".")[0]
                self.assertIn(top, ALLOWED_TEST_IMPORTS, f"{path} imports {module}")

    def test_package_has_expected_one_concern_files(self):
        files = {os.path.relpath(p, PACKAGE_DIR).replace(os.sep, "/")
                 for p in _source_files()}
        self.assertEqual(files, EXPECTED_SOURCE_FILES)
        self.assertTrue(os.path.exists(os.path.join(PACKAGE_DIR, "README.md")))
        self.assertTrue(os.path.exists(os.path.join(TESTS_DIR, "__init__.py")))


class DistributionFilesTests(unittest.TestCase):
    """The folder can be handed to someone else: license, version, guide."""

    def test_license_is_mit_with_copyright_holder(self):
        with open(os.path.join(PACKAGE_DIR, "LICENSE"), encoding="utf-8") as fh:
            text = fh.read()
        self.assertTrue(text.startswith("MIT License"))
        self.assertIn("Copyright (c) 2026 Sichen Li", text)

    def test_package_version_is_semantic_and_separate_from_schema(self):
        self.assertRegex(memory_system.__version__, r"^\d+\.\d+\.\d+$")
        self.assertEqual(memory_system.__version__, "0.5.0")
        self.assertIsInstance(memory_system.SCHEMA_VERSION, int)

    def test_integration_quickstart_runs(self):
        # The guide's quickstart is executed verbatim (only DB_PATH redirected
        # to a temporary file) so the documentation cannot silently rot.
        import re
        import tempfile

        with open(os.path.join(PACKAGE_DIR, "INTEGRATION.md"), encoding="utf-8") as fh:
            guide = fh.read()
        match = re.search(
            r"<!-- quickstart:start -->\s*```python\n(.*?)```\s*<!-- quickstart:end -->",
            guide, re.S,
        )
        self.assertIsNotNone(match, "INTEGRATION.md quickstart block not found")
        code = match.group(1)
        self.assertIn('DB_PATH = "my_agent_memory.sqlite3"', code)
        with tempfile.TemporaryDirectory(prefix="memory_v2_quickstart_") as tmp:
            db_path = os.path.join(tmp, "quickstart.sqlite3")
            code = code.replace('"my_agent_memory.sqlite3"', repr(db_path))
            exec(compile(code, "INTEGRATION.md quickstart", "exec"), {})
            self.assertTrue(os.path.exists(db_path))


class StructureRuleTests(unittest.TestCase):
    def test_no_source_file_outgrows_one_concern(self):
        for path in _source_files():
            with open(path, encoding="utf-8") as fh:
                count = sum(1 for _ in fh)
            self.assertLessEqual(count, MAX_SOURCE_LINES,
                                 f"{os.path.basename(path)} has {count} lines; split it")

    def test_memory_store_public_api_is_unchanged_by_the_split(self):
        from memory_system import MemoryStore
        for name in ("open", "close", "get_memory", "list_memories", "create_source",
                     "create_memory", "supersede_memory", "soft_delete_memory",
                     "hard_delete_memory", "erase_source", "request_deletion",
                     "approve_deletion_request", "verify_invariants", "health_check"):
            self.assertTrue(callable(getattr(MemoryStore, name, None)), name)


class RuntimeImportIsolationTests(unittest.TestCase):
    def test_fresh_import_pulls_no_forbidden_modules(self):
        probe = (
            "import sys, json\n"
            "import memory_system\n"
            "print(json.dumps(sorted(sys.modules.keys())))\n"
        )
        result = subprocess.run(
            [sys.executable, "-c", probe], capture_output=True, text=True,
            cwd=HOST_ROOT, timeout=120,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        loaded = json.loads(result.stdout.strip().splitlines()[-1])
        for module in loaded:
            self.assertNotIn(module.split(".")[0], FORBIDDEN_MODULE_PREFIXES,
                             f"importing memory_system loaded forbidden {module}")

    def test_package_location_is_the_portable_folder(self):
        self.assertEqual(
            os.path.normcase(os.path.dirname(memory_system.__file__)),
            os.path.normcase(PACKAGE_DIR),
        )


if __name__ == "__main__":
    unittest.main()
