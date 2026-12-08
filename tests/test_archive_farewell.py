"""tests/test_archive_farewell.py — Tier-2: memory archive + farewell (Ivy stack).

Verifies the clear+archive mechanism AND the new farewell-on-archive feature,
WITHOUT touching real data or calling the real LLM:
  - every path (memory_logs / memory_stories / amber.txt / amber archive) is
    redirected to a throwaway temp dir,
  - the OpenAI client, crystallization threads, and farewell generators are stubbed.

So this test can NEVER archive or wipe your real memory_logs.json or amber.txt.

Run: python -m unittest discover -s tests -t . -v
"""

import json
import os
import shutil
import sys
import tempfile
import unittest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_IVY_DIR = os.path.join(_ROOT, "shards", "Ivy")
if _IVY_DIR not in sys.path:
    sys.path.insert(0, _IVY_DIR)   # Ivy's bare-import quirk — needs this on path

import ivy_core  # noqa: E402


class _FakeMsg:     content = "- 测试精华条目"
class _FakeChoice:  message = _FakeMsg()
class _FakeResp:    choices = [_FakeChoice()]


class _FakeClient:
    class chat:
        class completions:
            @staticmethod
            def create(**kwargs):
                return _FakeResp()


class ArchiveFarewellTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._orig = {k: getattr(ivy_core, k) for k in (
            "MEMORY_LOG_PATH", "STORIES_DIR", "AMBER_RULES_PATH",
            "AMBER_RULES_ARCHIVE_DIR", "client",
            "generate_small_farewell", "generate_big_farewell",
            "crystallize_amber_memory", "crystallize_structured_memory",
        )}
        ivy_core.MEMORY_LOG_PATH         = os.path.join(self.tmp, "memory_logs.json")
        ivy_core.STORIES_DIR             = os.path.join(self.tmp, "memory_stories")
        ivy_core.AMBER_RULES_PATH        = os.path.join(self.tmp, "amber.txt")
        ivy_core.AMBER_RULES_ARCHIVE_DIR = os.path.join(self.tmp, "memory_ambers")
        os.makedirs(ivy_core.STORIES_DIR, exist_ok=True)
        ivy_core.client = _FakeClient()                              # no real LLM
        ivy_core.crystallize_amber_memory      = lambda *a, **k: None
        ivy_core.crystallize_structured_memory = lambda *a, **k: None
        ivy_core.generate_small_farewell = lambda: "小别·测试"
        ivy_core.generate_big_farewell   = lambda amber_full: ("短·再见", "长信·" + amber_full[:8])
        ivy_core.pop_pending_farewell()                             # clear leftovers

    def tearDown(self):
        for k, v in self._orig.items():
            setattr(ivy_core, k, v)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _seed_logs(self, n):
        data = [{"turn_index": i + 1, "user": "u", "assistant": "a"} for i in range(n)]
        with open(ivy_core.MEMORY_LOG_PATH, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)

    # ── memory_logs (short-term) archive + small farewell ────────────────────
    def test_archive_fires_at_1000(self):
        self._seed_logs(999)
        triggered = ivy_core.save_to_permanent_log("用户", "回复")
        self.assertTrue(triggered)
        with open(ivy_core.MEMORY_LOG_PATH, encoding="utf-8") as f:
            self.assertEqual(json.load(f), [])                      # active log reset
        arch = [f for f in os.listdir(ivy_core.STORIES_DIR) if f.startswith("memory_story_")]
        self.assertEqual(len(arch), 1)                              # one era sealed
        with open(os.path.join(ivy_core.STORIES_DIR, arch[0]), encoding="utf-8") as f:
            self.assertEqual(len(json.load(f)), 1000)               # holds all 1000
        self.assertEqual(ivy_core.pop_pending_farewell(), "小别·测试")

    def test_no_archive_below_1000(self):
        self._seed_logs(10)
        triggered = ivy_core.save_to_permanent_log("用户", "回复")
        self.assertFalse(triggered)
        self.assertEqual(
            [f for f in os.listdir(ivy_core.STORIES_DIR) if f.startswith("memory_story_")], [])
        with open(ivy_core.MEMORY_LOG_PATH, encoding="utf-8") as f:
            self.assertEqual(len(json.load(f)), 11)                 # just appended
        self.assertEqual(ivy_core.pop_pending_farewell(), "")        # no farewell

    # ── amber.txt (long-term) archive + big farewell + letter ────────────────
    def test_amber_archive_above_500(self):
        with open(ivy_core.AMBER_RULES_PATH, "w", encoding="utf-8") as f:
            f.write("\n".join(f"- 记忆{i}" for i in range(501)))
        ivy_core.load_structured_memory(max_lines=500)
        with open(ivy_core.AMBER_RULES_PATH, encoding="utf-8") as f:
            self.assertIn("测试精华条目", f.read())                  # reset to precious line
        arch = [f for f in os.listdir(ivy_core.AMBER_RULES_ARCHIVE_DIR) if f.startswith("amber_")]
        self.assertEqual(len(arch), 1)                              # amber archived
        letters = [f for f in os.listdir(ivy_core.STORIES_DIR) if f.startswith("farewell_letter_")]
        self.assertEqual(len(letters), 1)                          # the letter is left
        self.assertEqual(ivy_core.pop_pending_farewell(), "短·再见")

    def test_amber_no_archive_below_500(self):
        with open(ivy_core.AMBER_RULES_PATH, "w", encoding="utf-8") as f:
            f.write("\n".join(f"- 记忆{i}" for i in range(100)))
        ivy_core.load_structured_memory(max_lines=500)
        self.assertFalse(os.path.isdir(ivy_core.AMBER_RULES_ARCHIVE_DIR))   # nothing archived
        self.assertEqual(
            [f for f in os.listdir(ivy_core.STORIES_DIR) if f.startswith("farewell_letter_")], [])
        self.assertEqual(ivy_core.pop_pending_farewell(), "")


if __name__ == "__main__":
    unittest.main()
