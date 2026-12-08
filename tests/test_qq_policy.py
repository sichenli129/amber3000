"""Unit tests for core/im/qq_policy.py — no network, no NapCat."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.im import qq_policy


class TestPrivatePolicy(unittest.TestCase):
    OWNER = "10000001"
    FRIENDS = {"111", "222"}

    def test_owner_always_allowed(self):
        ok, reason = qq_policy.allow_private_chat(
            self.OWNER, owner_qq=self.OWNER, friend_ids=self.FRIENDS,
            whitelist=[], blacklist=[self.OWNER],
        )
        self.assertTrue(ok)
        self.assertEqual(reason, "owner")

    def test_blacklist_blocks_friend(self):
        ok, reason = qq_policy.allow_private_chat(
            "111", owner_qq=self.OWNER, friend_ids=self.FRIENDS,
            whitelist=[], blacklist=["111"],
        )
        self.assertFalse(ok)
        self.assertEqual(reason, "blacklisted")

    def test_whitelist_allows_stranger(self):
        ok, reason = qq_policy.allow_private_chat(
            "999", owner_qq=self.OWNER, friend_ids=self.FRIENDS,
            whitelist=["999"], blacklist=[],
        )
        self.assertTrue(ok)
        self.assertEqual(reason, "whitelisted")

    def test_friend_allowed(self):
        ok, reason = qq_policy.allow_private_chat(
            "222", owner_qq=self.OWNER, friend_ids=self.FRIENDS,
            whitelist=[], blacklist=[],
        )
        self.assertTrue(ok)
        self.assertEqual(reason, "friend")

    def test_super_user_allowed_without_friendship(self):
        ok, reason = qq_policy.allow_private_chat(
            "999", owner_qq=self.OWNER, friend_ids=self.FRIENDS,
            whitelist=[], blacklist=[], super_users=["999"],
        )
        self.assertTrue(ok)
        self.assertEqual(reason, "super_user")

    def test_blacklist_still_blocks_super_user(self):
        ok, reason = qq_policy.allow_private_chat(
            "999", owner_qq=self.OWNER, friend_ids=self.FRIENDS,
            whitelist=[], blacklist=["999"], super_users=["999"],
        )
        self.assertFalse(ok)
        self.assertEqual(reason, "blacklisted")

    def test_stranger_denied(self):
        ok, reason = qq_policy.allow_private_chat(
            "999", owner_qq=self.OWNER, friend_ids=self.FRIENDS,
            whitelist=[], blacklist=[],
        )
        self.assertFalse(ok)
        self.assertEqual(reason, "not_friend")


class TestGroupMention(unittest.TestCase):
    BOT = "10000002"

    def test_at_bot_triggers_reply(self):
        msg = [{"type": "at", "data": {"qq": self.BOT}}, {"type": "text", "data": {"text": " hi"}}]
        self.assertTrue(qq_policy.should_reply_in_group(
            message=msg, raw_message="", bot_qq=self.BOT, group_names=("小叶",),
        ))

    def test_name_mention_triggers_reply(self):
        self.assertTrue(qq_policy.should_reply_in_group(
            message=[{"type": "text", "data": {"text": "小叶在吗"}}],
            raw_message="小叶在吗", bot_qq=self.BOT, group_names=("小叶",),
        ))

    def test_random_chat_ignored(self):
        self.assertFalse(qq_policy.should_reply_in_group(
            message=[{"type": "text", "data": {"text": "今天吃啥"}}],
            raw_message="今天吃啥", bot_qq=self.BOT, group_names=("小叶",),
        ))

    def test_strip_at_prefix(self):
        msg = [
            {"type": "at", "data": {"qq": self.BOT}},
            {"type": "text", "data": {"text": " 你好"}},
        ]
        self.assertEqual(
            qq_policy.strip_leading_at_segments(msg, "", self.BOT),
            "你好",
        )


class TestContextTier(unittest.TestCase):
    OWNER = "10000001"

    def test_owner_private_gets_owner_tier(self):
        self.assertEqual(
            qq_policy.context_tier(self.OWNER, owner_qq=self.OWNER),
            "owner",
        )

    def test_super_user_private_gets_privileged_tier(self):
        self.assertEqual(
            qq_policy.context_tier(
                "111", owner_qq=self.OWNER, super_users=["111"],
            ),
            "privileged",
        )

    def test_group_requires_both_super_user_and_super_group(self):
        base = {
            "owner_qq": self.OWNER,
            "super_users": ["111"],
            "super_groups": ["999"],
        }
        self.assertEqual(
            qq_policy.context_tier("111", group_id="999", **base),
            "privileged",
        )
        self.assertEqual(
            qq_policy.context_tier("222", group_id="999", **base),
            "public",
        )
        self.assertEqual(
            qq_policy.context_tier("111", group_id="888", **base),
            "public",
        )

    def test_owner_still_needs_super_group_in_group_chat(self):
        self.assertEqual(
            qq_policy.context_tier(
                self.OWNER,
                owner_qq=self.OWNER,
                group_id="888",
                super_groups=["999"],
            ),
            "public",
        )


if __name__ == "__main__":
    unittest.main()
