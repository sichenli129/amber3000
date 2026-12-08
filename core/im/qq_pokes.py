"""Owner-private QQ poke policies, micro-replies, and idle initiative.

This module owns poke-specific behavior.  The listener and main QQ handler only
dispatch events/directives into ``QQPokeController``; no QQ ids are model-chosen.
"""

from __future__ import annotations

from collections import OrderedDict, deque
from datetime import datetime, timedelta
from pathlib import Path
import random
import re
import threading
import time
from typing import Callable

from core.im import qq_external_prompt, qq_stickers
from core.im.qq_policy import qq_id_str


_SHORT_FALLBACKS = ("干嘛？", "又戳我。", "手欠？", "我在。")
_INTENT_RE = re.compile(r"^[a-z][a-z0-9]*(?:_[a-z0-9]+)*$")


def prompt_instruction() -> str:
    """Return the owner-private LLM capability contract."""
    return (
        "【QQ 戳一戳能力】你只可对当前正在与你私聊的主人使用戳一戳，不能指定账号。"
        "若普通文字之后自然地戳他一下能增强调侃、催促、撒娇或简短确认，可在 "
        "[EMOTION] 前加入 [QQ_POKE]。若一个戳一戳足以完整表达，可改用 "
        "[QQ_POKE_ONLY]；此时仍须先写一句不超过十个汉字的失败备用文案，成功时系统"
        "只执行戳一戳。不要把戳一戳与 QQ 语音或表情包标签同时使用；严肃话题、技术"
        "说明、隐私/权限处理、报错或长回复不得使用。"
    )


def is_owner_private_poke(event: dict, *, bot_qq, owner_qq) -> bool:
    """Recognize a private NapCat poke where the owner poked this bot."""
    if not isinstance(event, dict):
        return False
    return (
        event.get("post_type") == "notice"
        and event.get("notice_type") == "notify"
        and event.get("sub_type") == "poke"
        and event.get("group_id") in (None, "", 0, "0")
        and qq_id_str(event.get("target_id")) == qq_id_str(bot_qq)
        and qq_id_str(event.get("user_id")) == qq_id_str(owner_qq)
        and qq_id_str(owner_qq) not in ("", qq_id_str(bot_qq))
    )


class QQPokePolicy:
    """Bound outgoing pokes, incoming poke spam, and one idle action per episode."""

    def __init__(
        self,
        *,
        outbound_max_per_10: int = 2,
        incoming_sticker_chance: float = 0.70,
        incoming_cooldown_seconds: float = 15.0,
        idle_after_hours: float = 4.0,
        idle_chance_per_minute: float = 0.02,
        idle_poke_chance: float = 0.70,
        max_conversations: int = 256,
        random_value: Callable[[], float] | None = None,
        monotonic: Callable[[], float] | None = None,
    ):
        self.outbound_max_per_10 = max(0, min(int(outbound_max_per_10), 5))
        self.incoming_sticker_chance = max(
            0.0, min(float(incoming_sticker_chance), 1.0)
        )
        self.incoming_cooldown_seconds = max(
            0.0, float(incoming_cooldown_seconds)
        )
        self.idle_after = timedelta(hours=max(0.0, float(idle_after_hours)))
        self.idle_chance_per_minute = max(
            0.0, min(float(idle_chance_per_minute), 1.0)
        )
        self.idle_poke_chance = max(0.0, min(float(idle_poke_chance), 1.0))
        self.max_conversations = max(1, int(max_conversations))
        self._random = random_value or random.random
        self._monotonic = monotonic or time.monotonic
        self._outbound: OrderedDict[str, deque[bool]] = OrderedDict()
        self._incoming_last: OrderedDict[str, float] = OrderedDict()
        self._idle_fired_for: float | None = None
        self._lock = threading.Lock()

    def choose_outbound(self, conversation_key: str, requested: bool) -> bool:
        key = str(conversation_key or "").strip()
        if not key:
            return False
        with self._lock:
            history = self._outbound.setdefault(key, deque(maxlen=10))
            self._outbound.move_to_end(key)
            while len(self._outbound) > self.max_conversations:
                self._outbound.popitem(last=False)
            allowed = (
                bool(requested)
                and self.outbound_max_per_10 > 0
                and (not history or not history[-1])
                and sum(history) < self.outbound_max_per_10
            )
            history.append(allowed)
            return allowed

    def allow_incoming(self, conversation_key: str) -> bool:
        key = str(conversation_key or "").strip()
        if not key:
            return False
        now = self._monotonic()
        with self._lock:
            previous = self._incoming_last.get(key)
            if (
                previous is not None
                and now - previous < self.incoming_cooldown_seconds
            ):
                return False
            self._incoming_last[key] = now
            self._incoming_last.move_to_end(key)
            while len(self._incoming_last) > self.max_conversations:
                self._incoming_last.popitem(last=False)
            return True

    def incoming_mode(self) -> str:
        return "sticker" if self._random() < self.incoming_sticker_chance else "text"

    def idle_action(
        self,
        *,
        last_activity: datetime | None,
        now: datetime,
    ) -> str | None:
        if last_activity is None:
            return None
        anchor = last_activity
        if anchor.tzinfo is None and now.tzinfo is not None:
            anchor = anchor.replace(tzinfo=now.tzinfo)
        elif anchor.tzinfo is not None and now.tzinfo is None:
            now = now.replace(tzinfo=anchor.tzinfo)
        if now - anchor < self.idle_after:
            with self._lock:
                self._idle_fired_for = None
            return None

        token = anchor.timestamp()
        with self._lock:
            if self._idle_fired_for == token:
                return None
            if self._random() >= self.idle_chance_per_minute:
                return None
            # One attempted initiative per idle episode, even if QQ is offline.
            self._idle_fired_for = token
            return "poke" if self._random() < self.idle_poke_chance else "sticker"


class QQPokeController:
    """Coordinate owner-only poke actions without polluting permanent memory."""

    def __init__(
        self,
        *,
        config: dict,
        client,
        session_getter: Callable[[str], object],
        session_lock,
        bank_root: Path | None = None,
        random_value: Callable[[], float] | None = None,
        monotonic: Callable[[], float] | None = None,
        now: Callable[[], datetime] | None = None,
        sticker_selector: Callable[[str, tuple[str, ...]], str] | None = None,
        text_selector: Callable[[str], str] | None = None,
    ):
        self.config = config
        self.client = client
        self.session_getter = session_getter
        self.session_lock = session_lock
        self.shard = str(config.get("shard") or "Ivy")
        self.owner_qq = qq_id_str(config.get("owner_qq"))
        self.bot_qq = qq_id_str(config.get("bot_qq"))
        self.enabled = config.get("poke_enabled", True) is not False
        self.idle_enabled = config.get("poke_idle_enabled", True) is not False
        self.temperature = float(config.get("poke_micro_temperature", 0.9))
        self.bank_root = Path(bank_root).resolve() if bank_root is not None else None
        self._random = random_value or random.random
        self._now = now or (lambda: datetime.now().astimezone())
        self._sticker_selector = sticker_selector
        self._text_selector = text_selector
        self.policy = QQPokePolicy(
            outbound_max_per_10=config.get("poke_outbound_max_per_10", 2),
            incoming_sticker_chance=config.get(
                "poke_incoming_sticker_chance", 0.70
            ),
            incoming_cooldown_seconds=config.get(
                "poke_incoming_cooldown_seconds", 15
            ),
            idle_after_hours=config.get("poke_idle_after_hours", 4),
            idle_chance_per_minute=config.get(
                "poke_idle_chance_per_minute", 0.02
            ),
            idle_poke_chance=config.get("poke_idle_poke_chance", 0.70),
            random_value=self._random,
            monotonic=monotonic,
        )
        self._last_ephemeral_activity: datetime | None = None
        self._daemon_started = False
        self._daemon_lock = threading.Lock()

    def _available_intents(self) -> tuple[str, ...]:
        return tuple(qq_stickers.discover_stickers(
            self.shard,
            bank_root=self.bank_root,
        ))

    def _micro_reply(self, instruction: str) -> str:
        session = self.session_getter(self.shard)
        persona = qq_external_prompt.load_public_persona(self.shard)
        messages = [
            {
                "role": "system",
                "content": (
                    persona
                    + "\n\n这是主人私聊中的 QQ 微互动，不读取或写入长期记忆。"
                    "严格只输出请求的短结果，不解释，不输出控制标签。"
                ),
            },
            {"role": "user", "content": instruction},
        ]
        with self.session_lock:
            runtime = session.get_llm_runtime()
        response = runtime["client"].chat.completions.create(
            model=runtime["model"],
            messages=messages,
            temperature=self.temperature,
            stream=False,
            timeout=30,
            max_tokens=40,
        )
        return (response.choices[0].message.content or "").strip()

    def _select_sticker_intent(self, context: str) -> str:
        intents = self._available_intents()
        if not intents:
            return ""
        try:
            if self._sticker_selector is not None:
                selected = self._sticker_selector(context, intents)
            else:
                selected = self._micro_reply(
                    f"场景：{context}\n"
                    f"只从这些意图中选一个：{', '.join(intents)}\n"
                    "只输出意图名。"
                )
            selected = str(selected or "").strip().lower()
            if _INTENT_RE.fullmatch(selected) and selected in intents:
                return selected
        except Exception as exc:
            print(f"[QQ poke] sticker selection failed: {type(exc).__name__}: {exc}",
                  flush=True)
        return self._random_choice(intents)

    def _select_short_text(self, context: str) -> str:
        try:
            if self._text_selector is not None:
                selected = self._text_selector(context)
            else:
                selected = self._micro_reply(
                    f"场景：{context}\n"
                    "用你自己的口吻回应主人，只输出一句不超过十个汉字的短句，"
                    "例如“干嘛？”。"
                )
            clean = re.sub(r"\[[^\]]+\]", "", str(selected or ""))
            clean = clean.replace("\r", " ").replace("\n", " ").strip(" \t\"'“”")
            if clean:
                return clean[:10]
        except Exception as exc:
            print(f"[QQ poke] text selection failed: {type(exc).__name__}: {exc}",
                  flush=True)
        return self._random_choice(_SHORT_FALLBACKS)

    def _random_choice(self, values):
        items = tuple(values)
        if not items:
            return ""
        index = min(int(self._random() * len(items)), len(items) - 1)
        return items[index]

    def _send_sticker(self, *, context: str) -> str | None:
        if self.config.get("sticker_enabled", True) is False:
            return None
        intent = self._select_sticker_intent(context)
        bank = qq_stickers.discover_stickers(
            self.shard,
            bank_root=self.bank_root,
        )
        path = self._random_choice(bank.get(intent) or ())
        if not path:
            return None
        self.client.send_private_image(
            self.owner_qq,
            qq_stickers.file_uri(path),
        )
        return path.name

    def try_outbound(self, event: dict, *, requested: bool) -> bool:
        """Attempt a model-requested owner-private poke and record policy history."""
        if (
            not self.enabled
            or event.get("message_type") != "private"
            or qq_id_str(event.get("user_id")) != self.owner_qq
        ):
            return False
        allowed = self.policy.choose_outbound(
            f"private:{self.owner_qq}",
            requested,
        )
        if not allowed:
            return False
        try:
            self.client.send_poke(self.owner_qq)
            return True
        except Exception as exc:
            print(f"[QQ poke] outbound failed: {type(exc).__name__}: {exc}",
                  flush=True)
            return False

    def observe_owner_message(self, event: dict) -> None:
        """Reset idle initiative as soon as an owner private message arrives."""
        if (
            self.enabled
            and event.get("post_type") == "message"
            and event.get("message_type") == "private"
            and qq_id_str(event.get("user_id")) == self.owner_qq
        ):
            self._last_ephemeral_activity = self._now()

    def handle_notice(self, event: dict) -> str | None:
        """Respond to one owner-private incoming poke."""
        if not self.enabled or not is_owner_private_poke(
            event,
            bot_qq=self.bot_qq,
            owner_qq=self.owner_qq,
        ):
            return None
        key = f"private:{self.owner_qq}"
        if not self.policy.allow_incoming(key):
            print("[QQ poke] incoming owner poke rate-limited", flush=True)
            return None
        self._last_ephemeral_activity = self._now()

        if self.policy.incoming_mode() == "sticker":
            try:
                sticker = self._send_sticker(context="主人刚刚戳了你一下")
                if sticker:
                    print(f"[QQ poke] incoming → sticker:{sticker}", flush=True)
                    return "sticker"
            except Exception as exc:
                print(f"[QQ poke] incoming sticker failed: {type(exc).__name__}: {exc}",
                      flush=True)

        text = self._select_short_text("主人刚刚戳了你一下")
        try:
            self.client.send_private_msg(self.owner_qq, text)
            print(f"[QQ poke] incoming → text:{text}", flush=True)
            return "text"
        except Exception as exc:
            print(f"[QQ poke] incoming text failed: {type(exc).__name__}: {exc}",
                  flush=True)
            return None

    def _effective_last_activity(self) -> datetime | None:
        session = self.session_getter(self.shard)
        saved = session.get_last_activity_at()
        ephemeral = self._last_ephemeral_activity
        if saved is None:
            return ephemeral
        if ephemeral is None:
            return saved
        saved_cmp = saved
        ephemeral_cmp = ephemeral
        if saved_cmp.tzinfo is None and ephemeral_cmp.tzinfo is not None:
            saved_cmp = saved_cmp.replace(tzinfo=ephemeral_cmp.tzinfo)
        elif ephemeral_cmp.tzinfo is None and saved_cmp.tzinfo is not None:
            ephemeral_cmp = ephemeral_cmp.replace(tzinfo=saved_cmp.tzinfo)
        return ephemeral if ephemeral_cmp > saved_cmp else saved

    def run_idle_tick(self, *, now: datetime | None = None) -> str | None:
        """Evaluate one minute of the four-hour owner-idle initiative."""
        if not self.enabled or not self.idle_enabled or not self.owner_qq:
            return None
        current = now or self._now()
        action = self.policy.idle_action(
            last_activity=self._effective_last_activity(),
            now=current,
        )
        if not action:
            return None

        if action == "sticker":
            try:
                sticker = self._send_sticker(
                    context="主人已经超过四小时没有和你说话，你决定只发表情包提醒他"
                )
                if sticker:
                    print(f"[QQ poke] idle → sticker:{sticker}", flush=True)
                    return "sticker"
            except Exception as exc:
                print(f"[QQ poke] idle sticker failed: {type(exc).__name__}: {exc}",
                      flush=True)

        try:
            self.client.send_poke(self.owner_qq)
            print("[QQ poke] idle → poke", flush=True)
            return "poke"
        except Exception as exc:
            print(f"[QQ poke] idle poke failed: {type(exc).__name__}: {exc}",
                  flush=True)
            return None

    def run_idle_loop(self) -> None:
        while True:
            time.sleep(60)
            try:
                self.run_idle_tick()
            except Exception as exc:
                print(f"[QQ poke] idle tick failed: {type(exc).__name__}: {exc}",
                      flush=True)

    def start_idle_daemon(self) -> None:
        if not self.enabled or not self.idle_enabled:
            return
        with self._daemon_lock:
            if self._daemon_started:
                return
            self._daemon_started = True
        threading.Thread(
            target=self.run_idle_loop,
            daemon=True,
            name="qq-idle-poke",
        ).start()
