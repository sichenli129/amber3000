"""
tests/test_mcp_sse.py — config parsing + dispatch contract of the SSE bridge
(core/mcp_sse.py). No network, no real device — pure logic, in line with the
rest of the suite.
"""

import unittest

from core import mcp_sse


class TestSSEConfigDetection(unittest.TestCase):
    def test_sse_transport_detected(self):
        self.assertTrue(mcp_sse.is_sse_cfg({"transport": "sse", "url": "http://x/sse"}))

    def test_sse_transport_case_and_whitespace(self):
        self.assertTrue(mcp_sse.is_sse_cfg({"transport": "  SSE "}))

    def test_stdio_entries_not_matched(self):
        # a normal stdio server entry must NEVER route into the bridge
        self.assertFalse(mcp_sse.is_sse_cfg({"command": "python", "args": ["-m", "x"]}))
        self.assertFalse(mcp_sse.is_sse_cfg({"transport": "stdio", "command": "python"}))
        self.assertFalse(mcp_sse.is_sse_cfg({}))


class TestSSEParams(unittest.TestCase):
    def test_url_required(self):
        with self.assertRaises(ValueError):
            mcp_sse.params_from_cfg({"transport": "sse"})
        with self.assertRaises(ValueError):
            mcp_sse.params_from_cfg({"transport": "sse", "url": "   "})

    def test_params_carry_url_and_headers(self):
        p = mcp_sse.params_from_cfg({
            "transport": "sse",
            "url": "  http://192.168.1.50:80/sse  ",
            "headers": {"Authorization": "Bearer abc"},
        })
        self.assertEqual(p.url, "http://192.168.1.50:80/sse")
        self.assertEqual(p.headers, {"Authorization": "Bearer abc"})

    def test_headers_default_none(self):
        p = mcp_sse.params_from_cfg({"transport": "sse", "url": "http://x/sse"})
        self.assertIsNone(p.headers)

    def test_dispatch_marker_present(self):
        # mcp_client._run duck-types on `is_sse` — this attribute is the
        # bridge's contract. If this test fails, the dispatch silently breaks.
        p = mcp_sse.params_from_cfg({"transport": "sse", "url": "http://x/sse"})
        self.assertTrue(p.is_sse)


class TestMcpClientDispatch(unittest.TestCase):
    def test_stdio_params_lack_sse_marker(self):
        # StdioServerParameters must NOT accidentally carry is_sse=True,
        # otherwise stdio servers would route into the bridge.
        try:
            from core import mcp_client
        except Exception as e:                      # pragma: no cover
            self.skipTest(f"mcp_client import unavailable here: {e}")
        if not mcp_client.is_available():           # pragma: no cover
            self.skipTest("mcp SDK not installed")
        params = mcp_client._params_from_cfg({"command": "python", "args": []})
        self.assertFalse(getattr(params, "is_sse", False))


if __name__ == "__main__":
    unittest.main()
