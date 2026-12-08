"""NapCat side effects for already-approved QQ request inbox decisions."""

from __future__ import annotations

from core.im.onebot_client import OneBotClient
from core.im.qq_event_parser import (
    FRIEND_REQUEST,
    GROUP_INVITATION,
    GROUP_JOIN_REQUEST,
)


def perform_decision(client: OneBotClient, event: dict, *, approve: bool) -> None:
    """Execute exactly one normalized request decision through NapCat."""
    kind = event.get("kind")
    flag = str(event.get("flag") or "").strip()
    if not flag:
        raise ValueError("request flag is missing")

    if kind == FRIEND_REQUEST:
        client.set_friend_add_request(flag, approve=approve)
        if approve:
            # The listener owns a different client instance; invalidate every
            # in-process instance so the new friend can talk immediately.
            OneBotClient.invalidate_all_friend_caches()
        return

    if kind in {GROUP_INVITATION, GROUP_JOIN_REQUEST}:
        client.set_group_add_request(
            flag, approve=approve,
            # Keep rejection neutral; do not expose owner/system details.
            reason="",
        )
        return

    raise ValueError(f"unsupported QQ request kind: {kind!r}")
