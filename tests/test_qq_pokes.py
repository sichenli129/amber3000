"""Owner-private QQ poke policy/controller tests — no NapCat or real LLM."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest

from core.im import qq_pokes
from core.im.onebot_client import OneBotClient


def _sequence(*values):
    iterator = iter(values)
    return lambda: next(iterator)


def _poke_event(*, owner=7, bot=8, group_id=None):
    event = {
        "post_type": "notice",
        "notice_type": "notify",
        "sub_type": "poke",
        "user_id": owner,
        "target_id": bot,
    }
    if group_id is not None:
        event["group_id"] = group_id
    return event


class _Client:
    def __init__(self):
        self.pokes = []
        self.texts = []
        self.images = []

    def send_poke(self, user_id, *, group_id=None):
        self.pokes.append((str(user_id), group_id))

    def send_private_msg(self, user_id, text):
        self.texts.append((str(user_id), text))

    def send_private_image(self, user_id, uri):
        self.images.append((str(user_id), uri))


class _Session:
    def __init__(self, last_activity):
        self.last_activity = last_activity

    def get_last_activity_at(self):
        return self.last_activity


class PokeContractTest(unittest.TestCase):
    def test_owner_private_notice_contract(self):
        event = _poke_event()
        self.assertTrue(qq_pokes.is_owner_private_poke(
            event, bot_qq="8", owner_qq="7",
        ))
        self.assertFalse(qq_pokes.is_owner_private_poke(
            _poke_event(group_id=99), bot_qq="8", owner_qq="7",
        ))
        self.assertFalse(qq_pokes.is_owner_private_poke(
            event, bot_qq="8", owner_qq="9",
        ))

    def test_onebot_send_poke_shape(self):
        client = OneBotClient("http://example.invalid")
        calls = []
        client._action = lambda action, params: calls.append((action, params)) or {}

        client.send_poke(7)
        client.send_poke(7, group_id=99)

        self.assertEqual(calls, [
            ("send_poke", {"user_id": 7}),
            ("send_poke", {"user_id": 7, "group_id": 99}),
        ])

    def test_prompt_never_allows_model_chosen_account(self):
        instruction = qq_pokes.prompt_instruction()
        self.assertIn("[QQ_POKE]", instruction)
        self.assertIn("[QQ_POKE_ONLY]", instruction)
        self.assertIn("不能指定账号", instruction)


class PokePolicyTest(unittest.TestCase):
    def test_outbound_has_no_streak_and_max_two_in_ten(self):
        policy = qq_pokes.QQPokePolicy(outbound_max_per_10=2)
        requested = [True, True, False, True] + [False] * 6
        results = [
            policy.choose_outbound("private:7", item)
            for item in requested
        ]
        self.assertEqual(results[:4], [True, False, False, True])
        self.assertEqual(sum(results), 2)
        self.assertFalse(policy.choose_outbound("private:7", True))

    def test_incoming_cooldown(self):
        policy = qq_pokes.QQPokePolicy(
            incoming_cooldown_seconds=15,
            monotonic=_sequence(100.0, 110.0, 116.0),
        )
        self.assertTrue(policy.allow_incoming("private:7"))
        self.assertFalse(policy.allow_incoming("private:7"))
        self.assertTrue(policy.allow_incoming("private:7"))

    def test_idle_two_percent_roll_and_one_action_per_episode(self):
        now = datetime(2026, 7, 26, 12, tzinfo=timezone.utc)
        first_anchor = now - timedelta(hours=5)
        second_anchor = now - timedelta(hours=4, minutes=30)
        policy = qq_pokes.QQPokePolicy(
            idle_chance_per_minute=0.02,
            idle_poke_chance=0.70,
            random_value=_sequence(0.01, 0.69, 0.01, 0.80),
        )

        self.assertEqual(
            policy.idle_action(last_activity=first_anchor, now=now),
            "poke",
        )
        self.assertIsNone(policy.idle_action(last_activity=first_anchor, now=now))
        self.assertEqual(
            policy.idle_action(last_activity=second_anchor, now=now),
            "sticker",
        )

    def test_idle_does_not_roll_before_four_hours(self):
        now = datetime(2026, 7, 26, 12, tzinfo=timezone.utc)
        policy = qq_pokes.QQPokePolicy(
            random_value=lambda: self.fail("random gate should not run"),
        )
        self.assertIsNone(policy.idle_action(
            last_activity=now - timedelta(hours=3, minutes=59),
            now=now,
        ))


class PokeControllerTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.bank = Path(self.temp.name)
        (self.bank / "teasing_01.gif").write_bytes(b"GIF89a")
        self.now = datetime(2026, 7, 26, 12, tzinfo=timezone.utc)
        self.session = _Session(self.now - timedelta(hours=5))
        self.client = _Client()

    def tearDown(self):
        self.temp.cleanup()

    def _controller(self, *, random_value, text="干嘛？", sticker="teasing",
                    config=None):
        cfg = {
            "shard": "Ivy",
            "owner_qq": "7",
            "bot_qq": "8",
            "poke_enabled": True,
            "sticker_enabled": True,
            "poke_incoming_cooldown_seconds": 0,
            **(config or {}),
        }
        return qq_pokes.QQPokeController(
            config=cfg,
            client=self.client,
            session_getter=lambda _shard: self.session,
            session_lock=__import__("threading").Lock(),
            bank_root=self.bank,
            random_value=random_value,
            now=lambda: self.now,
            sticker_selector=lambda _context, _intents: sticker,
            text_selector=lambda _context: text,
        )

    def test_incoming_poke_prefers_selected_sticker(self):
        controller = self._controller(random_value=lambda: 0.10)
        self.assertEqual(controller.handle_notice(_poke_event()), "sticker")
        self.assertEqual(len(self.client.images), 1)
        self.assertEqual(self.client.texts, [])

    def test_consecutive_incoming_sticker_modes_preserve_policy_probability(self):
        controller = self._controller(random_value=lambda: 0.10)
        self.assertEqual(controller.handle_notice(_poke_event()), "sticker")
        self.assertEqual(controller.handle_notice(_poke_event()), "sticker")
        self.assertEqual(len(self.client.images), 2)

    def test_incoming_text_is_hard_limited_to_ten_characters(self):
        controller = self._controller(
            random_value=lambda: 0.90,
            text="你怎么又来戳我了呀真是的",
        )
        self.assertEqual(controller.handle_notice(_poke_event()), "text")
        self.assertEqual(self.client.texts[0][1], "你怎么又来戳我了呀真")

    def test_idle_sticker_branch_uses_llm_selected_intent(self):
        controller = self._controller(
            random_value=_sequence(0.01, 0.90, 0.0),
        )
        self.assertEqual(controller.run_idle_tick(now=self.now), "sticker")
        self.assertEqual(len(self.client.images), 1)
        self.assertEqual(self.client.pokes, [])

    def test_idle_sticker_failure_falls_back_to_poke(self):
        controller = self._controller(
            random_value=_sequence(0.01, 0.90),
            sticker="not_in_bank",
            config={"sticker_enabled": False},
        )
        self.assertEqual(controller.run_idle_tick(now=self.now), "poke")
        self.assertEqual(self.client.pokes, [("7", None)])

    def test_empty_sticker_bank_never_sends_directory_as_image(self):
        (self.bank / "teasing_01.gif").unlink()
        controller = self._controller(random_value=lambda: 0.0)
        self.assertIsNone(controller._send_sticker(context="test"))
        self.assertEqual(self.client.images, [])

    def test_owner_message_arrival_resets_idle_before_reply_generation(self):
        controller = self._controller(random_value=lambda: 0.0)
        controller.observe_owner_message({
            "post_type": "message",
            "message_type": "private",
            "user_id": 7,
        })
        self.assertEqual(controller._effective_last_activity(), self.now)
        self.assertIsNone(controller.run_idle_tick(now=self.now))

    def test_outbound_never_targets_non_owner(self):
        controller = self._controller(random_value=lambda: 0.0)
        owner_event = {"message_type": "private", "user_id": 7}
        other_event = {"message_type": "private", "user_id": 9}
        self.assertTrue(controller.try_outbound(owner_event, requested=True))
        self.assertFalse(controller.try_outbound(other_event, requested=True))
        self.assertEqual(self.client.pokes, [("7", None)])


if __name__ == "__main__":
    unittest.main()
