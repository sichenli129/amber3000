"""
core/im/qq_handler.py — turn one QQ event into an Ivy reply and send it back.

Routing:
  • configured owner → Ivy prepare/deliver/finish(source='qq') → memory_logs.json
  • normal allowed contacts → quarantined public prompt + isolated 10-round history
  • super users → public prompt + explicitly authorized Amber context
  • groups → only when @/name-called; privileged only when sender+group are super
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import re
import threading
from typing import Callable

from core import pet_body
from core.im import (
    qq_activity,
    qq_contacts,
    qq_config,
    qq_external_prompt,
    qq_policy,
    qq_reactions,
)
from core.im.onebot_client import OneBotClient
from core.registry import get_session as _get_session_from_registry
from core.tag_parsing import (
    _scan_qq_poke_tags,
    _scan_qq_sticker_only_tag,
    _scan_qq_sticker_tag,
    _scan_qq_voice_tag,
)

# QQ voice is optional by design. A broken or removed module must leave the
# existing text transport usable.
try:
    from core.im import qq_voice as _qq_voice
except Exception:
    _qq_voice = None

# The sticker bank is independently removable/offlineable like QQ voice.
try:
    from core.im import qq_stickers as _qq_stickers
except Exception:
    _qq_stickers = None

# Pokes are independently removable/offlineable like voice and stickers.
try:
    from core.im import qq_pokes as _qq_pokes
except Exception:
    _qq_pokes = None

# Runs inside webui_public/app.py process — state + session_lock live there.
try:
    from state import _session_lock
except ImportError:
    _session_lock = threading.Lock()

_EMOTION_RE = re.compile(r"\[EMOTION:(\w+)\]", re.IGNORECASE)

_handler_lock = threading.Lock()


def _ivy_session(shard_name: str):
    return _get_session_from_registry(shard_name)


def _strip_emotion(raw: str) -> tuple[str, str]:
    m = _EMOTION_RE.search(raw or "")
    emotion = m.group(1).lower() if m else "neutral"
    clean = _EMOTION_RE.sub("", raw or "").strip()
    return clean, emotion


def _strip_qq_directives(raw: str) -> tuple[str, bool, str, bool, bool, bool]:
    poke_requested, poke_only, clean = _scan_qq_poke_tags(raw)
    only_intent, clean = _scan_qq_sticker_only_tag(clean)
    sticker_intent, clean = _scan_qq_sticker_tag(clean)
    wants_voice, clean = _scan_qq_voice_tag(clean)
    return (
        clean,
        wants_voice,
        only_intent or sticker_intent,
        bool(only_intent),
        poke_requested,
        poke_only,
    )


@dataclass
class _QQReplyPlan:
    text: str
    wants_voice: bool
    sticker_intent: str
    sticker_only: bool
    poke_requested: bool
    poke_only: bool
    finalize: Callable[[str], None]


def _reply_owner(
    session,
    user_text: str,
    *,
    interaction_instruction: str = "",
) -> _QQReplyPlan:
    with _session_lock:
        turn = session.prepare_turn(
            user_text,
            source="qq",
            qq_interaction_instruction=interaction_instruction,
            owner_activity=True,
        )
        resp = turn["client"].chat.completions.create(
            model=turn["model"],
            messages=turn["messages"],
            temperature=turn["temperature"],
            stream=False,
            timeout=90,
        )
    raw_reply = (resp.choices[0].message.content or "").strip()
    (
        clean_with_emotion,
        wants_voice,
        sticker_intent,
        sticker_only,
        poke_requested,
        poke_only,
    ) = (
        _strip_qq_directives(raw_reply)
    )
    clean_reply, emotion = _strip_emotion(clean_with_emotion)
    clean_reply = clean_reply or "……"
    pet_body.show_emotion(emotion)

    def _finalize(delivered_text: str) -> None:
        saved_reply = f"{str(delivered_text or '').strip()} [EMOTION:{emotion}]".strip()
        user_sent_at = turn["user_sent_at"]
        reply_done_at = datetime.now(user_sent_at.tzinfo)
        with _session_lock:
            session.finish_turn(
                user_text,
                saved_reply,
                user_sent_at=user_sent_at,
                reply_done_at=reply_done_at,
                is_owner=turn.get("is_owner", True),
                owner_activity=turn.get("owner_activity", True),
            )

    return _QQReplyPlan(
        text=clean_reply,
        wants_voice=wants_voice,
        sticker_intent=sticker_intent,
        sticker_only=sticker_only,
        poke_requested=poke_requested,
        poke_only=poke_only,
        finalize=_finalize,
    )


def _reply_stranger(session, shard_name: str, user_id: str, nickname: str,
                    user_text: str, *, channel_label: str,
                    privileged: bool = False,
                    sticker_instruction: str = "") -> _QQReplyPlan:
    """Quarantined private path: isolated history and optional authorized Amber."""
    contact_dir = qq_contacts.ensure_user_profile(user_id, nickname, shard_name)
    history = qq_contacts.load_history(contact_dir)
    display = nickname or "当前联系人"
    messages = qq_external_prompt.build_external_messages(
        persona=qq_external_prompt.load_public_persona(shard_name),
        public_facts=qq_external_prompt.load_public_facts(shard_name),
        history=history,
        user_text=user_text,
        channel_description=f"{channel_label} 私聊，对方显示名为“{display}”。",
        privileged_amber=(
            qq_external_prompt.load_privileged_amber(shard_name)
            if privileged else ""
        ),
        sticker_instruction=sticker_instruction,
    )

    with _session_lock:
        runtime = session.get_llm_runtime()
        resp = runtime["client"].chat.completions.create(
            model=runtime["model"],
            messages=messages,
            temperature=runtime["temperature"],
            stream=False,
            timeout=90,
        )
    raw_reply = (resp.choices[0].message.content or "").strip()
    (
        clean_with_emotion,
        wants_voice,
        sticker_intent,
        sticker_only,
        _poke_requested,
        _poke_only,
    ) = (
        _strip_qq_directives(raw_reply)
    )
    clean, _ = _strip_emotion(clean_with_emotion)
    clean = clean or "……"
    return _QQReplyPlan(
        text=clean,
        wants_voice=wants_voice,
        sticker_intent=sticker_intent,
        sticker_only=sticker_only,
        poke_requested=False,
        poke_only=False,
        finalize=lambda delivered: qq_contacts.save_round(
            contact_dir, user_text, delivered,
        ),
    )


def _reply_group(session, shard_name: str, group_id: str,
                 sender_name: str, user_text: str, *,
                 privileged: bool = False,
                 sticker_instruction: str = "") -> _QQReplyPlan:
    contact_dir = qq_contacts.ensure_group_dir(group_id, shard_name)
    history = qq_contacts.load_history(contact_dir)
    who = sender_name or "群成员"
    messages = qq_external_prompt.build_external_messages(
        persona=qq_external_prompt.load_public_persona(shard_name),
        public_facts=qq_external_prompt.load_public_facts(shard_name),
        history=history,
        user_text=f"{who}: {user_text}",
        channel_description="QQ群聊。只可参考本群在下方提供的独立近期历史。",
        privileged_amber=(
            qq_external_prompt.load_privileged_amber(shard_name)
            if privileged else ""
        ),
        sticker_instruction=sticker_instruction,
    )

    with _session_lock:
        runtime = session.get_llm_runtime()
        resp = runtime["client"].chat.completions.create(
            model=runtime["model"],
            messages=messages,
            temperature=runtime["temperature"],
            stream=False,
            timeout=90,
        )
    raw_reply = (resp.choices[0].message.content or "").strip()
    (
        clean_with_emotion,
        wants_voice,
        sticker_intent,
        sticker_only,
        _poke_requested,
        _poke_only,
    ) = (
        _strip_qq_directives(raw_reply)
    )
    clean, _ = _strip_emotion(clean_with_emotion)
    clean = clean or "……"
    return _QQReplyPlan(
        text=clean,
        wants_voice=wants_voice,
        sticker_intent=sticker_intent,
        sticker_only=sticker_only,
        poke_requested=False,
        poke_only=False,
        finalize=lambda delivered: qq_contacts.save_round(
            contact_dir, f"{who}: {user_text}", delivered,
        ),
    )


def _send_reply(client: OneBotClient, target_id, reply: str, *,
                wants_voice: bool, is_group: bool, cfg: dict,
                reply_to_message_id=None) -> str:
    """Send selected voice or text; native quotes apply to text in v1."""
    if wants_voice and _qq_voice is not None:
        sent = _qq_voice.try_send_voice(
            client, target_id, reply, is_group=is_group, config=cfg,
        )
        if sent:
            return "voice"
    send_kwargs = (
        {"reply_to_message_id": reply_to_message_id}
        if reply_to_message_id not in (None, "") else {}
    )
    if is_group:
        client.send_group_msg(target_id, reply, **send_kwargs)
    else:
        client.send_private_msg(target_id, reply, **send_kwargs)
    return "text+quote" if reply_to_message_id not in (None, "") else "text"


class QQHandler:
    def __init__(self, cfg: dict, client: OneBotClient):
        self.cfg    = cfg
        self.client = client
        self.shard  = cfg["shard"]
        self.activity = qq_activity.QQActivityTracker()
        self.reactions = qq_reactions.QQReactionPolicy(
            chance=cfg.get("reaction_chance", 0.35),
        )
        self.stickers = (
            _qq_stickers.QQStickerPolicy(
                max_per_10=cfg.get("sticker_max_per_10", 5),
            )
            if _qq_stickers is not None else None
        )
        self.pokes = (
            _qq_pokes.QQPokeController(
                config=cfg,
                client=client,
                session_getter=_ivy_session,
                session_lock=_session_lock,
            )
            if _qq_pokes is not None and cfg.get("poke_enabled", True)
            else None
        )

    def _sticker_instruction(self) -> str:
        if (
            not self.cfg.get("sticker_enabled", True)
            or _qq_stickers is None
        ):
            return ""
        return _qq_stickers.prompt_instruction(self.shard)

    def _owner_interaction_instruction(self) -> str:
        parts = [self._sticker_instruction()]
        if self.pokes is not None and _qq_pokes is not None:
            parts.append(_qq_pokes.prompt_instruction())
        return "\n".join(part for part in parts if part)

    def start_background_tasks(self) -> None:
        if self.pokes is not None:
            self.pokes.start_idle_daemon()

    def observe_event(self, event: dict) -> None:
        """Record arrival before worker dispatch so later chatter is visible."""
        self.activity.observe(event)
        if self.pokes is not None:
            self.pokes.observe_owner_message(event)

    def _quote_target(self, event: dict):
        if not self.cfg.get("quote_enabled", True):
            return None
        if not self.activity.should_quote(event):
            return None
        return event.get("message_id")

    def _try_react(self, event: dict, user_text: str) -> str | None:
        if not self.cfg.get("reaction_enabled", True):
            return None
        # QQ's native per-message reaction UI is available in group chats, not
        # private DMs. Do not make a pointless NapCat call for private events.
        if event.get("message_type") != "group":
            return None
        message_id = event.get("message_id")
        if message_id in (None, ""):
            return None
        key = qq_activity.conversation_key(event)
        emoji_id = self.reactions.choose(key, user_text)
        if not emoji_id:
            return None
        try:
            self.client.set_msg_emoji_like(message_id, emoji_id)
            return emoji_id
        except Exception as e:
            print(f"[QQ] reaction failed: {type(e).__name__}: {e}", flush=True)
            return None

    def _try_send_sticker(
        self,
        event: dict,
        requested_intent: str,
        *,
        sent_as: str,
    ) -> str | None:
        if self.stickers is None or _qq_stickers is None:
            return None
        key = qq_activity.conversation_key(event)
        requested = (
            requested_intent
            if self.cfg.get("sticker_enabled", True) and sent_as != "voice"
            else ""
        )
        path = self.stickers.choose(key, requested, shard_name=self.shard)
        if path is None:
            return None
        try:
            uri = _qq_stickers.file_uri(path)
            if event.get("message_type") == "group":
                self.client.send_group_image(event.get("group_id"), uri)
            else:
                self.client.send_private_image(event.get("user_id"), uri)
            return path.name
        except Exception as e:
            print(f"[QQ] sticker failed: {type(e).__name__}: {e}", flush=True)
            return None

    def _deliver_plan(
        self,
        event: dict,
        plan: _QQReplyPlan,
        *,
        target_id,
        is_group: bool,
        quote_target=None,
        user_text: str,
    ) -> tuple[str, str | None, str | None, str]:
        """Deliver exactly what the plan requests and describe it for memory."""
        delivery_text = plan.text
        if plan.poke_only:
            delivery_text = (plan.text or "干嘛？")[:10]
        poke_eligible = (
            bool(plan.poke_requested)
            and not plan.wants_voice
            and not plan.sticker_intent
            and not is_group
        )
        poke_attempted = False
        if plan.poke_only and poke_eligible and self.pokes is not None:
            poke_attempted = True
            if self.pokes.try_outbound(event, requested=True):
                self._try_send_sticker(event, "", sent_as="poke-only")
                return "poke-only", None, None, "（戳了对方一下）"

        sticker_only_attempted = False
        if plan.sticker_only and not plan.wants_voice:
            sticker_only_attempted = True
            sticker = self._try_send_sticker(
                event,
                plan.sticker_intent,
                sent_as="sticker-only-pending",
            )
            if sticker:
                if self.pokes is not None and not poke_attempted:
                    self.pokes.try_outbound(event, requested=False)
                delivered = f"（发送了表情包：{plan.sticker_intent}）"
                return "sticker-only", sticker, None, delivered

        sent_as = _send_reply(
            self.client,
            target_id,
            delivery_text,
            wants_voice=plan.wants_voice,
            is_group=is_group,
            cfg=self.cfg,
            reply_to_message_id=quote_target,
        )
        if plan.sticker_only:
            if not sticker_only_attempted:
                self._try_send_sticker(event, "", sent_as=sent_as)
            sticker = None
        else:
            sticker = self._try_send_sticker(
                event,
                plan.sticker_intent,
                sent_as=sent_as,
            )
        poked = False
        if self.pokes is not None and not poke_attempted:
            poked = self.pokes.try_outbound(
                event,
                requested=(
                    poke_eligible
                    and sent_as.startswith("text")
                    and sticker is None
                ),
            )
        reacted = None if sticker or poked else self._try_react(event, user_text)
        delivered = delivery_text
        if sticker:
            delivered += f"\n（随后发送了表情包：{plan.sticker_intent}）"
        if poked:
            delivered += "\n（随后戳了对方一下）"
            sent_as += "+poke"
        return sent_as, sticker, reacted, delivered

    def handle_event(self, event: dict, *, activity_observed: bool = False) -> None:
        if not isinstance(event, dict):
            return
        post_type = event.get("post_type")
        if post_type == "notice":
            if self.pokes is not None:
                self.pokes.handle_notice(event)
            return
        if post_type != "message":
            return
        if not activity_observed:
            self.observe_event(event)

        # Ignore echoes from the bot itself.
        sender = event.get("sender") or {}
        if sender.get("role") == "self":
            return
        self_id = qq_policy.qq_id_str(event.get("self_id"))
        user_id = qq_policy.qq_id_str(event.get("user_id"))
        if self_id and user_id == self_id:
            return

        msg_type = event.get("message_type")
        if msg_type == "private":
            self._handle_private(event)
        elif msg_type == "group":
            self._handle_group(event)

    def _handle_private(self, event: dict) -> None:
        user_id  = event.get("user_id")
        nickname = (event.get("sender") or {}).get("nickname") or ""
        text = self.client.extract_text(event.get("message"), event.get("raw_message") or "")
        if not text or text in ("[图片]", "[语音]"):
            print(f"[QQ] private from {user_id}: (non-text, skipped)", flush=True)
            return

        access = qq_config.load_access_lists()
        friends = self.client.get_friend_ids()
        ok, reason = qq_policy.allow_private_chat(
            user_id,
            owner_qq=self.cfg["owner_qq"],
            friend_ids=friends,
            whitelist=access["whitelist"],
            blacklist=access["blacklist"],
            super_users=access["super_users"],
        )
        if not ok:
            print(f"[QQ] private from {user_id} blocked ({reason})", flush=True)
            return

        print(f"[QQ] private ← {nickname or user_id}: {text[:80]}", flush=True)
        with _handler_lock:
            session = _ivy_session(self.shard)
            tier = qq_policy.context_tier(
                user_id,
                owner_qq=self.cfg["owner_qq"],
                super_users=access["super_users"],
            )
            if tier == "owner":
                plan = _reply_owner(
                    session,
                    text,
                    interaction_instruction=self._owner_interaction_instruction(),
                )
            else:
                sticker_instruction = self._sticker_instruction()
                plan = _reply_stranger(
                    session, self.shard, str(user_id), nickname, text,
                    channel_label="QQ",
                    privileged=(tier == "privileged"),
                    sticker_instruction=sticker_instruction,
                )
            delivered = plan.text
            try:
                quote_target = self._quote_target(event)
                sent_as, sticker, reacted, delivered = self._deliver_plan(
                    event,
                    plan,
                    target_id=user_id,
                    is_group=False,
                    quote_target=quote_target,
                    user_text=text,
                )
                print(
                    f"[QQ] private → {nickname or user_id} "
                    f"({sent_as}{'+sticker' if sticker and sent_as != 'sticker-only' else ''}"
                    f"{'+react' if reacted else ''}): {plan.text[:80]}",
                    flush=True,
                )
            except Exception as e:
                print(f"[QQ] send_private failed: {e}", flush=True)
            finally:
                try:
                    plan.finalize(delivered)
                except Exception as e:
                    print(f"[QQ] private memory finalize failed: {e}", flush=True)

    def _handle_group(self, event: dict) -> None:
        if not qq_policy.should_reply_in_group(
            message=event.get("message"),
            raw_message=event.get("raw_message") or "",
            bot_qq=self.cfg["bot_qq"],
            group_names=self.cfg["group_names"],
        ):
            return

        group_id   = event.get("group_id")
        user_id    = event.get("user_id")
        nickname   = (event.get("sender") or {}).get("nickname") or ""
        text = qq_policy.strip_leading_at_segments(
            event.get("message"),
            event.get("raw_message") or "",
            self.cfg["bot_qq"],
        )
        if not text:
            return

        access = qq_config.load_access_lists()
        friends = self.client.get_friend_ids()
        ok, reason = qq_policy.allow_private_chat(
            user_id,
            owner_qq=self.cfg["owner_qq"],
            friend_ids=friends,
            whitelist=access["whitelist"],
            blacklist=access["blacklist"],
            super_users=access["super_users"],
        )
        if not ok:
            print(f"[QQ] group msg from {user_id} blocked ({reason})", flush=True)
            return

        print(f"[QQ] group {group_id} ← {nickname}: {text[:80]}", flush=True)
        with _handler_lock:
            session = _ivy_session(self.shard)
            sticker_instruction = self._sticker_instruction()
            tier = qq_policy.context_tier(
                user_id,
                owner_qq=self.cfg["owner_qq"],
                super_users=access["super_users"],
                group_id=group_id,
                super_groups=access["super_groups"],
            )
            plan = _reply_group(
                session, self.shard, str(group_id), nickname, text,
                privileged=(tier == "privileged"),
                sticker_instruction=sticker_instruction,
            )
            delivered = plan.text
            try:
                quote_target = self._quote_target(event)
                sent_as, sticker, reacted, delivered = self._deliver_plan(
                    event,
                    plan,
                    target_id=group_id,
                    is_group=True,
                    quote_target=quote_target,
                    user_text=text,
                )
                print(
                    f"[QQ] group {group_id} → "
                    f"({sent_as}{'+sticker' if sticker and sent_as != 'sticker-only' else ''}"
                    f"{'+react' if reacted else ''}) {plan.text[:80]}",
                    flush=True,
                )
            except Exception as e:
                print(f"[QQ] send_group failed: {e}", flush=True)
            finally:
                try:
                    plan.finalize(delivered)
                except Exception as e:
                    print(f"[QQ] group history finalize failed: {e}", flush=True)
