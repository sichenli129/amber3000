"""Bilingual retrieval evaluation on a small synthetic corpus.

Each case is a query and the exact set of memories it must return, so
recall and precision are both checked. Covers Chinese, English, and mixed
text, 1-2 character Chinese, short English words, case and width folding,
prefixes, history, agent isolation, and negative retrieval (design
evaluation cases 1-4, 13-15).

All data is synthetic.
Run (from the folder that contains memory_system/):
    python -m unittest discover -s memory_system/tests -t . -v
"""

import unittest

from memory_system.tests.testkit import AGENT_A, AGENT_B, OWNER, StoreTestBase

# key -> (text, extra memory fields)
CORPUS = {
    "cake":     ("Ivy今天说cheesecake太甜了", {}),
    "recipe":   ("Cheesecake recipe from the bakery on Main Street", {}),
    "ai":       ("Test-Owner researches AI safety", {}),
    "said":     ("I said it rains in Taipei", {}),
    "tea":      ("我喜欢喝茶，不太喜欢咖啡", {}),
    "name":     ("茶晓茵 is Ivy's Chinese name", {}),
    "duck":     ("北京烤鸭很好吃", {}),
    "trip":     ("下个月去北京出差", {}),
    "fullwide": ("ＡＩ全角字母测试", {}),
    "gpt":      ("用ChatGPT写code，然后在GitHub提交", {}),
    "ntu":      ("Test-Owner is a master's student at NTU", {}),
    "dogplan":  ("Test-Owner plans to leave the dog at the farm", {}),
    "ivy_ep":   ("Agent-A promised to remind Test-Owner about the 牙医 appointment",
                 {"scope_type": "agent_private", "agent_id": "agent-a",
                  "subject_type": "agent", "subject_id": "agent-a",
                  "attributed_to": "assistant"}),
    "nomi_ep":  ("Agent-B 陪 Test-Owner 聊了牙医的事",
                 {"scope_type": "agent_private", "agent_id": "agent-b",
                  "subject_type": "agent", "subject_id": "agent-b",
                  "attributed_to": "assistant"}),
}

# (query, mode, keys agent-a must get, in any order)
CASES = [
    ("cheesecake", "all", {"cake", "recipe"}),            # mixed + plain English
    ("CHEESECAKE", "all", {"cake", "recipe"}),            # case folding
    ("cheese", "all", {"cake", "recipe"}),                # prefix of a longer word
    ("太甜", "all", {"cake"}),                             # two Chinese characters
    ("Ivy cheesecake", "all", {"cake"}),                  # two words, both needed
    ("Ivy 太甜", "all", {"cake"}),                         # mixed query
    ("AI", "all", {"ai", "fullwide"}),                    # never inside "said"
    ("ａｉ", "all", {"ai", "fullwide"}),                  # full-width query
    ("茶", "all", {"tea", "name"}),                        # one Chinese character
    ("喝茶", "all", {"tea"}),
    ("北京", "all", {"duck", "trip"}),
    ("北京烤鸭", "all", {"duck"}),                          # phrase, not scattered pairs
    ("烤鸭北京", "all", set()),                            # wrong order is not a phrase
    ("北京烤鸭", "any", {"duck", "trip"}),                  # overlap ranking mode
    ("chatgpt", "all", {"gpt"}),
    ("GitHub 提交", "all", {"gpt"}),
    ("NTU", "all", {"ntu"}),
    ("dog farm", "all", {"dogplan"}),
    ("牙医", "all", {"ivy_ep"}),                           # agent-a's own episode only
    ("volcano", "all", set()),                            # negative retrieval
    ("火山", "all", set()),
]


class BilingualEvaluationTests(StoreTestBase):
    def setUp(self):
        super().setUp()
        source = self.fx.make_source(self.cmd())
        self.key_of = {}
        for key, (text, fields) in CORPUS.items():
            actor = AGENT_A if fields.get("agent_id") == "agent-a" else (
                AGENT_B if fields.get("agent_id") == "agent-b" else OWNER)
            if actor is not OWNER:
                source_for = self.fx.make_source(self.cmd(), actor=actor,
                                                 agent_id=fields["agent_id"])
            else:
                source_for = source
            mid = self.fx.make_memory(self.cmd(), source_for, text=text,
                                      actor=actor, **fields)
            self.key_of[mid] = key
        self.view = self.store.agent_view(AGENT_A)

    def keys(self, hits):
        return {self.key_of[h.memory.record.id] for h in hits}

    def test_every_case_has_full_recall_and_precision(self):
        failures = []
        for query, mode, expected in CASES:
            got = self.keys(self.view.search(query, mode=mode))
            if got != expected:
                failures.append(f"{query!r} ({mode}): expected {sorted(expected)}, "
                                f"got {sorted(got)}")
        self.assertEqual(failures, [])

    def test_best_match_ranks_first_in_any_mode(self):
        hits = self.view.search("北京烤鸭", mode="any")
        self.assertEqual(self.key_of[hits[0].memory.record.id], "duck")

    def test_the_other_agent_finds_its_own_episode_only(self):
        hits = self.store.agent_view(AGENT_B).search("牙医")
        self.assertEqual(self.keys(hits), {"nomi_ep"})


if __name__ == "__main__":
    unittest.main()
