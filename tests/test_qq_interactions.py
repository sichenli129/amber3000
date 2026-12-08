"""QQ native reaction and situational quote tests — no NapCat or LLM."""

import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from core.im import qq_activity, qq_handler, qq_reactions, qq_stickers
from core.im.onebot_client import OneBotClient


def _event(message_id, *, kind="private", user_id=1, group_id=None, message=None):
    event = {
        "post_type": "message",
        "message_type": kind,
        "message_id": message_id,
        "user_id": user_id,
        "message": message if message is not None else [
            {"type": "text", "data": {"text": "hello"}},
        ],
    }
    if group_id is not None:
        event["group_id"] = group_id
    return event


class ReactionPolicyTest(unittest.TestCase):
    def test_clear_signal_can_choose_matching_unicode_reaction(self):
        policy = qq_reactions.QQReactionPolicy(
            chance=1.0, random_value=lambda: 0.0,
        )
        self.assertEqual(
            policy.choose("private:1", "哈哈哈哈笑死我了"),
            qq_reactions.REACTION_EMOJI_IDS["joy"],
        )

    def test_random_gate_can_decline_suitable_reaction(self):
        policy = qq_reactions.QQReactionPolicy(
            chance=0.35, random_value=lambda: 0.9,
        )
        self.assertIsNone(policy.choose("private:1", "爱你！"))

    def test_no_consecutive_reactions_or_recent_duplicate(self):
        policy = qq_reactions.QQReactionPolicy(
            chance=1.0, random_value=lambda: 0.0,
        )
        self.assertIsNotNone(policy.choose("private:1", "哈哈哈哈"))
        self.assertIsNone(policy.choose("private:1", "天啊真的假的"))
        self.assertIsNone(policy.choose("private:1", "普通的一句"))
        self.assertIsNone(policy.choose("private:1", "又笑死我了哈哈"))
        self.assertIsNotNone(policy.choose("private:1", "天啊真的假的"))

    def test_long_or_code_message_is_not_reacted_to(self):
        policy = qq_reactions.QQReactionPolicy(
            chance=1.0, random_value=lambda: 0.0,
        )
        self.assertIsNone(policy.choose("private:1", "```python\nprint('哈哈')\n```"))
        self.assertIsNone(policy.choose("private:2", "哈哈" * 100))


class ActivityQuoteTest(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.tracker = qq_activity.QQActivityTracker(clock=lambda: self.now)

    def test_private_quotes_when_newer_message_arrives(self):
        first = _event(10)
        second = _event(11)
        self.tracker.observe(first)
        self.tracker.observe(second)
        self.assertTrue(self.tracker.should_quote(first))
        self.assertFalse(self.tracker.should_quote(second))

    def test_private_reply_segment_is_quoted_without_burst(self):
        event = _event(10, message=[
            {"type": "reply", "data": {"id": "9"}},
            {"type": "text", "data": {"text": "这个呢？"}},
        ])
        self.tracker.observe(event)
        self.assertTrue(self.tracker.should_quote(event))

    def test_quiet_group_does_not_quote_but_active_group_does(self):
        first = _event(10, kind="group", user_id=1, group_id=99)
        self.tracker.observe(first)
        self.assertFalse(self.tracker.should_quote(first))

        second = _event(11, kind="group", user_id=2, group_id=99)
        third = _event(12, kind="group", user_id=1, group_id=99)
        self.tracker.observe(second)
        self.tracker.observe(third)
        self.assertTrue(self.tracker.should_quote(third))

    def test_bot_echo_is_not_counted_as_activity(self):
        echo = _event(10, kind="group", user_id=7, group_id=99)
        echo["self_id"] = 7
        self.assertIsNone(self.tracker.observe(echo))

    def test_synchronous_listener_observation_is_not_repeated_by_worker(self):
        handler = qq_handler.QQHandler({"shard": "Ivy"}, object())
        event = _event(10)
        with (
            mock.patch.object(handler, "observe_event") as observe,
            mock.patch.object(handler, "_handle_private"),
        ):
            handler.handle_event(event, activity_observed=True)
            observe.assert_not_called()
            handler.handle_event(event)
            observe.assert_called_once_with(event)


class OneBotInteractionTest(unittest.TestCase):
    def test_owner_transport_tags_are_removed_before_memory_write(self):
        class Session:
            def __init__(self):
                response = SimpleNamespace(
                    choices=[SimpleNamespace(message=SimpleNamespace(
                        content="行吧。[QQ_STICKER:teasing][QQ_VOICE][EMOTION:smug]",
                    ))],
                )
                completions = SimpleNamespace(create=lambda **_kwargs: response)
                self.client = SimpleNamespace(
                    chat=SimpleNamespace(completions=completions),
                )

            def prepare_turn(self, _text, **kwargs):
                self.instruction = kwargs["qq_interaction_instruction"]
                return {
                    "client": self.client,
                    "model": "test",
                    "messages": [],
                    "temperature": 0.1,
                    "user_sent_at": datetime.now(timezone.utc),
                    "is_owner": True,
                }

            def finish_turn(self, _user_text, reply, **_kwargs):
                self.memory_reply = reply

        session = Session()
        with mock.patch.object(qq_handler.pet_body, "show_emotion"):
            plan = qq_handler._reply_owner(
                session,
                "在吗",
                interaction_instruction="QQ CAPABILITIES",
            )
            plan.finalize(plan.text)
        self.assertEqual(session.instruction, "QQ CAPABILITIES")
        self.assertEqual(session.memory_reply, "行吧。 [EMOTION:smug]")
        self.assertEqual(
            (
                plan.text,
                plan.wants_voice,
                plan.sticker_intent,
                plan.sticker_only,
                plan.poke_requested,
                plan.poke_only,
            ),
            ("行吧。", True, "teasing", False, False, False),
        )

    def test_sticker_only_sends_no_text_and_returns_truthful_memory_marker(self):
        class Client:
            def __init__(self):
                self.images = []
                self.texts = []

            def send_private_image(self, user_id, uri):
                self.images.append((user_id, uri))

            def send_private_msg(self, user_id, text, **kwargs):
                self.texts.append((user_id, text, kwargs))

        with tempfile.TemporaryDirectory() as tmp:
            bank = Path(tmp)
            (bank / "teasing_01.gif").write_bytes(b"GIF89a")
            client = Client()
            handler = qq_handler.QQHandler(
                {"shard": "Ivy", "sticker_enabled": True},
                client,
            )
            handler.stickers = qq_stickers.QQStickerPolicy(
                bank_root=bank,
                chooser=lambda items: items[0],
            )
            plan = qq_handler._QQReplyPlan(
                text="才没有。",
                wants_voice=False,
                sticker_intent="teasing",
                sticker_only=True,
                poke_requested=False,
                poke_only=False,
                finalize=lambda _delivered: None,
            )
            result = handler._deliver_plan(
                _event(124, kind="private", user_id=7),
                plan,
                target_id=7,
                is_group=False,
                user_text="你是不是害羞了",
            )

        self.assertEqual(result[0], "sticker-only")
        self.assertEqual(result[3], "（发送了表情包：teasing）")
        self.assertEqual(client.texts, [])
        self.assertEqual(len(client.images), 1)

    def test_sticker_only_falls_back_to_text_when_sticker_is_unavailable(self):
        class Client:
            def __init__(self):
                self.texts = []

            def send_private_msg(self, user_id, text, **kwargs):
                self.texts.append((user_id, text, kwargs))

        client = Client()
        handler = qq_handler.QQHandler(
            {"shard": "Ivy", "sticker_enabled": False},
            client,
        )
        plan = qq_handler._QQReplyPlan(
            text="才没有。",
            wants_voice=False,
            sticker_intent="teasing",
            sticker_only=True,
            poke_requested=False,
            poke_only=False,
            finalize=lambda _delivered: None,
        )
        result = handler._deliver_plan(
            _event(125, kind="private", user_id=7),
            plan,
            target_id=7,
            is_group=False,
            user_text="你是不是害羞了",
        )

        self.assertEqual(result[0], "text")
        self.assertEqual(result[3], "才没有。")
        self.assertEqual(client.texts[0][1], "才没有。")

    def test_poke_only_sends_no_text_and_returns_truthful_memory_marker(self):
        class Client:
            def __init__(self):
                self.texts = []

            def send_private_msg(self, user_id, text, **kwargs):
                self.texts.append((user_id, text, kwargs))

        class Pokes:
            def try_outbound(self, _event, *, requested):
                return requested

        client = Client()
        handler = qq_handler.QQHandler(
            {"shard": "Ivy", "poke_enabled": False},
            client,
        )
        handler.pokes = Pokes()
        plan = qq_handler._QQReplyPlan(
            text="干嘛？",
            wants_voice=False,
            sticker_intent="",
            sticker_only=False,
            poke_requested=True,
            poke_only=True,
            finalize=lambda _delivered: None,
        )
        result = handler._deliver_plan(
            _event(126, kind="private", user_id=7),
            plan,
            target_id=7,
            is_group=False,
            user_text="戳一下",
        )

        self.assertEqual(result[0], "poke-only")
        self.assertEqual(result[3], "（戳了对方一下）")
        self.assertEqual(client.texts, [])

    def test_poke_only_failure_falls_back_to_short_text(self):
        class Client:
            def __init__(self):
                self.texts = []

            def send_private_msg(self, user_id, text, **kwargs):
                self.texts.append((user_id, text, kwargs))

        class Pokes:
            def try_outbound(self, _event, *, requested):
                return False

        client = Client()
        handler = qq_handler.QQHandler(
            {"shard": "Ivy", "poke_enabled": False},
            client,
        )
        handler.pokes = Pokes()
        plan = qq_handler._QQReplyPlan(
            text="你怎么又来戳我了呀真是的",
            wants_voice=False,
            sticker_intent="",
            sticker_only=False,
            poke_requested=True,
            poke_only=True,
            finalize=lambda _delivered: None,
        )
        result = handler._deliver_plan(
            _event(127, kind="private", user_id=7),
            plan,
            target_id=7,
            is_group=False,
            user_text="戳一下",
        )

        self.assertEqual(result[0], "text")
        self.assertEqual(result[3], "你怎么又来戳我了呀真")
        self.assertEqual(client.texts[0][1], "你怎么又来戳我了呀真")

    def test_normal_text_can_be_followed_by_one_poke(self):
        class Client:
            def __init__(self):
                self.texts = []

            def send_private_msg(self, user_id, text, **kwargs):
                self.texts.append((user_id, text, kwargs))

        class Pokes:
            def try_outbound(self, _event, *, requested):
                return requested

        client = Client()
        handler = qq_handler.QQHandler(
            {"shard": "Ivy", "poke_enabled": False},
            client,
        )
        handler.pokes = Pokes()
        plan = qq_handler._QQReplyPlan(
            text="快去睡觉。",
            wants_voice=False,
            sticker_intent="",
            sticker_only=False,
            poke_requested=True,
            poke_only=False,
            finalize=lambda _delivered: None,
        )
        result = handler._deliver_plan(
            _event(128, kind="private", user_id=7),
            plan,
            target_id=7,
            is_group=False,
            user_text="再玩一会",
        )

        self.assertEqual(result[0], "text+poke")
        self.assertIn("（随后戳了对方一下）", result[3])
        self.assertEqual(client.texts[0][1], "快去睡觉。")

    def test_notice_events_are_dispatched_only_to_poke_controller(self):
        class Pokes:
            def __init__(self):
                self.events = []

            def handle_notice(self, event):
                self.events.append(event)

        handler = qq_handler.QQHandler(
            {"shard": "Ivy", "poke_enabled": False},
            object(),
        )
        handler.pokes = Pokes()
        event = {
            "post_type": "notice",
            "notice_type": "notify",
            "sub_type": "poke",
        }
        handler.handle_event(event)
        self.assertEqual(handler.pokes.events, [event])

    def test_handler_sends_sticker_after_text_and_suppresses_it_after_voice(self):
        class Client:
            def __init__(self):
                self.images = []

            def send_private_image(self, user_id, uri):
                self.images.append((user_id, uri))

        with tempfile.TemporaryDirectory() as tmp:
            bank = Path(tmp)
            (bank / "teasing_01.gif").write_bytes(b"GIF89a")
            client = Client()
            handler = qq_handler.QQHandler(
                {"shard": "Ivy", "sticker_enabled": True},
                client,
            )
            handler.stickers = qq_stickers.QQStickerPolicy(
                bank_root=bank,
                chooser=lambda items: items[0],
            )

            voice_event = _event(122, kind="private", user_id=7)
            self.assertIsNone(handler._try_send_sticker(
                voice_event, "teasing", sent_as="voice",
            ))
            self.assertEqual(client.images, [])

            text_event = _event(123, kind="private", user_id=7)
            sent = handler._try_send_sticker(
                text_event, "teasing", sent_as="text",
            )
            self.assertEqual(sent, "teasing_01.gif")
            self.assertEqual(client.images[0][0], 7)
            self.assertTrue(client.images[0][1].startswith("file:///"))

    def test_handler_never_attempts_native_reaction_in_private_dm(self):
        class Client:
            def __init__(self):
                self.reactions = []

            def set_msg_emoji_like(self, message_id, emoji_id):
                self.reactions.append((message_id, emoji_id))

        client = Client()
        handler = qq_handler.QQHandler(
            {
                "shard": "Ivy",
                "reaction_enabled": True,
                "reaction_chance": 1.0,
            },
            client,
        )
        reacted = handler._try_react(
            _event(123, kind="private"),
            "哈哈哈哈笑死我了",
        )
        self.assertIsNone(reacted)
        self.assertEqual(client.reactions, [])

    def test_handler_can_attempt_native_reaction_in_group(self):
        class Client:
            def __init__(self):
                self.reactions = []

            def set_msg_emoji_like(self, message_id, emoji_id):
                self.reactions.append((message_id, emoji_id))

        client = Client()
        handler = qq_handler.QQHandler(
            {
                "shard": "Ivy",
                "reaction_enabled": True,
                "reaction_chance": 1.0,
            },
            client,
        )
        reacted = handler._try_react(
            _event(123, kind="group", group_id=99),
            "哈哈哈哈笑死我了",
        )
        self.assertEqual(reacted, qq_reactions.REACTION_EMOJI_IDS["joy"])
        self.assertEqual(client.reactions, [(123, reacted)])

    def test_quote_segment_and_reaction_action_shapes(self):
        client = OneBotClient("http://example.invalid")
        calls = []
        client._action = lambda action, params: calls.append((action, params)) or {}

        client.send_group_msg(99, "收到", reply_to_message_id=123)
        client.set_msg_emoji_like(123, "128514")

        self.assertEqual(calls[0], (
            "send_group_msg",
            {
                "group_id": 99,
                "message": [
                    {"type": "reply", "data": {"id": "123"}},
                    {"type": "text", "data": {"text": "收到"}},
                ],
            },
        ))
        self.assertEqual(calls[1], (
            "set_msg_emoji_like",
            {"message_id": "123", "emoji_id": "128514", "set": True},
        ))

    def test_image_segment_and_private_send_shape(self):
        client = OneBotClient("http://example.invalid")
        calls = []
        client._action = lambda action, params: calls.append((action, params)) or {}

        client.send_private_image(7, "file:///C:/stickers/teasing_01.gif")

        self.assertEqual(calls, [(
            "send_private_msg",
            {
                "user_id": 7,
                "message": [{
                    "type": "image",
                    "data": {"file": "file:///C:/stickers/teasing_01.gif"},
                }],
            },
        )])

    def test_handler_quotes_text_but_not_voice_in_v1(self):
        class Client:
            def __init__(self):
                self.sent = []

            def send_private_msg(self, user_id, text, **kwargs):
                self.sent.append((user_id, text, kwargs))

        client = Client()
        sent_as = qq_handler._send_reply(
            client, "1", "收到",
            wants_voice=False, is_group=False, cfg={},
            reply_to_message_id=123,
        )
        self.assertEqual(sent_as, "text+quote")
        self.assertEqual(client.sent[0][2], {"reply_to_message_id": 123})


if __name__ == "__main__":
    unittest.main()
