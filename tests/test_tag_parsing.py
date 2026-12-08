"""tests/test_tag_parsing.py — the tag parsers extracted from app.py.

These trigger real-world actions (phone calls, plaza posts, schedule writes), so a
regex slip is costly: Ivy calling you by accident, or a malformed schedule entry.
Now testable because they live in core.tag_parsing (no Flask, no threads).

Run: python -m unittest discover -s tests -t . -v
"""

import unittest

from core.tag_parsing import (
    _scan_call_tags, _scan_post_tag, _norm_time, _scan_schedule_tags,
    _scan_device_switch_tag, _scan_qq_poke_tags, _scan_qq_sticker_only_tag,
    _scan_qq_sticker_tag, _scan_qq_voice_tag,
)


class CallTagTest(unittest.TestCase):
    def test_call_now(self):
        action, delay, note, clean = _scan_call_tags("[CALL] 接电话啦")
        self.assertEqual(action, "call_now")
        self.assertEqual(clean, "接电话啦")             # tag stripped

    def test_call_in_with_note(self):
        action, delay, note, clean = _scan_call_tags("好的 [CALL_IN:300|该喝水了]")
        self.assertEqual((action, delay, note), ("call_later", 300, "该喝水了"))
        self.assertEqual(clean, "好的")

    def test_call_in_without_note(self):
        action, delay, note, _ = _scan_call_tags("[CALL_IN:60]")
        self.assertEqual((action, delay, note), ("call_later", 60, ""))

    def test_no_tag(self):
        self.assertEqual(_scan_call_tags("普通的回复"), (None, 0, "", "普通的回复"))

    def test_call_in_takes_priority_over_call(self):
        action, delay, _, _ = _scan_call_tags("[CALL][CALL_IN:30|x]")
        self.assertEqual((action, delay), ("call_later", 30))


class PostTagTest(unittest.TestCase):
    def test_post_with_content(self):
        found, content, clean = _scan_post_tag("[POST:今天好开心]")
        self.assertEqual((found, content, clean), (True, "今天好开心", ""))

    def test_bare_post_uses_reply(self):
        found, content, clean = _scan_post_tag("分享一下 [POST]")
        self.assertEqual((found, content), (True, ""))
        self.assertEqual(clean, "分享一下")

    def test_no_post_tag(self):
        self.assertEqual(_scan_post_tag("普通消息"), (False, "", "普通消息"))


class DeviceSwitchTagTest(unittest.TestCase):
    def test_switch_to_nomi(self):
        found, target, clean = _scan_device_switch_tag("好的 [DEVICE_SWITCH:Nomi]")
        self.assertEqual((found, target, clean), (True, "Nomi", "好的"))

    def test_case_insensitive(self):
        found, target, _ = _scan_device_switch_tag("[device_switch:ivy]")
        self.assertEqual((found, target), (True, "ivy"))

    def test_no_tag(self):
        self.assertEqual(_scan_device_switch_tag("换回糯米吧"), (False, "", "换回糯米吧"))


class QQVoiceTagTest(unittest.TestCase):
    def test_voice_request_is_stripped(self):
        self.assertEqual(
            _scan_qq_voice_tag("你现在去睡觉。[QQ_VOICE]"),
            (True, "你现在去睡觉。"),
        )

    def test_case_insensitive_and_multiple_tags(self):
        self.assertEqual(
            _scan_qq_voice_tag("[qq_voice]别闹。[QQ_VOICE]"),
            (True, "别闹。"),
        )

    def test_no_voice_request(self):
        self.assertEqual(
            _scan_qq_voice_tag("普通文字回复"),
            (False, "普通文字回复"),
        )


class QQStickerTagTest(unittest.TestCase):
    def test_sticker_only_intent_is_normalized_and_stripped(self):
        self.assertEqual(
            _scan_qq_sticker_only_tag(
                "才没有。[QQ_STICKER_ONLY:Teasing]"
            ),
            ("teasing", "才没有。"),
        )

    def test_sticker_intent_is_normalized_and_stripped(self):
        self.assertEqual(
            _scan_qq_sticker_tag("行吧。[QQ_STICKER:Speechless]"),
            ("speechless", "行吧。"),
        )

    def test_only_first_intent_is_selected_but_all_tags_are_stripped(self):
        self.assertEqual(
            _scan_qq_sticker_tag(
                "[QQ_STICKER:happy_celebrate]好耶[QQ_STICKER:neutral]"
            ),
            ("happy_celebrate", "好耶"),
        )

    def test_no_sticker_request(self):
        self.assertEqual(
            _scan_qq_sticker_tag("普通文字回复"),
            ("", "普通文字回复"),
        )


class QQPokeTagTest(unittest.TestCase):
    def test_normal_poke_is_detected_and_stripped(self):
        self.assertEqual(
            _scan_qq_poke_tags("知道了。[QQ_POKE]"),
            (True, False, "知道了。"),
        )

    def test_poke_only_wins_and_all_poke_tags_are_stripped(self):
        self.assertEqual(
            _scan_qq_poke_tags("[QQ_POKE]干嘛？[QQ_POKE_ONLY]"),
            (True, True, "干嘛？"),
        )

    def test_no_poke_request(self):
        self.assertEqual(
            _scan_qq_poke_tags("普通文字回复"),
            (False, False, "普通文字回复"),
        )


class NormTimeTest(unittest.TestCase):
    def test_zero_pads(self):
        self.assertEqual(_norm_time("9:05"), "09:05")

    def test_already_padded(self):
        self.assertEqual(_norm_time("14:30"), "14:30")

    def test_rejects_out_of_range(self):
        self.assertIsNone(_norm_time("25:00"))   # hour > 23
        self.assertIsNone(_norm_time("12:60"))   # minute > 59

    def test_rejects_malformed(self):
        self.assertIsNone(_norm_time("9:5"))     # minute not 2 digits
        self.assertIsNone(_norm_time("abc"))
        self.assertIsNone(_norm_time(""))


class ScheduleTagTest(unittest.TestCase):
    def test_add_json_array(self):
        adds, dels, clean = _scan_schedule_tags(
            '[SCHEDULE][{"title": "喝水", "time": "14:00"}][/SCHEDULE]')
        self.assertEqual(len(adds), 1)
        self.assertEqual(adds[0]["title"], "喝水")
        self.assertEqual(dels, [])
        self.assertEqual(clean, "")

    def test_add_single_dict_is_wrapped(self):
        adds, _, _ = _scan_schedule_tags('[SCHEDULE]{"title": "x", "time": "9:00"}[/SCHEDULE]')
        self.assertEqual(len(adds), 1)

    def test_delete(self):
        adds, dels, clean = _scan_schedule_tags("删掉这个 [SCHEDULE_DEL:s_123]")
        self.assertEqual((adds, dels), ([], ["s_123"]))
        self.assertEqual(clean, "删掉这个")

    def test_malformed_json_is_swallowed(self):
        # bad JSON must not crash — it's dropped, tag still stripped
        adds, dels, clean = _scan_schedule_tags("[SCHEDULE]not valid json[/SCHEDULE]")
        self.assertEqual((adds, dels, clean), ([], [], ""))

    def test_no_tags(self):
        self.assertEqual(_scan_schedule_tags("普通文字"), ([], [], "普通文字"))


if __name__ == "__main__":
    unittest.main()
