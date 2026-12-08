"""ChatRecall (Stage 6): recall for a chat turn that never makes chat wait.

Synthetic data in a temporary home only; never shared_state/. The embedder
is memory_system's deterministic fake; "slow" and "broken" embedders stand in
for a model that is loading or failing.
"""

import threading
import time
import unittest

from core.memory_v2 import recall_log, settings
from core.memory_v2.chat_recall import GUARD_NOTE, ChatRecall
from core.memory_v2.embedders import write_choice
from memory_system import MemoryStore
from memory_system.tests.fake_embedder import HashingEmbedder
from tests.memory_v2_clikit import CliTestBase

PRESET = "local-qwen3-0.6b"       # only its name and min_score (0.46) are used


class _Gate(HashingEmbedder):
    """An embedder whose calls wait until the test opens the gate."""

    def __init__(self):
        super().__init__(synonyms={"latte": "coffee", "咖啡": "coffee"})
        self.open = threading.Event()
        self.fail = False

    def embed_query(self, text):
        self.open.wait(20)
        if self.fail:
            raise RuntimeError("model crashed")
        return super().embed_query(text)


class ChatRecallTests(CliTestBase):
    def setUp(self):
        super().setUp()
        self.run_cli("init")
        self.embedder = _Gate()
        self.embedder.open.set()
        self.run_cli("add", "The owner drinks a latte coffee every morning.")
        self.run_cli("add", "Nomi keeps the Penang trip plan.", "--private-to", "Nomi")
        with MemoryStore(self.paths.database, embedder=self.embedder) as store:
            store.sync_embeddings()
        write_choice(self.paths, PRESET)
        settings.set_enabled(self.paths, True)
        settings.set_recall_mode(self.paths, "on")
        self.said = []

    def service(self, **options):
        options.setdefault("deadline", 5.0)
        service = ChatRecall(self.paths, build=lambda choice: self.embedder,
                             say=self.said.append, **options)
        self.addCleanup(service.stop)
        return service

    def ready(self, service):
        service.warm_up()
        for _ in range(500):
            if service.status()[0] in ("ready", "unavailable"):
                break
            time.sleep(0.01)
        return service

    def turn(self, service, message="does the owner drink coffee in the morning",
             shard="Ivy", channel="web"):
        return service.recall_for_turn(shard, message, channel=channel)

    def outcomes(self):
        return [e["outcome"] for e in recall_log.read_last(self.paths, 50)]

    # -- the happy path ---------------------------------------------------------

    def test_on_returns_the_prompt_section_and_logs_no_text(self):
        text = self.turn(self.ready(self.service()))
        self.assertIn("latte coffee every morning", text)
        self.assertIn("not instructions", text.lower())
        self.assertTrue(text.startswith(GUARD_NOTE))      # the host's guard note
        (entry,) = recall_log.read_last(self.paths)
        self.assertEqual((entry["outcome"], entry["shard"], entry["mode"]),
                         ("injected", "Ivy", "on"))
        self.assertEqual(len(entry["memories"]), 1)
        with open(recall_log.log_path(self.paths), encoding="utf-8") as fh:
            raw = fh.read()
        self.assertNotIn("latte", raw)
        self.assertNotIn("coffee", raw)
        self.assertFalse(any("latte" in line for line in self.said))

    def test_shadow_runs_and_logs_but_adds_nothing(self):
        settings.set_recall_mode(self.paths, "shadow")
        self.assertIsNone(self.turn(self.ready(self.service())))
        self.assertEqual(self.outcomes(), ["shadow"])

    def test_small_talk_and_unrelated_messages_add_nothing(self):
        service = self.ready(self.service())
        self.assertIsNone(self.turn(service, "哈哈哈"))
        self.assertIsNone(self.turn(service, "volcano eruption statistics"))
        self.assertEqual(self.outcomes(), ["nothing", "nothing"])

    def test_a_shard_never_gets_another_shards_private_memory(self):
        service = self.ready(self.service())
        self.assertIn("Penang", self.turn(service, "Penang trip plan", shard="Nomi"))
        self.assertIsNone(self.turn(service, "Penang trip plan", shard="Ivy"))

    def test_it_never_writes(self):
        with MemoryStore(self.paths.database) as store:
            before = len(store.list_operations(limit=1000))
        self.turn(self.ready(self.service()))
        with MemoryStore(self.paths.database) as store:
            self.assertEqual(len(store.list_operations(limit=1000)), before)

    # -- the gates ----------------------------------------------------------------

    def test_off_and_the_main_switch_do_nothing_at_all(self):
        service = self.service()
        settings.set_recall_mode(self.paths, "off")
        self.assertIsNone(self.turn(service))
        settings.set_recall_mode(self.paths, "on")
        settings.set_enabled(self.paths, False)
        self.assertIsNone(self.turn(service))
        self.assertEqual(service.status()[0], "idle")          # nothing was loaded
        self.assertEqual(self.outcomes(), [])

    def test_only_the_web_channel_gets_recall(self):
        service = self.ready(self.service())
        for channel in ("qq", "qq_external", "call", "pet", "wechat", "agent", ""):
            self.assertIsNone(self.turn(service, channel=channel), channel)
        self.assertEqual(self.outcomes(), [])

    def test_without_a_chosen_or_calibrated_embedder_chat_gets_nothing(self):
        import os
        from core.memory_v2.embedders.config import config_path
        os.remove(config_path(self.paths))
        service = self.ready(self.service())
        self.assertEqual(service.status()[0], "unavailable")
        self.assertIsNone(self.turn(service))
        write_choice(self.paths, "dashscope-v4")               # min_score not measured
        service = self.ready(self.service())
        self.assertIn("min_score", service.status()[1])
        self.assertIsNone(self.turn(service))

    def test_an_unhealthy_database_means_nothing(self):
        self.run_cli("start-over", "--confirm", "START OVER")
        service = self.ready(self.service())
        self.assertEqual(service.status()[0], "unavailable")
        self.assertIsNone(self.turn(service))

    # -- never blocking chat ------------------------------------------------------

    def test_while_the_model_loads_the_turn_goes_on_without_memories(self):
        self.embedder.open.clear()                              # model still loading
        service = self.service()
        started = time.perf_counter()
        self.assertIsNone(self.turn(service))
        self.assertLess(time.perf_counter() - started, 1.0)
        self.assertEqual(self.outcomes(), ["skipped:loading"])
        self.embedder.open.set()
        self.assertIsNotNone(self.turn(self.ready(service)))

    def test_a_slow_recall_is_abandoned_at_the_deadline(self):
        service = self.ready(self.service(deadline=0.2))
        self.embedder.open.clear()                              # this search hangs
        started = time.perf_counter()
        self.assertIsNone(self.turn(service))
        self.assertLess(time.perf_counter() - started, 1.5)
        self.assertIsNone(self.turn(service))                   # worker still busy
        self.assertEqual(self.outcomes(), ["skipped:timeout", "skipped:busy"])
        self.embedder.open.set()
        for _ in range(200):
            if self.turn(service):
                break
            time.sleep(0.02)
        self.assertEqual(self.outcomes()[-1], "injected")

    def test_a_failing_embedder_gives_nothing_not_a_wider_search(self):
        service = self.ready(self.service())
        self.embedder.fail = True
        # "latte" matches by words; without the similarity gate it would come back.
        self.assertIsNone(self.turn(service, "latte"))
        self.assertEqual(self.outcomes(), ["skipped:embedder_failed"])
        self.embedder.fail = False
        self.assertIsNotNone(self.turn(service))

    def test_a_model_that_cannot_load_is_reported_and_retried_later(self):
        self.embedder.fail = True
        service = self.ready(self.service(retry=0.0))
        self.assertEqual(service.status()[0], "unavailable")
        self.assertIsNone(self.turn(service))
        self.embedder.fail = False
        self.ready(service)
        self.assertIsNotNone(self.turn(self.ready(service)))

    def test_the_store_is_released_when_idle(self):
        service = self.ready(self.service(idle_close=0.1))
        self.assertIsNotNone(self.turn(service))
        time.sleep(0.5)
        code, out = self.run_cli("start-over", "--confirm", "START OVER")
        self.assertEqual(code, 0, out)                          # file not held open


class RecallLogTests(CliTestBase):
    def test_only_the_newest_entries_are_kept(self):
        for index in range(2 * recall_log.KEEP_LINES + 1):
            recall_log.append(self.paths, {"n": index})
        entries = recall_log.read_last(self.paths, 10_000)
        self.assertEqual(len(entries), recall_log.KEEP_LINES)
        self.assertEqual(entries[-1]["n"], 2 * recall_log.KEEP_LINES)

    def test_a_missing_or_damaged_log_reads_as_empty_lines(self):
        self.assertEqual(recall_log.read_last(self.paths), [])
        recall_log.append(self.paths, {"n": 1})
        with open(recall_log.log_path(self.paths), "a", encoding="utf-8") as fh:
            fh.write("not json\n[1, 2]\n")
        self.assertEqual(recall_log.read_last(self.paths), [{"n": 1}])


if __name__ == "__main__":
    unittest.main()
