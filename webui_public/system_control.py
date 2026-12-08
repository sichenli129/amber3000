"""
system_control.py — start/stop engines for Vision (WeChat OCR + nav), Listen
(PULSE), and MCP skills. The "control" layer, mirroring call_system.py.

Extracted from app.py (2026-07, refactor step 4h). These functions are the
shared engine that BOTH the routes and the background daemons drive:
  • routes/system.py  — the /api/vision, /api/listen, /api/mcp endpoints call
    _start_*/_stop_* and _init_mcp on the owner's button press.
  • app.py daemons     — the vision file-poller (still in app.py until step 5)
    calls _push_vision_feed + _stop_vision_web.

Foundations only (state/config/shard_web/services.stt/core) — never imports app,
so route registration + daemon wiring can't go circular. Rebound flags on
`state` (state._vision_active, state._listen_active, …) are accessed as state.*;
the locks/feeds/Events are mutated in place through the import-only names.
"""

import os
import sys
import time
import threading
import subprocess

import state
from state import (
    _vision_enabled, _VISION_FEED_LOCK, _VISION_FEED, _VISION_FEED_MAX,
    _listen_stop_event, _LISTEN_FEED_LOCK, _LISTEN_FEED, _LISTEN_FEED_MAX,
    _MCP_LOCK, _MCP_STATUS,
)
from config import (
    LISTEN_DIR, WECHAT_CHAT_DIR, WECHAT_NAV_DIR,
    WATCHER_SCRIPT, DOT_WATCHER_SCRIPT, WATCHER_READY_PATH,
)
from shard_web import _AMBER_CFG
from services.stt import _iflytek_config, _iflytek_transcribe
from core import iflytek_stt as _iflytek_stt


# ══════════════════════════════════════════════════════════════════════════════
# Vision / nav (WeChat OCR + red-dot navigation)
# ══════════════════════════════════════════════════════════════════════════════

def _push_vision_feed(entry: dict):
    with _VISION_FEED_LOCK:
        _VISION_FEED.append(entry)
        if len(_VISION_FEED) > _VISION_FEED_MAX:
            _VISION_FEED.pop(0)


def _start_vision_web() -> str:
    if state._vision_active:
        return "视觉模块已在运行。"
    try:
        python_exe = (
            _AMBER_CFG
            .get("vision_skills", {})
            .get("chat_watcher", {})
            .get("python_executable", sys.executable)
        )
        state._vision_process = subprocess.Popen(
            [python_exe, WATCHER_SCRIPT],
            cwd=WECHAT_CHAT_DIR,
        )
        state._dot_watcher_process = subprocess.Popen(
            [python_exe, DOT_WATCHER_SCRIPT],
            cwd=WECHAT_NAV_DIR,
        )
        state._vision_active = True
        _vision_enabled.set()
        print(f"[视觉模块] 已启动（PID {state._vision_process.pid}）")
        print(f"[Nav] 红点监控已启动（PID {state._dot_watcher_process.pid}）")
        return f"视觉模块已启动（PID {state._vision_process.pid}）"
    except Exception as e:
        print(f"[视觉模块] 启动失败: {e}")
        return f"启动失败: {e}"


def _stop_vision_web() -> str:
    if not state._vision_active:
        return "视觉模块未在运行。"
    try:
        if state._vision_process and state._vision_process.poll() is None:
            state._vision_process.terminate()
            state._vision_process.wait(timeout=5)
        if state._dot_watcher_process and state._dot_watcher_process.poll() is None:
            state._dot_watcher_process.terminate()
            state._dot_watcher_process.wait(timeout=5)
    except Exception as e:
        print(f"[视觉模块] 停止时异常: {e}")
    finally:
        state._vision_active        = False
        state._vision_process       = None
        state._dot_watcher_process  = None
        state._watcher_was_ready    = False
        _vision_enabled.clear()
        try:
            os.remove(WATCHER_READY_PATH)
        except OSError:
            pass
    print("[视觉模块] 已停止")
    return "视觉模块已停止。"


# ══════════════════════════════════════════════════════════════════════════════
# Listen (PULSE) — local mic → STT → chat panel
# ══════════════════════════════════════════════════════════════════════════════

def _start_listen_web() -> str:
    if state._listen_active:
        return "PULSE 已在运行。"

    if LISTEN_DIR not in sys.path:
        sys.path.insert(0, LISTEN_DIR)

    try:
        from listener import listen_loop
    except ImportError as e:
        return (
            f"PULSE 导入失败: {e}\n"
            "请确认已在 Flask 环境中安装: pip install faster-whisper sounddevice torch"
        )

    def _on_transcription(text: str):
        """Called by listener thread each time a complete utterance is detected.
        Pushes the transcribed text to the feed — the frontend picks it up,
        shows it as a system message, then routes it through sendMessage() →
        /api/chat SSE so Ivy's reply streams into the chat panel normally.
        We do NOT call get_reply() here to avoid double responses."""
        with _LISTEN_FEED_LOCK:
            _LISTEN_FEED.append({"type": "user", "text": text, "ts": time.strftime("%H:%M:%S")})
            if len(_LISTEN_FEED) > _LISTEN_FEED_MAX:
                _LISTEN_FEED.pop(0)

    # Inject 讯飞 as the LISTEN transcription engine when keys are present;
    # otherwise listen_loop falls back to the local whisper model. Each VAD
    # segment (float32 @ 16k mono) → PCM → shared 讯飞 client.
    _cfg = _iflytek_config()
    if _cfg:
        _app_id, _api_key, _api_secret = _cfg
        def _iflytek_segment(audio_np):
            pcm = _iflytek_stt.float32_to_pcm16(audio_np)
            return _iflytek_transcribe(pcm, _app_id, _api_key, _api_secret)
        _transcribe_fn = _iflytek_segment
        print("[PULSE] STT 引擎已选择: 讯飞", flush=True)
    else:
        _transcribe_fn = None
        print("[PULSE] STT 引擎已选择: 本地 whisper (未配置讯飞)", flush=True)

    def _listen_thread():
        try:
            listen_loop(
                on_transcription = _on_transcription,
                stop_event       = _listen_stop_event,
                transcribe_fn    = _transcribe_fn,
            )
        except Exception as e:
            import traceback as _tb
            print(f"[PULSE] 监听线程异常: {e}")
            _tb.print_exc()
        finally:
            state._listen_active = False
            print("[PULSE] 线程已退出")

    _listen_stop_event.clear()
    state._listen_active = True
    threading.Thread(target=_listen_thread, daemon=True).start()
    print("[PULSE] 已启动")
    return "PULSE 已启动。"


def _stop_listen_web() -> str:
    if not state._listen_active:
        return "PULSE 未在运行。"
    _listen_stop_event.set()
    state._listen_active = False
    print("[PULSE] 已停止")
    return "PULSE 已停止。"


# ══════════════════════════════════════════════════════════════════════════════
# MCP (Model Context Protocol) skills — load tools into the agent_tools registry
# ══════════════════════════════════════════════════════════════════════════════

def _init_mcp():
    """(Re)load MCP servers into the tool registry. Non-fatal by design: a
    broken MCP layer must never stop the web UI from serving Ivy."""
    try:
        from core import mcp_client
    except Exception as e:
        print(f"[MCP] client unavailable: {e}", flush=True)
        with _MCP_LOCK:
            _MCP_STATUS.update({"loaded": False, "servers": {}, "tools": {},
                                "error": str(e)})
        return {"ok": False, "error": str(e)}
    try:
        result = mcp_client.load_mcp_servers(on_log=lambda m: print(m, flush=True))
        with _MCP_LOCK:
            _MCP_STATUS["loaded"]  = result.get("ok", False)
            _MCP_STATUS["servers"] = result.get("servers", {})
            _MCP_STATUS["tools"]   = mcp_client.list_mcp_tools()
            _MCP_STATUS.pop("error", None)
        return result
    except Exception as e:
        print(f"[MCP] load failed: {e}", flush=True)
        with _MCP_LOCK:
            _MCP_STATUS.update({"loaded": False, "error": str(e)})
        return {"ok": False, "error": str(e)}
