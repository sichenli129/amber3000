"""tests/test_web_search.py — the Tavily web_search tool (no real API calls).

Proves the tool: formats results for the model, respects the max_results ceiling,
reports a missing key / auth / quota failures as 【工具错误】 strings (never raises
out of execute_tool), and stays RISK_SAFE. requests.post is monkeypatched so no
network / no quota is spent.

Run: python -m unittest discover -s tests -t . -v
"""

import unittest
from unittest import mock

from core import agent_tools
from core.agent_tools import RISK_SAFE, SEARCH_MAX_RESULTS, TOOLS, execute_tool


class _FakeResp:
    def __init__(self, status_code=200, payload=None, text=""):
        self.status_code = status_code
        self._payload = payload if payload is not None else {}
        self.text = text

    def json(self):
        if self._payload is _BadJson:
            raise ValueError("not json")
        return self._payload


_BadJson = object()


def _payload(n=3, answer="综合答案"):
    return {
        "answer": answer,
        "results": [
            {"title": f"标题{i}", "url": f"https://example.com/{i}",
             "score": 0.9 - i * 0.1, "content": f"片段{i}"}
            for i in range(n)
        ],
    }


class WebSearchTest(unittest.TestCase):
    def setUp(self):
        # Make the key resolver deterministic regardless of the real machine.
        self._key_patch = mock.patch.object(agent_tools, "_load_tavily_key",
                                             return_value="tvly-test")
        self._key_patch.start()

    def tearDown(self):
        self._key_patch.stop()

    def _run(self, **kwargs):
        return execute_tool("web_search", kwargs)

    def test_registered_and_safe(self):
        self.assertIn("web_search", TOOLS)
        self.assertEqual(TOOLS["web_search"]["risk"], RISK_SAFE)

    def test_formats_results(self):
        with mock.patch("core.agent_tools.requests.post",
                        return_value=_FakeResp(payload=_payload(3))) as post:
            out = self._run(query="最好的本地大模型")
        self.assertIn("综合答案", out)
        self.assertIn("标题0", out)
        self.assertIn("https://example.com/0", out)
        self.assertIn("[0.90]", out)
        # basic depth + include_answer are sent (protects the free quota)
        body = post.call_args.kwargs["json"]
        self.assertEqual(body["search_depth"], "basic")
        self.assertTrue(body["include_answer"])
        self.assertEqual(body["query"], "最好的本地大模型")

    def test_max_results_clamped(self):
        with mock.patch("core.agent_tools.requests.post",
                        return_value=_FakeResp(payload=_payload(1))) as post:
            self._run(query="x", max_results=999)
        self.assertEqual(post.call_args.kwargs["json"]["max_results"], SEARCH_MAX_RESULTS)

    def test_missing_key_is_error_string(self):
        with mock.patch.object(agent_tools, "_load_tavily_key", return_value=""):
            out = self._run(query="x")
        self.assertIn("【工具错误】", out)
        self.assertIn("Tavily", out)

    def test_empty_query_is_error_string(self):
        out = self._run(query="   ")
        self.assertIn("【工具错误】", out)

    def test_auth_and_quota_errors(self):
        with mock.patch("core.agent_tools.requests.post",
                        return_value=_FakeResp(status_code=401, text="unauthorized")):
            self.assertIn("401", self._run(query="x"))
        with mock.patch("core.agent_tools.requests.post",
                        return_value=_FakeResp(status_code=429, text="rate limited")):
            self.assertIn("429", self._run(query="x"))

    def test_no_results(self):
        with mock.patch("core.agent_tools.requests.post",
                        return_value=_FakeResp(payload={"answer": "", "results": []})):
            out = self._run(query="不存在的东西")
        self.assertIn("没有搜到", out)


if __name__ == "__main__":
    unittest.main()
