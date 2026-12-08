"""
core/pet_body.py — drive the AMBER PET physical body (ESP-Claw device).

Phase 1 of the face-mirror (2026-07): every time a shard emits an
[EMOTION:xxx] tag, the pendant's 320x240 screen switches to the matching
pixel-grid face. The face itself is rendered ON the device by
/system/skills/amber_pet_face/scripts/pet_face.lua (baked into our custom
firmware); this module just tells the device WHICH face, via the MCP tool
lua.run_script_async (exclusive="display", replace=true → each new emotion
takes the screen over from the previous one and keeps animating).

QUARANTINE RULE (same as core/mcp_sse.py): all device-driving logic lives
HERE. The web UI touches it at exactly one point (routes/chat.py calls
mirror_reply after each reply); the agent layer exposes it as one native
tool (pet_face in core/agent_tools.py). Delete this file + those two lines
and the pet body is gone.

Design notes:
  • Fire-and-forget: mirror_reply() never blocks a chat turn and never
    raises. If the pendant is off Wi-Fi the thread times out silently.
  • Latest-wins: if emotions arrive faster than the device answers, we
    skip straight to the newest one instead of queueing a face slideshow.
  • Config comes from the existing mcp_servers.json "amber_pet" entry
    (url / transport / disabled) — one source of truth with the SKILLS
    bridge. "disabled": true turns this module into a no-op.
  • The device's MCP server (espressif mcp-c-sdk) requires EVERY declared
    property to be present in a tool call, so we always send all six
    params of lua.run_script_async — see the Invalid-params bug notes in
    core/mcp_client.py.
"""

import json
import os
import re
import threading

from core import mcp_sse

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_MCP_CONFIG   = os.path.join(_PROJECT_ROOT, "mcp_servers.json")
_SERVER_KEY   = "amber_pet"

#: script baked into the custom firmware's /system partition
_FACE_SCRIPT = "/system/skills/amber_pet_face/scripts/pet_face.lua"

#: emotions pet_face.lua knows (pet_faces.js EMOTIONS: 16 shard + sleepy)
EMOTIONS = {
    "angry", "comforting", "confused", "flustered", "focus", "happy",
    "neutral", "proud", "sad", "shy", "skeptical", "smug",
    "speechless", "surprised", "thinking", "worried", "sleepy",
}

_EMOTION_RE = re.compile(r"\[EMOTION:(\w+)\]", re.IGNORECASE)

_CALL_TIMEOUT_SEC = 8.0

# latest-wins state: _want holds the newest requested emotion; the single
# in-flight worker keeps sending until the device shows _want.
_lock    = threading.Lock()
_want    = None       # newest requested emotion (None = nothing pending)
_shown   = None       # last emotion the device confirmed
_running = False      # a worker thread is alive


def _load_cfg():
    """Return the amber_pet entry from mcp_servers.json, or None if the
    entry is missing/disabled/not a network transport."""
    try:
        with open(_MCP_CONFIG, "r", encoding="utf-8") as f:
            cfg = (json.load(f).get("mcpServers") or {}).get(_SERVER_KEY)
    except Exception:
        return None
    if not cfg or cfg.get("disabled") or not mcp_sse.is_sse_cfg(cfg):
        return None
    return cfg


def _call_show_face(cfg, emotion: str) -> str:
    """One blocking MCP call: start/replace the pet_face async job."""
    params = mcp_sse.params_from_cfg(cfg)

    async def _go(session):
        return await session.call_tool("lua.run_script_async", {
            "path":       _FACE_SCRIPT,
            "args":       json.dumps({"emotion": emotion}),
            "timeout_ms": "0",          # run until replaced
            "name":       "pet_face",
            "exclusive":  "display",    # own the screen (kicks the emote engine)
            "replace":    "true",       # newest emotion wins
        })

    result = mcp_sse.run(params, _go, _CALL_TIMEOUT_SEC)
    texts = [c.text for c in (result.content or []) if getattr(c, "text", None)]
    return "\n".join(texts) or "(no output)"


def _worker():
    """Drain _want → device until nothing new arrived while we were busy."""
    global _want, _shown, _running
    while True:
        with _lock:
            emotion = _want
            _want = None
            if emotion is None or emotion == _shown:
                if _want is None:
                    _running = False
                    return
                continue
        cfg = _load_cfg()
        if cfg is None:
            with _lock:
                _running = False
                _want = None
                return
        try:
            _call_show_face(cfg, emotion)
            with _lock:
                _shown = emotion
            print(f"[PET_BODY] face -> {emotion}", flush=True)
        except Exception as e:
            # Pendant off Wi-Fi / mid-reboot — drop silently, chat goes on.
            print(f"[PET_BODY] face '{emotion}' not delivered: {type(e).__name__}: {e}", flush=True)


def show_emotion(emotion: str, block: bool = False) -> str:
    """Show one face on the pendant.

    block=False (default): fire-and-forget via the latest-wins worker.
    block=True: do the MCP call inline and return the device's reply —
    used by the pet_face agent tool so Ivy sees success/failure.
    """
    global _want, _running
    emotion = (emotion or "").strip().lower()
    if emotion not in EMOTIONS:
        emotion = "neutral"

    if block:
        cfg = _load_cfg()
        if cfg is None:
            return "【宠物机身】amber_pet 未配置或已禁用（mcp_servers.json）——脸没有发出去。"
        try:
            out = _call_show_face(cfg, emotion)
        except Exception as e:
            return f"【宠物机身】连不上机身（可能不在 Wi-Fi 上）：{type(e).__name__}: {e}"
        global _shown
        with _lock:
            _shown = emotion
        return f"机身屏幕已切换到「{emotion}」的脸。设备回应：{out}"

    with _lock:
        _want = emotion
        if _running:
            return ""
        _running = True
    threading.Thread(target=_worker, daemon=True, name="pet-body-face").start()
    return ""


def mirror_reply(full_text: str) -> None:
    """Web-UI hook: parse the [EMOTION:xxx] tag out of a raw reply and
    mirror it onto the pendant. No tag / unknown tag → no change."""
    try:
        m = _EMOTION_RE.search(full_text or "")
        if not m:
            return
        emotion = m.group(1).lower()
        if emotion not in EMOTIONS:
            return
        show_emotion(emotion)
    except Exception:
        pass    # mirroring must never break a chat turn
