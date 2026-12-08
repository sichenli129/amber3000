"""
core/im/qq_policy.py — who may talk to Ivy on QQ, and when she replies in groups.
"""

from __future__ import annotations


def qq_id_str(value) -> str:
    return str(value).strip() if value is not None else ""


def is_owner(user_id, owner_qq: str) -> bool:
    return qq_id_str(user_id) == qq_id_str(owner_qq)


def is_blacklisted(user_id, blacklist: list) -> bool:
    return qq_id_str(user_id) in {qq_id_str(x) for x in blacklist}


def is_whitelisted(user_id, whitelist: list) -> bool:
    return qq_id_str(user_id) in {qq_id_str(x) for x in whitelist}


def is_super_user(user_id, super_users) -> bool:
    return qq_id_str(user_id) in {qq_id_str(x) for x in (super_users or ())}


def is_super_group(group_id, super_groups) -> bool:
    return qq_id_str(group_id) in {qq_id_str(x) for x in (super_groups or ())}


def is_friend(user_id, friend_ids: set) -> bool:
    return qq_id_str(user_id) in friend_ids


def allow_private_chat(user_id, *, owner_qq: str, friend_ids: set,
                       whitelist: list, blacklist: list,
                       super_users=()) -> tuple[bool, str]:
    """Return (allowed, reason). Owner always wins; blacklist blocks everyone."""
    uid = qq_id_str(user_id)
    if not uid:
        return False, "empty user_id"
    if is_owner(uid, owner_qq):
        return True, "owner"
    if is_blacklisted(uid, blacklist):
        return False, "blacklisted"
    if is_super_user(uid, super_users):
        return True, "super_user"
    if is_whitelisted(uid, whitelist):
        return True, "whitelisted"
    if is_friend(uid, friend_ids):
        return True, "friend"
    return False, "not_friend"


def context_tier(
    user_id,
    *,
    owner_qq: str,
    super_users=(),
    group_id=None,
    super_groups=(),
) -> str:
    """Select prompt authority from trusted server-side event identifiers.

    The owner gets the normal private Ivy path only in a private conversation.
    A group receives privileged memory only when both the group and sender are
    trusted; the owner is an implicit immutable super-user for that group check.
    """
    if group_id is None:
        if is_owner(user_id, owner_qq):
            return "owner"
        return "privileged" if is_super_user(user_id, super_users) else "public"

    trusted_sender = (
        is_owner(user_id, owner_qq) or is_super_user(user_id, super_users)
    )
    if trusted_sender and is_super_group(group_id, super_groups):
        return "privileged"
    return "public"


def message_has_at_bot(message, bot_qq: str) -> bool:
    """True when an array-format segment @-mentions the bot QQ."""
    if not isinstance(message, list):
        return False
    bot = qq_id_str(bot_qq)
    for seg in message:
        if not isinstance(seg, dict):
            continue
        if seg.get("type") != "at":
            continue
        data = seg.get("data") or {}
        if qq_id_str(data.get("qq")) == bot:
            return True
    return False


def message_mentions_name(text: str, names: tuple) -> bool:
    t = (text or "").strip()
    if not t:
        return False
    for name in names:
        if name and name in t:
            return True
    return False


def should_reply_in_group(*, message, raw_message: str, bot_qq: str,
                          group_names: tuple) -> bool:
    """Group rule: reply only when @-mentioned or a configured name appears."""
    if message_has_at_bot(message, bot_qq):
        return True
    return message_mentions_name(raw_message, group_names)


def strip_leading_at_segments(message, raw_message: str, bot_qq: str) -> str:
    """Remove @-bot prefix from the text the LLM should read."""
    if not isinstance(message, list):
        return (raw_message or "").strip()

    parts = []
    skipped_leading_at = False
    for seg in message:
        if not isinstance(seg, dict):
            continue
        typ = seg.get("type")
        data = seg.get("data") or {}
        if typ == "at" and not skipped_leading_at:
            if qq_id_str(data.get("qq")) == qq_id_str(bot_qq):
                skipped_leading_at = True
                continue
        if typ == "text":
            parts.append(data.get("text") or "")
        elif typ == "face":
            parts.append("[表情]")
        elif typ == "image":
            parts.append("[图片]")
        elif typ == "record":
            parts.append("[语音]")
        else:
            parts.append(f"[{typ}]")
    text = "".join(parts).strip()
    return text or (raw_message or "").strip()
