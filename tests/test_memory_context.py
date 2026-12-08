"""webui_public/memory_context.py: the one door from chat to Memory v2.

The service behind the door is replaced by a fake; its own behavior is
covered in test_memory_v2_chat_recall.py. No database is opened here.
"""

import unittest
from unittest import mock

from webui_public import memory_context


class _FakeService:
    def __init__(self, text=None, error=None):
        self.text, self.error, self.calls, self.warmed = text, error, [], 0

    def recall_for_turn(self, shard, message, *, channel):
        self.calls.append((shard, message, channel))
        if self.error:
            raise self.error
        return self.text

    def warm_up(self):
        self.warmed += 1
        if self.error:
            raise self.error


class MemoryContextTests(unittest.TestCase):
    def use(self, service):
        patcher = mock.patch.object(memory_context, "get_service", lambda: service)
        patcher.start()
        self.addCleanup(patcher.stop)
        return service

    def test_recalled_text_becomes_one_system_message(self):
        service = self.use(_FakeService(text="[stored notes]\n- a fact"))
        message = memory_context._memory_recall_msg("Ivy", "what do I drink?", "")
        self.assertEqual(message, {"role": "system", "content": "[stored notes]\n- a fact"})
        self.assertEqual(service.calls, [("Ivy", "what do I drink?", "web")])

    def test_nothing_recalled_means_no_message(self):
        self.use(_FakeService(text=None))
        self.assertIsNone(memory_context._memory_recall_msg("Ivy", "哈哈哈", ""))

    def test_the_routes_source_is_passed_on_as_the_channel(self):
        service = self.use(_FakeService(text=None))
        for source in ("call", "pet", "something-new"):
            memory_context._memory_recall_msg("Nomi", "hi", source)
        self.assertEqual([call[2] for call in service.calls],
                         ["call", "pet", "something-new"])

    def test_a_memory_problem_never_breaks_the_turn(self):
        self.use(_FakeService(error=RuntimeError("database on fire")))
        self.assertIsNone(memory_context._memory_recall_msg("Ivy", "hello", ""))
        memory_context.warm_up_memory()            # must not raise


if __name__ == "__main__":
    unittest.main()
