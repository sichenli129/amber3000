"""
core/im/qq_listener.py — WebSocket listener for NapCat OneBot events.

Runs forever in a daemon thread (reconnects on drop). Dispatches message and
notice events to QQHandler and starts its optional idle initiative.
"""

from __future__ import annotations

import json
import threading
import time

from core.im.qq_config import load_qq_config
from core.im.qq_handler import QQHandler
from core.im.onebot_client import OneBotClient

# Optional request inbox. Import/initialization failure must not disable chat.
try:
    from core.im.qq_event_service import QQEventInbox
except Exception as e:
    QQEventInbox = None
    print(f"[QQ events] module unavailable; message chat unaffected: {e}", flush=True)

try:
    import websocket  # websocket-client
    _WS_OK = True
except ImportError:
    _WS_OK = False


def _ws_url(cfg: dict) -> str:
    url = cfg["ws_url"]
    token = cfg.get("ws_token") or ""
    if not token:
        return url
    sep = "&" if "?" in url else "?"
    return f"{url}{sep}access_token={token}"


def run_qq_listener() -> None:
    """Entry point for daemons/qq.py — blocks forever with auto-reconnect."""
    if not _WS_OK:
        print("[QQ] websocket-client not installed — listener off", flush=True)
        return

    cfg = load_qq_config()
    if cfg is None:
        print("[QQ] disabled (no qq section in secrets.json)", flush=True)
        return

    client  = OneBotClient(cfg["http_url"], cfg["http_token"])
    handler = QQHandler(cfg, client)
    handler.start_background_tasks()
    event_inbox = None
    if cfg.get("event_inbox_enabled", True) and QQEventInbox is not None:
        try:
            event_inbox = QQEventInbox(config=cfg)
        except Exception as e:
            print(f"[QQ events] startup failed; message chat unaffected: {e}", flush=True)
    url     = _ws_url(cfg)

    print(f"[QQ] listener starting — WS {cfg['ws_url']}  HTTP {cfg['http_url']}", flush=True)

    def on_message(ws, message):
        try:
            event = json.loads(message)
        except Exception:
            return
        # Observe every message synchronously, including non-triggering group
        # chatter, before LLM workers race. This powers situational quote replies.
        if event.get("post_type") == "message":
            handler.observe_event(event)
        # Handle in a worker thread so LLM latency doesn't block WS ping/pong.
        def _work():
            try:
                if event.get("post_type") == "request":
                    if event_inbox is not None:
                        event_inbox.ingest(event)
                    return
                handler.handle_event(event, activity_observed=True)
            except Exception as e:
                scope = "events" if event.get("post_type") == "request" else "handler"
                print(f"[QQ {scope}] error: {type(e).__name__}: {e}", flush=True)
        post_type = event.get("post_type")
        thread_name = {
            "request": "qq-request",
            "notice": "qq-notice",
        }.get(post_type, "qq-msg")
        threading.Thread(target=_work, daemon=True, name=thread_name).start()

    def on_error(ws, error):
        if error:
            print(f"[QQ] WS error: {error}", flush=True)

    def on_close(ws, close_status_code, close_msg):
        print(f"[QQ] WS closed ({close_status_code}) — reconnecting in 5s", flush=True)

    while True:
        try:
            ws_app = websocket.WebSocketApp(
                url,
                on_message=on_message,
                on_error=on_error,
                on_close=on_close,
            )
            ws_app.run_forever(ping_interval=30, ping_timeout=20)
        except Exception as e:
            print(f"[QQ] WS loop crashed: {e}", flush=True)
        time.sleep(5)


def start_qq_listener_thread() -> None:
    """Optional helper — same as threading.Thread(target=run_qq_listener).start()."""
    threading.Thread(target=run_qq_listener, name="qq-listener", daemon=True).start()
