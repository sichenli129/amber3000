"""
tests/test_pet_body.py — pure-logic tests for core/pet_body.py (no network,
no device, no threads). Covers the [EMOTION:xxx] mirror parsing, emotion
normalization, and the config gate (missing / disabled / stdio entries are
all no-ops).
"""

import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import pet_body


class TestMirrorReply(unittest.TestCase):
    """mirror_reply must forward exactly the tagged, valid emotions."""

    def _mirror(self, text):
        calls = []
        with mock.patch.object(pet_body, "show_emotion", lambda e: calls.append(e)):
            pet_body.mirror_reply(text)
        return calls

    def test_valid_tag_is_forwarded(self):
        self.assertEqual(self._mirror("哼。[EMOTION:smug]"), ["smug"])

    def test_tag_is_case_insensitive(self):
        self.assertEqual(self._mirror("[emotion:HAPPY] 好耶"), ["happy"])

    def test_no_tag_is_a_noop(self):
        self.assertEqual(self._mirror("plain reply, no tag"), [])

    def test_unknown_emotion_is_a_noop(self):
        self.assertEqual(self._mirror("[EMOTION:zalgo]"), [])

    def test_none_text_does_not_raise(self):
        self.assertEqual(self._mirror(None), [])


class TestConfigGate(unittest.TestCase):
    """_load_cfg returns None unless amber_pet exists, is enabled, and uses
    a network transport."""

    def _cfg_with(self, servers):
        tmp = tempfile.NamedTemporaryFile(
            "w", suffix=".json", delete=False, encoding="utf-8")
        json.dump({"mcpServers": servers}, tmp)
        tmp.close()
        self.addCleanup(os.unlink, tmp.name)
        with mock.patch.object(pet_body, "_MCP_CONFIG", tmp.name):
            return pet_body._load_cfg()

    def test_missing_entry(self):
        self.assertIsNone(self._cfg_with({}))

    def test_disabled_entry(self):
        self.assertIsNone(self._cfg_with({
            "amber_pet": {"disabled": True, "transport": "http", "url": "http://x/mcp"},
        }))

    def test_stdio_entry_is_rejected(self):
        self.assertIsNone(self._cfg_with({
            "amber_pet": {"command": "python", "args": ["x.py"]},
        }))

    def test_enabled_http_entry(self):
        cfg = self._cfg_with({
            "amber_pet": {"transport": "http", "url": "http://192.168.43.58:18791/mcp"},
        })
        self.assertIsNotNone(cfg)
        self.assertEqual(cfg["url"], "http://192.168.43.58:18791/mcp")

    def test_unreadable_file(self):
        with mock.patch.object(pet_body, "_MCP_CONFIG", "Z:\\nope\\missing.json"):
            self.assertIsNone(pet_body._load_cfg())


class TestShowEmotionBlocking(unittest.TestCase):
    """block=True path: config gate message + normalization, still no network."""

    def test_unconfigured_returns_message(self):
        with mock.patch.object(pet_body, "_load_cfg", return_value=None):
            out = pet_body.show_emotion("happy", block=True)
        self.assertIn("未配置或已禁用", out)

    def test_unknown_emotion_normalizes_to_neutral(self):
        seen = {}
        def fake_call(cfg, emotion):
            seen["emotion"] = emotion
            return "ok"
        with mock.patch.object(pet_body, "_load_cfg", return_value={"transport": "http", "url": "http://x/mcp"}), \
             mock.patch.object(pet_body, "_call_show_face", fake_call):
            out = pet_body.show_emotion("EXTREMELY_MAD", block=True)
        self.assertEqual(seen["emotion"], "neutral")
        self.assertIn("neutral", out)

    def test_device_error_is_reported_not_raised(self):
        def boom(cfg, emotion):
            raise TimeoutError("no route to pendant")
        with mock.patch.object(pet_body, "_load_cfg", return_value={"transport": "http", "url": "http://x/mcp"}), \
             mock.patch.object(pet_body, "_call_show_face", boom):
            out = pet_body.show_emotion("sad", block=True)
        self.assertIn("TimeoutError", out)


if __name__ == "__main__":
    unittest.main()
