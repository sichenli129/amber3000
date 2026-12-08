"""
core/im/onebot_client.py — thin OneBot 11 HTTP client for NapCat.
"""

from __future__ import annotations

import json
import time

import requests

from core.im.qq_policy import qq_id_str


class OneBotError(Exception):
    pass


class OneBotClient:
    """Talk to NapCat's HTTP OneBot server (send + friend list)."""

    _friend_cache_generation = 0

    def __init__(self, base_url: str, token: str = "", timeout: float = 15.0):
        self.base_url = (base_url or "").rstrip("/")
        self.token    = (token or "").strip()
        self.timeout  = timeout
        self._friend_cache: set[str] = set()
        self._friend_cache_at: float = 0.0
        self._friend_ttl = 300.0  # 5 min
        self._friend_cache_seen_generation = self._friend_cache_generation

    def _headers(self) -> dict:
        if not self.token:
            return {"Content-Type": "application/json"}
        return {
            "Content-Type":  "application/json",
            "Authorization": f"Bearer {self.token}",
        }

    def _action(self, action: str, params: dict | None = None) -> dict:
        params = params or {}
        headers = self._headers()
        errors = []

        # NapCat HTTP server: POST /{action} with params as JSON body.
        try:
            r = requests.post(
                f"{self.base_url}/{action}",
                json=params,
                headers=headers,
                timeout=self.timeout,
            )
            data = r.json()
            if data.get("retcode") in (None, 0) and data.get("status") != "failed":
                return data.get("data") or {}
            errors.append(f"/{action} retcode={data.get('retcode')}")
        except Exception as e:
            errors.append(f"/{action} {type(e).__name__}: {e}")

        # Fallback: unified OneBot POST / with action+params envelope.
        try:
            r = requests.post(
                self.base_url,
                json={"action": action, "params": params},
                headers=headers,
                timeout=self.timeout,
            )
            data = r.json()
            if data.get("retcode") in (None, 0) and data.get("status") != "failed":
                return data.get("data") or {}
            errors.append(f"unified retcode={data.get('retcode')}")
        except Exception as e:
            errors.append(f"unified {type(e).__name__}: {e}")

        raise OneBotError(f"HTTP {action} failed: {'; '.join(errors)}")

    def extract_text(self, message, raw_message: str = "") -> str:
        """Flatten OneBot array message to plain text."""
        if isinstance(message, str):
            return message.strip()
        if not isinstance(message, list):
            return (raw_message or "").strip()
        parts = []
        for seg in message:
            if not isinstance(seg, dict):
                continue
            typ = seg.get("type")
            data = seg.get("data") or {}
            if typ == "text":
                parts.append(data.get("text") or "")
            elif typ == "at":
                parts.append(f"@{data.get('qq', '')}")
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

    @staticmethod
    def reply_text_segments(message_id, text: str) -> list[dict]:
        """Build a native QQ quote followed by a plain text segment."""
        return [
            {"type": "reply", "data": {"id": str(message_id)}},
            {"type": "text", "data": {"text": str(text)}},
        ]

    def send_private_msg(self, user_id, message, *,
                         reply_to_message_id=None) -> None:
        if not message:
            return
        if reply_to_message_id not in (None, ""):
            message = self.reply_text_segments(reply_to_message_id, message)
        self._action("send_private_msg", {
            "user_id": int(user_id),
            "message": message,
        })

    def send_group_msg(self, group_id, message, *,
                       reply_to_message_id=None) -> None:
        if not message:
            return
        if reply_to_message_id not in (None, ""):
            message = self.reply_text_segments(reply_to_message_id, message)
        self._action("send_group_msg", {
            "group_id": int(group_id),
            "message": message,
        })

    def set_msg_emoji_like(self, message_id, emoji_id: str,
                           *, enabled: bool = True) -> None:
        """Add or remove a native QQ emoji reaction on an existing message."""
        self._action("set_msg_emoji_like", {
            "message_id": str(message_id),
            "emoji_id": str(emoji_id),
            "set": bool(enabled),
        })

    def send_poke(self, user_id, *, group_id=None) -> None:
        """Use NapCat's native friend/group poke action."""
        params = {"user_id": int(user_id)}
        if group_id not in (None, ""):
            params["group_id"] = int(group_id)
        self._action("send_poke", params)

    @staticmethod
    def record_segment(file_uri: str) -> list[dict]:
        """Build a OneBot record message; NapCat transcodes MP3 to QQ Silk."""
        return [{
            "type": "record",
            "data": {"file": file_uri},
        }]

    def send_private_record(self, user_id, file_uri: str) -> None:
        self.send_private_msg(user_id, self.record_segment(file_uri))

    def send_group_record(self, group_id, file_uri: str) -> None:
        self.send_group_msg(group_id, self.record_segment(file_uri))

    @staticmethod
    def image_segment(file_uri: str) -> list[dict]:
        """Build a OneBot local image message; GIF animation is preserved."""
        return [{
            "type": "image",
            "data": {"file": file_uri},
        }]

    def send_private_image(self, user_id, file_uri: str) -> None:
        self.send_private_msg(user_id, self.image_segment(file_uri))

    def send_group_image(self, group_id, file_uri: str) -> None:
        self.send_group_msg(group_id, self.image_segment(file_uri))

    def set_friend_add_request(self, flag: str, *, approve: bool,
                               remark: str = "") -> None:
        self._action("set_friend_add_request", {
            "flag": str(flag),
            "approve": bool(approve),
            "remark": str(remark or ""),
        })

    def set_group_add_request(self, flag: str, *, approve: bool,
                              reason: str = "") -> None:
        self._action("set_group_add_request", {
            "flag": str(flag),
            "approve": bool(approve),
            "reason": str(reason or ""),
        })

    @classmethod
    def invalidate_all_friend_caches(cls) -> None:
        """Invalidate friend caches across listener and web client instances."""
        cls._friend_cache_generation += 1

    def get_friend_ids(self, force: bool = False) -> set[str]:
        now = time.time()
        if self._friend_cache_seen_generation != self._friend_cache_generation:
            force = True
        if not force and self._friend_cache and (now - self._friend_cache_at) < self._friend_ttl:
            return set(self._friend_cache)
        data = self._action("get_friend_list", {})
        friends = set()
        for item in (data if isinstance(data, list) else []):
            if isinstance(item, dict):
                fid = qq_id_str(item.get("user_id"))
                if fid:
                    friends.add(fid)
        self._friend_cache = friends
        self._friend_cache_at = now
        self._friend_cache_seen_generation = self._friend_cache_generation
        return set(friends)
