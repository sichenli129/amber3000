"""Curated QQ sticker bank and rolling policy tests — no NapCat or LLM."""

import tempfile
import unittest
from pathlib import Path

from core.im import qq_stickers


def _touch(folder: Path, name: str, content: bytes | None = None) -> Path:
    path = folder / name
    if content is None:
        content = (
            b"GIF89a"
            if path.suffix.lower() == ".gif"
            else b"\xff\xd8\xff"
        )
    path.write_bytes(content)
    return path


class StickerBankTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.bank = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_discovers_numbered_supported_files_by_intent(self):
        first = _touch(self.bank, "speechless_01.jpg")
        second = _touch(self.bank, "speechless_02.gif")
        _touch(self.bank, "happy_celebrate_01.gif")
        _touch(self.bank, "missing_number.gif")
        _touch(self.bank, "speechless_03.txt")
        _touch(self.bank, "lying_extension.jpg", b"GIF89a")

        found = qq_stickers.discover_stickers(bank_root=self.bank)
        self.assertEqual(found["speechless"], [first.resolve(), second.resolve()])
        self.assertEqual(len(found["happy_celebrate"]), 1)
        self.assertNotIn("missing_number", found)
        self.assertNotIn("lying_extension", found)

    def test_live_rescan_sees_new_file_without_restart(self):
        self.assertEqual(qq_stickers.discover_stickers(bank_root=self.bank), {})
        _touch(self.bank, "neutral_01.gif")
        self.assertIn(
            "neutral",
            qq_stickers.discover_stickers(bank_root=self.bank),
        )

    def test_prompt_lists_intents_but_never_local_paths(self):
        _touch(self.bank, "angry_hurry_up_01.gif")
        instruction = qq_stickers.prompt_instruction(bank_root=self.bank)
        self.assertIn("angry_hurry_up", instruction)
        self.assertIn("接近但不必强求五成", instruction)
        self.assertIn("明确要求", instruction)
        self.assertIn("[QQ_STICKER_ONLY:意图]", instruction)
        self.assertIn("发送失败时的备用文案", instruction)
        self.assertNotIn(str(self.bank), instruction)


class StickerPolicyTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.bank = Path(self.temp.name)
        self.asset = _touch(self.bank, "speechless_01.gif")

    def tearDown(self):
        self.temp.cleanup()

    def test_no_consecutive_stickers(self):
        policy = qq_stickers.QQStickerPolicy(
            bank_root=self.bank,
            chooser=lambda items: items[0],
        )
        self.assertEqual(
            policy.choose("private:1", "speechless"),
            self.asset.resolve(),
        )
        self.assertIsNone(policy.choose("private:1", "speechless"))

    def test_max_five_in_rolling_ten_replies(self):
        policy = qq_stickers.QQStickerPolicy(
            max_per_10=5,
            bank_root=self.bank,
            chooser=lambda items: items[0],
        )
        results = []
        for index in range(10):
            requested = "speechless" if index % 2 == 0 else ""
            results.append(policy.choose("private:1", requested))
        self.assertEqual(sum(item is not None for item in results), 5)
        self.assertIsNone(policy.choose("private:1", "speechless"))

    def test_unknown_intent_is_denied(self):
        policy = qq_stickers.QQStickerPolicy(bank_root=self.bank)
        self.assertIsNone(policy.choose("private:1", "not_in_bank"))

    def test_file_uri_is_absolute(self):
        uri = qq_stickers.file_uri(self.asset)
        self.assertTrue(uri.startswith("file:///"))
        self.assertIn("speechless_01.gif", uri)


if __name__ == "__main__":
    unittest.main()
