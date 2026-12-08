"""Pure normalization for incoming OneBot QQ request events.

Only the three request types explicitly supported by the approval inbox are
accepted here. Unknown notices/requests return ``None`` and cannot accidentally
become actionable.
"""

from __future__ import annotations

import hashlib
import time
from datetime import datetime, timezone

from core.im.qq_policy import qq_id_str

FRIEND_REQUEST = "friend_request"
GROUP_INVITATION = "group_invitation"
GROUP_JOIN_REQUEST = "group_join_request"
SUPPORTED_KINDS = frozenset({
    FRIEND_REQUEST,
    GROUP_INVITATION,
    GROUP_JOIN_REQUEST,
})


def _stable_id(kind: str, flag: str, user_id: str, group_id: str) -> str:
    identity = "\x1f".join((kind, flag, user_id, group_id))
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()[:24]


def parse_request_event(raw: dict, *, received_at: float | None = None) -> dict | None:
    """Return a safe, storage-ready request dict or ``None`` when unsupported."""
    if not isinstance(raw, dict) or raw.get("post_type") != "request":
        return None

    request_type = str(raw.get("request_type") or "").strip().lower()
    sub_type = str(raw.get("sub_type") or "").strip().lower()
    if request_type == "friend":
        kind = FRIEND_REQUEST
        sub_type = "friend"
    elif request_type == "group" and sub_type == "invite":
        kind = GROUP_INVITATION
    elif request_type == "group" and sub_type == "add":
        kind = GROUP_JOIN_REQUEST
    else:
        return None

    flag = str(raw.get("flag") or "").strip()
    user_id = qq_id_str(raw.get("user_id"))
    group_id = qq_id_str(raw.get("group_id"))
    if not flag or not user_id:
        return None
    if kind != FRIEND_REQUEST and not group_id:
        return None

    now = float(time.time() if received_at is None else received_at)
    stamp = datetime.fromtimestamp(now, timezone.utc).astimezone().isoformat(
        timespec="seconds",
    )
    try:
        event_time = int(raw.get("time") or now)
    except (TypeError, ValueError):
        event_time = int(now)

    return {
        "id": _stable_id(kind, flag, user_id, group_id),
        "kind": kind,
        "sub_type": sub_type,
        "flag": flag,
        "user_id": user_id,
        "group_id": group_id,
        "comment": str(raw.get("comment") or "").strip()[:1000],
        "event_time": event_time,
        "received_at": now,
        "created_at": stamp,
        "updated_at": stamp,
        "status": "pending",
        "decision": "",
        "error": "",
    }
