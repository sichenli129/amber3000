"""
daemons/vision.py — the WeChat VISION background threads.

Extracted from app.py (2026-07, refactor step 5). Two long-running loops:
  vision_file_poller()  polls latest_message.json (written by the OCR watcher)
                        and routes each incoming WeChat message to the right
                        shard via get_reply, replies over RPA, and persists
                        contact memory for non-owner contacts.
  nav_bg_checker()      every 3s, checks nav_signal.json for unconsumed red-dot
                        signals and jumps to that contact in WeChat.

Foundations only (state / config / shard_web / system_control) + the WeChat
skill modules (contact_memory / rpa_sender / nav_controller, imported lazily
from the skill dirs). Never imports app.py, so daemons ← foundations is one-way.
The start/stop ENGINES live in system_control.py; these loops just drive them.
"""

import os
import sys
import json
import time

import state
from state import (
    _vision_enabled, _session_lock, _COMPANION_LOCK, COMPANION_STATE,
)
from config import (
    WATCHER_READY_PATH, LATEST_MSG_PATH, WECHAT_CHAT_DIR, WECHAT_NAV_DIR,
)
from shard_web import (
    OWNER_WECHAT_NAME, _EMOTION_RE, _parse_reply, _get_active_session,
)
from system_control import _push_vision_feed, _stop_vision_web


def vision_file_poller():
    """Background thread: poll latest_message.json and route each incoming
    WeChat message to the appropriate shard via get_reply (blocking call).

    Routing rules:
      - contact == OWNER_WECHAT_NAME (YOUR_WECHAT_NAME) or empty
            → active shard's get_reply(); saved to that shard's memory_logs.json
      - any other contact
            → always Ivy's get_reply(source="vision"); saved to
              shards/Ivy/contacts/<contact>/conversation.json (10-round window)
    """
    while True:
        _vision_enabled.wait()

        # Wait until watcher overlay is dismissed and OCR has truly started.
        if not os.path.isfile(WATCHER_READY_PATH):
            if state._watcher_was_ready:
                state._watcher_was_ready = False
            time.sleep(0.5)
            continue

        # First time we see the ready file: flush any stale latest_message.json
        # left over from a previous vision session so we don't re-process it.
        if not state._watcher_was_ready:
            state._watcher_was_ready = True
            try:
                if os.path.isfile(LATEST_MSG_PATH):
                    with open(LATEST_MSG_PATH, "r", encoding="utf-8") as _f:
                        _stale = json.load(_f)
                    _stale["consumed"] = True
                    with open(LATEST_MSG_PATH, "w", encoding="utf-8") as _f:
                        json.dump(_stale, _f, ensure_ascii=False, indent=2)
            except Exception:
                pass

        try:
            if not os.path.isfile(LATEST_MSG_PATH):
                time.sleep(0.5)
                continue

            with open(LATEST_MSG_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)

            if data.get("consumed"):
                time.sleep(0.5)
                continue

            msg_text = (data.get("text") or "").strip()
            contact  = (data.get("contact_name") or "").strip()

            # Mark consumed immediately — prevents double-processing if we crash mid-reply.
            data["consumed"] = True
            with open(LATEST_MSG_PATH, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)

            if not msg_text:
                time.sleep(0.5)
                continue

            # Vision off keyword (owner can say this in WeChat to shut the module)
            if any(k in msg_text for k in ["关闭视觉", "停止监控"]):
                _stop_vision_web()
                _push_vision_feed({
                    "type": "reply", "contact": "系统",
                    "text": "视觉模块已关闭。", "ts": time.strftime("%H:%M:%S"),
                })
                time.sleep(0.5)
                continue

            _push_vision_feed({
                "type": "incoming", "contact": contact or "未识别",
                "text": msg_text,   "ts": time.strftime("%H:%M:%S"),
            })

            state._vision_responding = True
            try:
                is_owner_contact = (not contact or contact == OWNER_WECHAT_NAME)

                if is_owner_contact:
                    # Owner message → whichever shard is active; writes to memory_logs
                    with _session_lock:
                        _active = _get_active_session()
                        clean_reply, _emotion, _ = _active.get_reply(msg_text)
                    reply_shard = state._ACTIVE_SHARD
                    _, emotion_file = _parse_reply(
                        f" [EMOTION:{_emotion}]", reply_shard
                    )
                else:
                    # Non-owner contact → active shard (shard-agnostic).
                    # We call prepare_turn + LLM directly and skip finish_turn so
                    # memory_logs.json is NEVER written for third-party contacts.
                    # Contact history lives in shards/{active_shard}/contacts/{contact}/.
                    if WECHAT_NAV_DIR not in sys.path:
                        sys.path.insert(0, WECHAT_NAV_DIR)
                    from contact_memory import (
                        load_contact_history      as _load_hist,
                        format_history_for_prompt as _fmt_hist,
                    )
                    _history   = _load_hist(contact, shard_name=state._ACTIVE_SHARD)
                    _hist_text = _fmt_hist(_history)
                    if _hist_text:
                        _enriched = (
                            f"[微信·{contact}] 以下是你与该联系人的历史对话:\n"
                            f"{_hist_text}\n\n"
                            f"该联系人现在发来新消息: {msg_text}"
                        )
                    else:
                        _enriched = f"[微信·{contact}] 发来消息: {msg_text}"

                    with _session_lock:
                        _active_s = _get_active_session()
                        _turn     = _active_s.prepare_turn(_enriched, source="vision")
                        _vresp    = _turn["client"].chat.completions.create(
                            model       = _turn["model"],
                            messages    = _turn["messages"],
                            temperature = _turn["temperature"],
                            stream      = False,
                        )
                    _raw_reply = (_vresp.choices[0].message.content or "").strip()
                    # Extract emotion tag and strip it from the reply text.
                    _em = _EMOTION_RE.search(_raw_reply)
                    _emotion    = _em.group(1).lower() if _em else "neutral"
                    clean_reply = _EMOTION_RE.sub("", _raw_reply).strip()
                    reply_shard = state._ACTIVE_SHARD
                    _, emotion_file = _parse_reply(
                        f" [EMOTION:{_emotion}]", reply_shard
                    )

                if emotion_file:
                    with _COMPANION_LOCK:
                        COMPANION_STATE["emotion"] = emotion_file

                # Send the reply back to WeChat via RPA
                try:
                    if WECHAT_CHAT_DIR not in sys.path:
                        sys.path.insert(0, WECHAT_CHAT_DIR)
                    from rpa_sender import send_to_wechat
                    send_to_wechat(clean_reply)
                    print(f"[RPA] 已发送 → {contact or '未识别'}")
                except Exception as rpa_e:
                    print(f"[RPA] 发送失败: {rpa_e}")

                # For non-owner contacts, persist to contact memory (10-round window)
                if not is_owner_contact:
                    try:
                        if WECHAT_NAV_DIR not in sys.path:
                            sys.path.insert(0, WECHAT_NAV_DIR)
                        from contact_memory import save_contact_round
                        save_contact_round(
                            contact, msg_text, clean_reply,
                            shard_name=state._ACTIVE_SHARD,
                        )
                        print(f"[联系人记忆] 已保存 → shards/{state._ACTIVE_SHARD}/contacts/{contact}/")
                    except Exception as cm_e:
                        print(f"[联系人记忆] 保存失败: {cm_e}")

                _push_vision_feed({
                    "type": "reply", "contact": contact or "未识别",
                    "text": clean_reply, "ts": time.strftime("%H:%M:%S"),
                })

            except Exception as e:
                import traceback as _tb
                print(f"[视觉模块] 处理消息失败: {e}")
                _tb.print_exc()
            finally:
                state._vision_responding = False

        except Exception as e:
            import traceback as _tb
            print(f"[vision poller] 轮询循环异常: {e}")
            _tb.print_exc()

        time.sleep(0.5)


def nav_bg_checker():
    """Background thread: every 3 s, check nav_signal.json for unconsumed
    red-dot signals and jump to the contact in WeChat.
    Pauses if vision is inactive or a vision turn is currently in-flight."""
    while True:
        time.sleep(3)
        if not state._vision_active:
            continue
        if state._vision_responding:
            continue
        try:
            if WECHAT_NAV_DIR not in sys.path:
                sys.path.insert(0, WECHAT_NAV_DIR)
            from nav_controller import run_once_from_signal
            run_once_from_signal()
        except Exception as e:
            print(f"[Nav] 检查异常: {e}")
