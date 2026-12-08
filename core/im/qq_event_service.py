"""Quarantined orchestration for the QQ request approval inbox."""

from __future__ import annotations

from core.im.onebot_client import OneBotClient
from core.im.qq_config import load_qq_config
from core.im.qq_event_actions import perform_decision
from core.im.qq_event_parser import parse_request_event
from core.im.qq_event_store import DEFAULT_STORE, QQEventStore


class EventInboxDisabled(RuntimeError):
    pass


class EventActionFailed(RuntimeError):
    def __init__(self, event: dict):
        self.event = dict(event)
        super().__init__(event.get("error") or "QQ request action failed")


def _default_client_factory(cfg: dict) -> OneBotClient:
    return OneBotClient(cfg["http_url"], cfg["http_token"])


class QQEventInbox:
    """Ingest events and execute explicit owner decisions; no LLM involved."""

    def __init__(self, *, config: dict | None = None,
                 store: QQEventStore = DEFAULT_STORE, client_factory=None):
        self.config = config
        self.store = store
        self.client_factory = client_factory or _default_client_factory

    def _config(self) -> dict:
        cfg = self.config if self.config is not None else load_qq_config()
        if not cfg or not cfg.get("event_inbox_enabled", True):
            raise EventInboxDisabled("QQ event inbox is disabled")
        return cfg

    def ingest(self, raw_event: dict) -> tuple[dict | None, bool]:
        """Normalize and persist a request. Unsupported events are ignored."""
        self._config()
        event = parse_request_event(raw_event)
        if event is None:
            return None, False
        saved, is_new = self.store.upsert(event)
        if is_new:
            print(
                f"[QQ events] pending {saved['kind']} "
                f"from {saved['user_id']} group={saved.get('group_id') or '-'}",
                flush=True,
            )
        return saved, is_new

    def list_events(self, *, status: str | None = None) -> list[dict]:
        self._config()
        return self.store.list_events(status=status)

    def decide(self, event_id: str, decision: str) -> dict:
        """Claim once, call NapCat, then persist the terminal result."""
        cfg = self._config()
        event = self.store.claim(event_id, decision)
        try:
            client = self.client_factory(cfg)
            perform_decision(client, event, approve=(decision == "accept"))
        except Exception as e:
            failed = self.store.complete(
                event_id, status="failed",
                error=f"{type(e).__name__}: {e}",
            )
            raise EventActionFailed(failed) from e

        status = "accepted" if decision == "accept" else "rejected"
        return self.store.complete(event_id, status=status)
