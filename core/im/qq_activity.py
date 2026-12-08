"""Ephemeral QQ arrival tracking used to make quote replies situational."""

from __future__ import annotations

from collections import OrderedDict, deque
import threading
import time

from core.im.qq_policy import qq_id_str


_SEQ_FIELD = "_amber_qq_arrival_seq"


def conversation_key(event: dict) -> str:
    msg_type = event.get("message_type")
    if msg_type == "group":
        target = qq_id_str(event.get("group_id"))
        return f"group:{target}" if target else ""
    if msg_type == "private":
        target = qq_id_str(event.get("user_id"))
        return f"private:{target}" if target else ""
    return ""


def has_reply_segment(message) -> bool:
    return isinstance(message, list) and any(
        isinstance(seg, dict) and seg.get("type") == "reply"
        for seg in message
    )


class QQActivityTracker:
    """Track recent arrivals without persisting message content or account state."""

    def __init__(self, *, clock=time.monotonic, max_conversations: int = 256):
        self._clock = clock
        self._max_conversations = max(1, int(max_conversations))
        self._next_seq = 0
        self._events: OrderedDict[str, deque[tuple[float, int, str]]] = OrderedDict()
        self._lock = threading.Lock()

    def observe(self, event: dict) -> int | None:
        if not isinstance(event, dict) or event.get("post_type") != "message":
            return None
        sender_info = event.get("sender") or {}
        if sender_info.get("role") == "self":
            return None
        if (
            qq_id_str(event.get("self_id"))
            and qq_id_str(event.get("self_id")) == qq_id_str(event.get("user_id"))
        ):
            return None
        key = conversation_key(event)
        if not key:
            return None
        existing = event.get(_SEQ_FIELD)
        if isinstance(existing, int):
            return existing

        sender = qq_id_str(event.get("user_id"))
        with self._lock:
            self._next_seq += 1
            seq = self._next_seq
            recent = self._events.setdefault(key, deque(maxlen=50))
            recent.append((self._clock(), seq, sender))
            self._events.move_to_end(key)
            while len(self._events) > self._max_conversations:
                self._events.popitem(last=False)
        event[_SEQ_FIELD] = seq
        return seq

    def should_quote(self, event: dict, *, busy_window_seconds: float = 20.0) -> bool:
        key = conversation_key(event)
        seq = event.get(_SEQ_FIELD)
        if not key or not isinstance(seq, int):
            return False
        if has_reply_segment(event.get("message")):
            return True

        now = self._clock()
        with self._lock:
            recent = list(self._events.get(key, ()))
        newer_arrived = any(item_seq > seq for _, item_seq, _ in recent)
        if newer_arrived:
            return True
        if event.get("message_type") != "group":
            return False

        active = [
            (item_seq, sender)
            for seen_at, item_seq, sender in recent
            if now - seen_at <= busy_window_seconds
        ]
        return len(active) >= 3 and len({sender for _, sender in active if sender}) >= 2
