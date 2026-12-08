"""QQ voice transport tests — no Fish API and no real NapCat."""

import os
import tempfile
import unittest
from unittest import mock

from core.im import qq_handler, qq_voice
from core.im.onebot_client import OneBotClient


class FakeClient:
    def __init__(self):
        self.private_records = []
        self.group_records = []
        self.private_texts = []
        self.group_texts = []

    def send_private_record(self, user_id, file_uri):
        self.private_records.append((user_id, file_uri))

    def send_group_record(self, group_id, file_uri):
        self.group_records.append((group_id, file_uri))

    def send_private_msg(self, user_id, text):
        self.private_texts.append((user_id, text))

    def send_group_msg(self, group_id, text):
        self.group_texts.append((group_id, text))


class RecordSegmentTest(unittest.TestCase):
    def test_record_segment_shape(self):
        self.assertEqual(
            OneBotClient.record_segment("file:///C:/tmp/ivy.mp3"),
            [{
                "type": "record",
                "data": {"file": "file:///C:/tmp/ivy.mp3"},
            }],
        )


class VoiceDeliveryTest(unittest.TestCase):
    def test_disabled_feature_does_not_synthesize(self):
        client = FakeClient()
        with mock.patch.object(qq_voice, "_synthesize_to_mp3") as synth:
            sent = qq_voice.try_send_voice(
                client, "123", "你好", is_group=False,
                config={"voice_enabled": False},
            )
        self.assertFalse(sent)
        synth.assert_not_called()

    def test_oversized_reply_falls_back_without_synthesis(self):
        client = FakeClient()
        with mock.patch.object(qq_voice, "_synthesize_to_mp3") as synth:
            sent = qq_voice.try_send_voice(
                client, "123", "太" * 11, is_group=False,
                config={"voice_enabled": True, "voice_max_chars": 10},
            )
        self.assertFalse(sent)
        synth.assert_not_called()

    def test_private_voice_sends_and_removes_temp_file(self):
        client = FakeClient()
        fd, path = tempfile.mkstemp(suffix=".mp3")
        os.close(fd)
        with mock.patch.object(qq_voice, "_synthesize_to_mp3", return_value=path):
            sent = qq_voice.try_send_voice(
                client, "123", "别熬夜。", is_group=False,
                config={
                    "voice_enabled": True,
                    "voice_max_chars": 350,
                    "shard": "Ivy",
                },
            )
        self.assertTrue(sent)
        self.assertEqual(client.private_records[0][0], "123")
        self.assertTrue(client.private_records[0][1].startswith("file:///"))
        self.assertFalse(os.path.exists(path))

    def test_group_voice_uses_group_destination(self):
        client = FakeClient()
        fd, path = tempfile.mkstemp(suffix=".mp3")
        os.close(fd)
        with mock.patch.object(qq_voice, "_synthesize_to_mp3", return_value=path):
            sent = qq_voice.try_send_voice(
                client, "456", "都安静。", is_group=True,
                config={"voice_enabled": True, "voice_max_chars": 350},
            )
        self.assertTrue(sent)
        self.assertEqual(client.group_records[0][0], "456")

    def test_synthesis_failure_returns_false(self):
        client = FakeClient()
        with mock.patch.object(
            qq_voice, "_synthesize_to_mp3", side_effect=RuntimeError("offline"),
        ):
            sent = qq_voice.try_send_voice(
                client, "123", "重要的话", is_group=False,
                config={"voice_enabled": True, "voice_max_chars": 350},
            )
        self.assertFalse(sent)
        self.assertEqual(client.private_records, [])


class HandlerFallbackTest(unittest.TestCase):
    def test_failed_voice_attempt_falls_back_to_private_text(self):
        client = FakeClient()
        voice_module = mock.Mock()
        voice_module.try_send_voice.return_value = False
        with mock.patch.object(qq_handler, "_qq_voice", voice_module):
            sent_as = qq_handler._send_reply(
                client, "123", "别熬夜。",
                wants_voice=True, is_group=False,
                cfg={"voice_enabled": True},
            )
        self.assertEqual(sent_as, "text")
        self.assertEqual(client.private_texts, [("123", "别熬夜。")])

    def test_successful_voice_does_not_duplicate_text(self):
        client = FakeClient()
        voice_module = mock.Mock()
        voice_module.try_send_voice.return_value = True
        with mock.patch.object(qq_handler, "_qq_voice", voice_module):
            sent_as = qq_handler._send_reply(
                client, "456", "都安静。",
                wants_voice=True, is_group=True,
                cfg={"voice_enabled": True},
            )
        self.assertEqual(sent_as, "voice")
        self.assertEqual(client.group_texts, [])


if __name__ == "__main__":
    unittest.main()
