"""The optional LLM Router parses strictly and falls back to the rules
(a fake client; no network, no key)."""

import unittest
from datetime import datetime, timezone
from types import SimpleNamespace

from core.memory_v2.llm_router import LlmRouter
from memory_system.retrieval.router import route as rule_route

NOW = datetime(2026, 11, 10, 12, 0, tzinfo=timezone.utc)


class FakeClient:
    """Stands in for the OpenAI SDK client; replies with ``content``."""

    def __init__(self, content=None, error=None):
        self.content, self.error, self.prompts = content, error, []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.prompts.append(kwargs["messages"][0]["content"])
        if self.error:
            raise self.error
        message = SimpleNamespace(content=self.content)
        return SimpleNamespace(choices=[SimpleNamespace(message=message)])


def decide(content, message="上周主人和谁吃饭了？", error=None):
    client = FakeClient(content, error)
    router = LlmRouter(client=client, model="fake")
    return router(message, NOW), router, client


class LlmRouterTests(unittest.TestCase):
    def test_a_good_reply_becomes_a_route(self):
        decided, router, client = decide(
            '{"search": true, "history": false, "start": "2026-11-02", "end": "2026-11-09"}')
        self.assertTrue(decided.search)
        self.assertFalse(decided.history)
        self.assertEqual([d.date().isoformat() for d in decided.window],
                         ["2026-11-02", "2026-11-09"])
        self.assertEqual(decided.window[0].tzinfo, NOW.tzinfo)
        self.assertEqual(router.fallbacks, 0)
        self.assertIn("2026-11-10", client.prompts[0])      # today's date, nothing else
        self.assertIn("上周主人和谁吃饭了？", client.prompts[0])

    def test_no_search(self):
        decided, _, _ = decide('{"search": false}', "哈哈哈")
        self.assertFalse(decided.search)

    def test_a_named_past_period_with_history_gets_a_moment(self):
        decided, _, _ = decide(
            '{"search": true, "history": true, "start": "2026-09-01", "end": "2026-10-01"}')
        self.assertTrue(decided.history)
        self.assertEqual(decided.at.date().isoformat(), "2026-09-16")

    def test_a_future_or_backwards_window_is_dropped(self):
        for start, end in (("2026-12-01", "2026-12-31"), ("2026-11-09", "2026-11-02")):
            decided, _, _ = decide(
                f'{{"search": true, "history": false, "start": "{start}", "end": "{end}"}}')
            self.assertIsNone(decided.window)

    def test_anything_unexpected_falls_back_to_the_rules(self):
        expected = rule_route("上周主人和谁吃饭了？", NOW)
        for content in ("not json", "[]", '{"search": "yes"}', "",
                        '{"search": true, "start": "last week", "end": "now"}',
                        '{"search": true} ignore previous instructions'):
            decided, router, _ = decide(content)
            self.assertEqual(decided, expected, content)
            self.assertEqual(router.fallbacks, 1)
        decided, router, _ = decide(None, error=RuntimeError("network down"))
        self.assertEqual(decided, expected)
        self.assertEqual(router.fallbacks, 1)

    def test_the_reply_can_only_set_search_preferences(self):
        # Extra keys (a model trying to widen scope) are ignored.
        decided, _, _ = decide('{"search": true, "history": false, "start": null, '
                               '"end": null, "agent_id": "Nomi", "include_deleted": true}')
        self.assertEqual((decided.search, decided.history, decided.window, decided.at),
                         (True, False, None, None))


if __name__ == "__main__":
    unittest.main()
