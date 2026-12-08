"""QQ event inbox route tests — authenticated and no real NapCat."""

import unittest
from unittest import mock

from flask import Flask

from core.im.qq_event_store import EventConflict
from webui_public.routes import qq_events


EVENT = {
    "id": "a" * 24,
    "kind": "friend_request",
    "sub_type": "friend",
    "flag": "must-never-reach-browser",
    "user_id": "123456",
    "group_id": "",
    "comment": "hello",
    "event_time": 1,
    "created_at": "2026-07-19T22:00:00+08:00",
    "updated_at": "2026-07-19T22:00:00+08:00",
    "status": "pending",
    "decision": "",
    "error": "",
}


class FakeInbox:
    def __init__(self, event=None):
        self.event = dict(event or EVENT)
        self.decisions = []

    def list_events(self):
        return [dict(self.event)]

    def decide(self, event_id, decision):
        self.decisions.append((event_id, decision))
        result = dict(self.event)
        result["status"] = "accepted" if decision == "accept" else "rejected"
        result["decision"] = decision
        return result


class QQEventRouteTest(unittest.TestCase):
    def setUp(self):
        app = Flask(__name__)
        app.secret_key = "test"
        app.register_blueprint(qq_events.bp)
        self.client = app.test_client()

    def _login(self):
        with self.client.session_transaction() as sess:
            sess["authenticated"] = True

    def test_api_requires_authentication(self):
        response = self.client.get("/api/qq/events")
        self.assertEqual(response.status_code, 401)

    def test_list_hides_request_flag(self):
        self._login()
        inbox = FakeInbox()
        with (
            mock.patch.object(qq_events, "load_qq_config", return_value={"event_inbox_enabled": True}),
            mock.patch.object(qq_events, "QQEventInbox", return_value=inbox),
        ):
            response = self.client.get("/api/qq/events")
        self.assertEqual(response.status_code, 200)
        body = response.get_json()
        self.assertEqual(body["pending"], 1)
        self.assertNotIn("flag", body["events"][0])

    def test_accept_decision_calls_inbox(self):
        self._login()
        inbox = FakeInbox()
        with (
            mock.patch.object(qq_events, "load_qq_config", return_value={"event_inbox_enabled": True}),
            mock.patch.object(qq_events, "QQEventInbox", return_value=inbox),
        ):
            response = self.client.post(
                f"/api/qq/events/{EVENT['id']}/decision",
                json={"decision": "accept"},
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(inbox.decisions, [(EVENT["id"], "accept")])

    def test_duplicate_decision_returns_conflict(self):
        self._login()
        inbox = FakeInbox()
        conflict_event = dict(EVENT, status="accepted", decision="accept")
        inbox.decide = mock.Mock(side_effect=EventConflict(conflict_event))
        with (
            mock.patch.object(qq_events, "load_qq_config", return_value={"event_inbox_enabled": True}),
            mock.patch.object(qq_events, "QQEventInbox", return_value=inbox),
        ):
            response = self.client.post(
                f"/api/qq/events/{EVENT['id']}/decision",
                json={"decision": "reject"},
            )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.get_json()["event"]["status"], "accepted")


if __name__ == "__main__":
    unittest.main()
