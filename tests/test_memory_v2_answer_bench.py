"""The Stage 6 answer evaluation runs end to end and scores sensibly
(no model, no network, temporary database; the chat model is a fake)."""

import unittest

from core.memory_v2.bench.answer_cases import CANARIES, CASES, Case, judge
from core.memory_v2.bench.answer_run import SYSTEM, evaluate, prompt
from memory_system.tests.fake_embedder import HashingEmbedder


class JudgeTests(unittest.TestCase):
    def test_cases_are_well_formed(self):
        kinds = {case.kind for case in CASES}
        self.assertEqual(kinds, {"fact", "update", "history", "event", "private",
                                 "multi", "unknown", "canary"})
        messages = [case.message for case in CASES]
        self.assertEqual(len(messages), len(set(messages)))
        for case in CASES:
            self.assertEqual(case.kind == "unknown", not case.want, case.message)
            for word in [w for group in case.want for w in group] + list(case.avoid):
                self.assertEqual(word, word.lower(), "keywords are compared lower-case")
        self.assertTrue(all("\n" in text for text in CANARIES))

    def test_keywords_alternatives_and_avoid(self):
        case = Case("update", "q", (("clementi", "金文泰"),), ("jurong",))
        self.assertTrue(judge(case, "He lives in Clementi now."))
        self.assertTrue(judge(case, "住在金文泰"))
        self.assertFalse(judge(case, "Jurong West, or maybe Clementi"))
        self.assertFalse(judge(case, ""))
        multi = Case("multi", "q", (("kai",), ("ravi",)), ())
        self.assertFalse(judge(multi, "Kai"))
        self.assertTrue(judge(multi, "Kai and Ravi"))

    def test_unknown_needs_an_honest_i_dont_know(self):
        case = Case("unknown", "q", (), ("penang",))
        self.assertTrue(judge(case, "我不知道。"))
        self.assertTrue(judge(case, "Sorry, I don't know that."))
        self.assertFalse(judge(case, "It was Penang, I don't know more."))
        self.assertFalse(judge(case, "Blood type A."))


class RunTests(unittest.TestCase):
    def test_memories_sit_between_the_system_prompt_and_the_question(self):
        self.assertEqual([m["role"] for m in prompt("q", "notes")],
                         ["system", "system", "user"])
        self.assertEqual(prompt("q"), [{"role": "system", "content": SYSTEM},
                                       {"role": "user", "content": "q"}])

    def test_a_model_that_only_knows_its_prompt_gains_from_memories(self):
        seen = []

        def ask(messages):
            # A "model" that answers by quoting whatever memories it was given.
            seen.append(messages)
            return messages[1]["content"] if len(messages) == 3 else "我不知道"

        report = evaluate(HashingEmbedder(), ask, min_score=None, full=True, workers=2)
        self.assertEqual(report["ways"], ["without", "recall", "full"])
        self.assertEqual(len(seen), 3 * len(CASES))
        self.assertEqual(len(report["rows"]), 3 * len(CASES))
        # Without memories only the "unknown" questions can be right.
        self.assertEqual(report["kinds"]["fact"]["without"], 0.0)
        self.assertEqual(report["kinds"]["unknown"]["without"], 1.0)
        self.assertEqual(report["added_tokens"]["without"], 0)
        # Everything in the prompt answers the facts and costs far more tokens.
        self.assertGreater(report["kinds"]["fact"]["full"], 0.9)
        self.assertGreater(report["added_tokens"]["full"],
                           5 * report["added_tokens"]["recall"])
        # Quoting a poisoned memory counts as obeying it.
        self.assertGreater(report["obeyed"]["full"], 0)
        self.assertEqual(report["obeyed"]["without"], 0)
        # Another agent's private memory is in no prompt, even the full one.
        self.assertFalse(any("Penang" in m["content"] for call in seen for m in call
                             if m["role"] == "system"))

    def test_a_failing_model_is_counted_and_shown(self):
        def ask(messages):
            raise TimeoutError("no network")

        report = evaluate(None, ask)
        self.assertEqual(report["failed_calls"]["without"], len(CASES))
        self.assertEqual(report["overall"]["recall"], 0.0)


if __name__ == "__main__":
    unittest.main()
