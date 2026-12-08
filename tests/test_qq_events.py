"""QQ request inbox tests — no network, Flask, LLM, or real runtime state."""

import tempfile
import time
import unittest
from pathlib import Path

from core.im.onebot_client import OneBotClient
from core.im.qq_event_parser import (
    FRIEND_REQUEST,
    GROUP_INVITATION,
    GROUP_JOIN_REQUEST,
    parse_request_event,
)
from core.im.qq_event_service import EventActionFailed, QQEventInbox
from core.im.qq_event_store import (
    EventConflict,
    QQEventStore,
    REQUEST_TTL_SECONDS,
)


def _raw_friend(flag="friend-flag"):
    return {
        "post_type": "request",
        "request_type": "friend",
        "user_id": 123456,
        "comment": "我是同学",
        "flag": flag,
        "time": 1_700_000_000,
    }


def _raw_group(sub_type, flag="group-flag"):
    return {
        "post_type": "request",
        "request_type": "group",
        "sub_type": sub_type,
        "user_id": 234567,
        "group_id": 345678,
        "comment": "验证信息",
        "flag": flag,
    }


class ParserTest(unittest.TestCase):
    def test_friend_request(self):
        event = parse_request_event(_raw_friend(), received_at=1000)
        self.assertEqual(event["kind"], FRIEND_REQUEST)
        self.assertEqual(event["user_id"], "123456")
        self.assertEqual(event["status"], "pending")

    def test_group_invitation(self):
        event = parse_request_event(_raw_group("invite"), received_at=1000)
        self.assertEqual(event["kind"], GROUP_INVITATION)
        self.assertEqual(event["group_id"], "345678")

    def test_group_join_request(self):
        event = parse_request_event(_raw_group("add"), received_at=1000)
        self.assertEqual(event["kind"], GROUP_JOIN_REQUEST)

    def test_unknown_or_incomplete_event_is_ignored(self):
        self.assertIsNone(parse_request_event({"post_type": "notice"}))
        self.assertIsNone(parse_request_event({
            "post_type": "request", "request_type": "friend", "user_id": 1,
        }))

    def test_stable_id_deduplicates_same_request(self):
        first = parse_request_event(_raw_friend(), received_at=1000)
        second = parse_request_event(_raw_friend(), received_at=2000)
        self.assertEqual(first["id"], second["id"])


class OneBotRequestActionTest(unittest.TestCase):
    def test_documented_request_payload_shapes(self):
        client = OneBotClient("http://example.invalid")
        calls = []
        client._action = lambda action, params: calls.append((action, params)) or {}

        client.set_friend_add_request("friend-flag", approve=True, remark="同学")
        client.set_group_add_request("group-flag", approve=False, reason="不通过")

        self.assertEqual(calls[0], (
            "set_friend_add_request",
            {"flag": "friend-flag", "approve": True, "remark": "同学"},
        ))
        self.assertEqual(calls[1], (
            "set_group_add_request",
            {"flag": "group-flag", "approve": False, "reason": "不通过"},
        ))

    def test_global_friend_cache_invalidation_reaches_listener_instance(self):
        class FriendClient(OneBotClient):
            def __init__(self):
                super().__init__("http://example.invalid")
                self.fetches = 0

            def _action(self, action, params=None):
                self.fetches += 1
                return [{"user_id": 123456}]

        listener_client = FriendClient()
        listener_client.get_friend_ids()
        listener_client.get_friend_ids()
        self.assertEqual(listener_client.fetches, 1)

        OneBotClient.invalidate_all_friend_caches()
        listener_client.get_friend_ids()
        self.assertEqual(listener_client.fetches, 2)


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = QQEventStore(Path(self.temp.name) / "events.json")

    def tearDown(self):
        self.temp.cleanup()

    def test_upsert_is_idempotent(self):
        event = parse_request_event(_raw_friend(), received_at=time.time())
        _, first_new = self.store.upsert(event)
        _, second_new = self.store.upsert(event)
        self.assertTrue(first_new)
        self.assertFalse(second_new)
        self.assertEqual(len(self.store.list_events()), 1)

    def test_claim_prevents_duplicate_decisions(self):
        event = parse_request_event(_raw_friend(), received_at=time.time())
        self.store.upsert(event)
        claimed = self.store.claim(event["id"], "accept")
        self.assertEqual(claimed["status"], "processing")
        with self.assertRaises(EventConflict):
            self.store.claim(event["id"], "reject")

    def test_complete_records_terminal_status(self):
        event = parse_request_event(_raw_friend(), received_at=time.time())
        self.store.upsert(event)
        self.store.claim(event["id"], "reject")
        done = self.store.complete(event["id"], status="rejected")
        self.assertEqual(done["status"], "rejected")

    def test_old_pending_request_expires(self):
        old = time.time() - REQUEST_TTL_SECONDS - 1
        event = parse_request_event(_raw_friend(), received_at=old)
        self.store.upsert(event)
        refreshed = self.store.get(event["id"])
        self.assertEqual(refreshed["status"], "expired")


class FakeClient:
    def __init__(self, *, fail=False):
        self.fail = fail
        self.calls = []

    def set_friend_add_request(self, flag, *, approve, remark=""):
        if self.fail:
            raise RuntimeError("NapCat offline")
        self.calls.append(("friend", flag, approve, remark))

    def set_group_add_request(self, flag, *, approve, reason=""):
        if self.fail:
            raise RuntimeError("NapCat offline")
        self.calls.append(("group", flag, approve, reason))


class ServiceTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = QQEventStore(Path(self.temp.name) / "events.json")
        self.client = FakeClient()
        self.config = {
            "event_inbox_enabled": True,
            "http_url": "http://127.0.0.1:3000",
            "http_token": "",
        }
        self.inbox = QQEventInbox(
            config=self.config,
            store=self.store,
            client_factory=lambda _cfg: self.client,
        )

    def tearDown(self):
        self.temp.cleanup()

    def test_ingest_and_accept_friend(self):
        event, is_new = self.inbox.ingest(_raw_friend())
        self.assertTrue(is_new)
        done = self.inbox.decide(event["id"], "accept")
        self.assertEqual(done["status"], "accepted")
        self.assertEqual(self.client.calls[0][:3], ("friend", "friend-flag", True))

    def test_reject_group_invitation_uses_request_flag(self):
        event, _ = self.inbox.ingest(_raw_group("invite"))
        done = self.inbox.decide(event["id"], "reject")
        self.assertEqual(done["status"], "rejected")
        self.assertEqual(
            self.client.calls[0][:3],
            ("group", "group-flag", False),
        )

    def test_action_failure_is_persisted(self):
        failing = FakeClient(fail=True)
        inbox = QQEventInbox(
            config=self.config,
            store=self.store,
            client_factory=lambda _cfg: failing,
        )
        event, _ = inbox.ingest(_raw_friend())
        with self.assertRaises(EventActionFailed):
            inbox.decide(event["id"], "accept")
        self.assertEqual(self.store.get(event["id"])["status"], "failed")


if __name__ == "__main__":
    unittest.main()
