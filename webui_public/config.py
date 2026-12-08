"""
config.py — static paths + constants for the web UI.

Extracted from app.py (2026-07, refactor step 4a) as the foundation for the
routes/ blueprints: they need these path/auth constants, and importing them from
a neutral module (instead of app.py) avoids a circular import once blueprints
register themselves onto the app.

Everything here is a constant computed from this file's own location, so it's
identical whether app.py runs as a script or is imported. This module imports
only `os` + secrets_util — no app, no core, no state.
"""

import os

from secrets_util import load_secrets

# ── Core paths ─────────────────────────────────────────────────────────────────
BASE_DIR     = os.path.dirname(os.path.abspath(__file__))   # webui_public/
PROJECT_ROOT = os.path.dirname(BASE_DIR)                     # amber3000_v0.0.1/
SHARD_IVY    = os.path.join(PROJECT_ROOT, "shards", "Ivy")
EMOTIONS_DIR = os.path.join(SHARD_IVY, "emotions")

# ── Skill paths (WeChat vision + PULSE listen) ────────────────────────────────
LISTEN_DIR         = os.path.join(PROJECT_ROOT, "skills_public", "listen")
_WECHAT_DIR        = os.path.join(PROJECT_ROOT, "skills_public", "wechat")
WECHAT_CHAT_DIR    = os.path.join(_WECHAT_DIR, "chat")
WECHAT_NAV_DIR     = os.path.join(_WECHAT_DIR, "nav")
WATCHER_SCRIPT     = os.path.join(WECHAT_CHAT_DIR, "watcher.py")
DOT_WATCHER_SCRIPT = os.path.join(WECHAT_NAV_DIR,  "dot_watcher.py")
WATCHER_READY_PATH = os.path.join(WECHAT_CHAT_DIR, "watcher_ready.json")
LATEST_MSG_PATH    = os.path.join(WECHAT_CHAT_DIR, "latest_message.json")

# ── Auth + server ──────────────────────────────────────────────────────────────
# PASSCODE + SECRET_KEY moved into secrets.json (gitignored) — secrets hardening
# 2026-07. Fallbacks keep the app bootable when the "web" section is absent:
#   passcode   → "amber" (printed warning: configure secrets.json)
#   secret_key → random per boot (sessions won't survive a restart until set)
_WEB_SECRETS = load_secrets().get("web", {})

PASSCODE   = (_WEB_SECRETS.get("passcode") or "").strip()
SECRET_KEY = (_WEB_SECRETS.get("secret_key") or "").strip()

if not PASSCODE:
    PASSCODE = "amber"
    print('[警告] secrets.json 缺少 "web".passcode — 临时口令为 "amber"，请尽快配置。')
if not SECRET_KEY:
    SECRET_KEY = os.urandom(24).hex()
    print('[警告] secrets.json 缺少 "web".secret_key — 本次启动使用随机值（重启后登录态失效）。')

PORT = 5000
