"""Atomic, bounded persistence for the QQ request approval inbox."""

from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_EVENTS_PATH = _PROJECT_ROOT / "shared_state" / "qq_events.json"

MAX_EVENTS = 200
REQUEST_TTL_SECONDS = 7 * 24 * 60 * 60
PROCESSING_STALE_SECONDS = 5 * 60
_STORE_LOCK = threading.RLock()


class EventNotFound(KeyError):
    pass


class EventConflict(RuntimeError):
    def __init__(self, event: dict):
        self.event = dict(event)
        super().__init__(f"event is already {event.get('status', 'unknown')}")


def _now_iso(now: float) -> str:
    return datetime.fromtimestamp(now, timezone.utc).astimezone().isoformat(
        timespec="seconds",
    )


class QQEventStore:
    """Small JSON ledger with compare-and-transition semantics."""

    def __init__(self, path: str | Path = DEFAULT_EVENTS_PATH,
                 *, max_events: int = MAX_EVENTS):
        self.path = Path(path)
        self.max_events = max(10, int(max_events))

    def _read_unlocked(self) -> list[dict]:
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                payload = json.load(f)
            events = payload.get("events", []) if isinstance(payload, dict) else []
            return [dict(e) for e in events if isinstance(e, dict)]
        except FileNotFoundError:
            return []
        except Exception as e:
            print(f"[QQ events] store unreadable; using empty inbox: {e}", flush=True)
            return []

    def _write_unlocked(self, events: list[dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = self.path.with_suffix(self.path.suffix + ".tmp")
        with open(temp_path, "w", encoding="utf-8") as f:
            json.dump(
                {"version": 1, "events": events[-self.max_events:]},
                f, ensure_ascii=False, indent=2,
            )
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp_path, self.path)

    @staticmethod
    def _refresh_lifecycle(events: list[dict], now: float) -> bool:
        changed = False
        stamp = _now_iso(now)
        for event in events:
            status = event.get("status")
            received_at = float(event.get("received_at") or now)
            if status == "pending" and now - received_at > REQUEST_TTL_SECONDS:
                event.update({
                    "status": "expired",
                    "updated_at": stamp,
                    "error": "request expired locally before a decision",
                })
                changed = True
            elif status == "processing":
                started = float(event.get("processing_started_at") or received_at)
                if now - started > PROCESSING_STALE_SECONDS:
                    event.update({
                        "status": "failed",
                        "updated_at": stamp,
                        "error": "approval was interrupted; request was not retried",
                    })
                    changed = True
        return changed

    def upsert(self, event: dict) -> tuple[dict, bool]:
        """Insert once by stable event id; duplicate WS deliveries are harmless."""
        event_id = str(event.get("id") or "")
        if not event_id:
            raise ValueError("event id is required")
        with _STORE_LOCK:
            events = self._read_unlocked()
            for existing in events:
                if existing.get("id") == event_id:
                    return dict(existing), False
            events.append(dict(event))
            self._write_unlocked(events)
            return dict(event), True

    def list_events(self, *, status: str | None = None) -> list[dict]:
        with _STORE_LOCK:
            events = self._read_unlocked()
            if self._refresh_lifecycle(events, time.time()):
                self._write_unlocked(events)
            if status:
                events = [e for e in events if e.get("status") == status]
            events.sort(key=lambda e: float(e.get("received_at") or 0), reverse=True)
            return [dict(e) for e in events]

    def get(self, event_id: str) -> dict:
        with _STORE_LOCK:
            events = self._read_unlocked()
            if self._refresh_lifecycle(events, time.time()):
                self._write_unlocked(events)
            for event in events:
                if event.get("id") == event_id:
                    return dict(event)
        raise EventNotFound(event_id)

    def claim(self, event_id: str, decision: str) -> dict:
        """Atomically move pending → processing, preventing duplicate actions."""
        if decision not in {"accept", "reject"}:
            raise ValueError("decision must be accept or reject")
        now = time.time()
        with _STORE_LOCK:
            events = self._read_unlocked()
            self._refresh_lifecycle(events, now)
            for event in events:
                if event.get("id") != event_id:
                    continue
                if event.get("status") != "pending":
                    self._write_unlocked(events)
                    raise EventConflict(event)
                event.update({
                    "status": "processing",
                    "decision": decision,
                    "processing_started_at": now,
                    "updated_at": _now_iso(now),
                    "error": "",
                })
                self._write_unlocked(events)
                return dict(event)
        raise EventNotFound(event_id)

    def complete(self, event_id: str, *, status: str, error: str = "") -> dict:
        if status not in {"accepted", "rejected", "failed"}:
            raise ValueError("invalid terminal status")
        now = time.time()
        with _STORE_LOCK:
            events = self._read_unlocked()
            for event in events:
                if event.get("id") != event_id:
                    continue
                if event.get("status") != "processing":
                    raise EventConflict(event)
                event.update({
                    "status": status,
                    "updated_at": _now_iso(now),
                    "error": str(error or "")[:1000],
                })
                event.pop("processing_started_at", None)
                self._write_unlocked(events)
                return dict(event)
        raise EventNotFound(event_id)


DEFAULT_STORE = QQEventStore()
