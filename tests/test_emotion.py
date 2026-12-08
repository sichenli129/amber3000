"""tests/test_emotion.py — emotion-tag parsing + palette enforcement.

A wrong emotion = wrong portrait shown in the UI. _strip_emotion is the defensive
layer that falls back to "neutral" when the model goes off-script, so it's worth
pinning down. core.shard_session imports cleanly (no threads / no LLM at import).

Run: python -m unittest discover -s tests -t . -v
"""

import unittest

from core.shard_session import EMOTION_PALETTE, _strip_emotion


class EmotionParsingTest(unittest.TestCase):
    def test_valid_tag_is_parsed_and_stripped(self):
        clean, emotion = _strip_emotion("我才不在乎呢 [EMOTION:smug]")
        self.assertEqual(emotion, "smug")
        self.assertEqual(clean, "我才不在乎呢")          # tag removed from text

    def test_tag_is_case_insensitive(self):
        _, emotion = _strip_emotion("whatever [EMOTION:HAPPY]")
        self.assertEqual(emotion, "happy")

    def test_unknown_emotion_falls_back_to_neutral(self):
        clean, emotion = _strip_emotion("乱写一个 [EMOTION:banana]")
        self.assertEqual(emotion, "neutral")             # off-script → neutral
        self.assertEqual(clean, "乱写一个")               # still strips the tag

    def test_missing_tag_is_neutral(self):
        clean, emotion = _strip_emotion("没有标签的回复")
        self.assertEqual(emotion, "neutral")
        self.assertEqual(clean, "没有标签的回复")

    def test_palette_shape(self):
        self.assertEqual(len(EMOTION_PALETTE), 16)
        self.assertEqual(len(set(EMOTION_PALETTE)), 16)   # no duplicates
        self.assertIn("neutral", EMOTION_PALETTE)
        self.assertTrue(all(name == name.lower() for name in EMOTION_PALETTE))


if __name__ == "__main__":
    unittest.main()
