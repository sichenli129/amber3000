"""core/tag_parsing.py — pure tag parsers extracted from webui_public/app.py.

These lived inside app.py, which starts Flask + daemon threads the moment it is
imported — so they could not be unit-tested without booting the whole server.
Moved here UNCHANGED so both app.py and the test suite can import them cleanly.

Every function is pure: text in → parsed result out. No I/O, no globals, no Flask.
"""

import json
import re

# ── Call tags: [CALL] / [CALL_IN:N|note] ──────────────────────────────────────
_CALL_NOW_RE = re.compile(r'\[CALL\]', re.IGNORECASE)
_CALL_IN_RE  = re.compile(r'\[CALL_IN:(\d+)(?:\|([^\]]*))?\]', re.IGNORECASE)


def _scan_call_tags(text: str):
    """Scan reply text for [CALL] or [CALL_IN:N|note] tags.
    Strips the tags and returns (action, delay, note, clean_text).
    action: 'call_now' | 'call_later' | None
    Checks CALL_IN first (more specific) before CALL."""
    m = _CALL_IN_RE.search(text)
    if m:
        delay = int(m.group(1))
        note  = (m.group(2) or "").strip()
        clean = _CALL_IN_RE.sub("", text).strip()
        return "call_later", delay, note, clean
    if _CALL_NOW_RE.search(text):
        clean = _CALL_NOW_RE.sub("", text).strip()
        return "call_now", 0, "", clean
    return None, 0, "", text


# ── Post tag: [POST] / [POST:content] ─────────────────────────────────────────
_POST_RE = re.compile(r"\[POST(?::([^\]]*))?\]", re.IGNORECASE)


def _scan_post_tag(text: str):
    """Return (found, content, clean_text). `found` True if a [POST...] tag was
    present; `content` is the text inside [POST:...] (empty for bare [POST])."""
    m = _POST_RE.search(text or "")
    if not m:
        return False, "", text
    content = (m.group(1) or "").strip()
    clean = _POST_RE.sub("", text or "").strip()
    return True, content, clean


# ── Device switch tag: [DEVICE_SWITCH:ShardName] ──────────────────────────────
_DEVICE_SWITCH_RE = re.compile(r"\[DEVICE_SWITCH:([^\]]+)\]", re.IGNORECASE)


def _scan_device_switch_tag(text: str):
    """Return (found, target_shard, clean_text). Pet-only handler in app.py."""
    m = _DEVICE_SWITCH_RE.search(text or "")
    if not m:
        return False, "", text
    target = (m.group(1) or "").strip()
    clean = _DEVICE_SWITCH_RE.sub("", text or "").strip()
    return True, target, clean


# ── QQ voice tag: [QQ_VOICE] ─────────────────────────────────────────────────
_QQ_VOICE_RE = re.compile(r"\[QQ_VOICE\]", re.IGNORECASE)


def _scan_qq_voice_tag(text: str):
    """Return (requested, clean_text) for Ivy's QQ voice-delivery directive.

    Parsing stays independent of Fish Audio and NapCat so the QQ voice module can
    be disabled or removed without ever leaking the control tag to a user.
    """
    source = text or ""
    requested = _QQ_VOICE_RE.search(source) is not None
    return requested, _QQ_VOICE_RE.sub("", source).strip()


# ── QQ sticker tag: [QQ_STICKER:intent] ──────────────────────────────────────
_QQ_STICKER_RE = re.compile(r"\[QQ_STICKER:([a-z0-9_]+)\]", re.IGNORECASE)
_QQ_STICKER_ONLY_RE = re.compile(
    r"\[QQ_STICKER_ONLY:([a-z0-9_]+)\]",
    re.IGNORECASE,
)
_QQ_POKE_RE = re.compile(r"\[QQ_POKE\]", re.IGNORECASE)
_QQ_POKE_ONLY_RE = re.compile(r"\[QQ_POKE_ONLY\]", re.IGNORECASE)


def _scan_qq_sticker_tag(text: str):
    """Return (first_requested_intent, clean_text), stripping every tag.

    The sticker bank performs the allowlist check. Keeping this parser pure means
    stale or malformed model output never leaks a control tag to QQ or memory.
    """
    source = text or ""
    match = _QQ_STICKER_RE.search(source)
    requested = (match.group(1) if match else "").strip().lower()
    return requested, _QQ_STICKER_RE.sub("", source).strip()


def _scan_qq_sticker_only_tag(text: str):
    """Return (first_requested_intent, clean_text) for image-only delivery."""
    source = text or ""
    match = _QQ_STICKER_ONLY_RE.search(source)
    requested = (match.group(1) if match else "").strip().lower()
    return requested, _QQ_STICKER_ONLY_RE.sub("", source).strip()


def _scan_qq_poke_tags(text: str):
    """Return (requested, poke_only, clean_text) for QQ poke directives."""
    source = text or ""
    poke_only = bool(_QQ_POKE_ONLY_RE.search(source))
    clean = _QQ_POKE_ONLY_RE.sub("", source)
    requested = poke_only or bool(_QQ_POKE_RE.search(clean))
    clean = _QQ_POKE_RE.sub("", clean).strip()
    return requested, poke_only, clean


# ── Schedule tags: [SCHEDULE]<json>[/SCHEDULE] / [SCHEDULE_DEL:id] ─────────────
_SCHEDULE_RE     = re.compile(r"\[SCHEDULE\](.*?)\[/SCHEDULE\]", re.IGNORECASE | re.DOTALL)
_SCHEDULE_DEL_RE = re.compile(r"\[SCHEDULE_DEL:([^\]]+)\]", re.IGNORECASE)
_SCHED_TIME_RE   = re.compile(r"^(\d{1,2}):(\d{2})$")


def _norm_time(t: str):
    """Normalize 'H:MM'/'HH:MM' to zero-padded 'HH:MM' (must match strftime
    output so the daemon's compare works). Returns None if invalid."""
    m = _SCHED_TIME_RE.match((t or "").strip())
    if not m:
        return None
    h, mn = int(m.group(1)), int(m.group(2))
    return f"{h:02d}:{mn:02d}" if 0 <= h <= 23 and 0 <= mn <= 59 else None


def _scan_schedule_tags(text: str):
    """Return (adds: list[dict], dels: list[str], clean_text). Parses the
    [SCHEDULE] JSON-array add-blocks and [SCHEDULE_DEL:id] removals, strips both."""
    adds, dels = [], []
    clean = text or ""
    for m in _SCHEDULE_RE.finditer(clean):
        payload = re.sub(r"```(?:json)?", "", m.group(1)).replace("```", "").strip()
        try:
            data = json.loads(payload)
            if isinstance(data, dict):
                data = [data]
            if isinstance(data, list):
                adds.extend(d for d in data if isinstance(d, dict))
        except Exception as e:
            print(f"[schedule] [SCHEDULE] JSON parse failed: {e}", flush=True)
    clean = _SCHEDULE_RE.sub("", clean)
    for m in _SCHEDULE_DEL_RE.finditer(clean):
        dels.append(m.group(1).strip())
    clean = _SCHEDULE_DEL_RE.sub("", clean)
    return adds, dels, clean.strip()
