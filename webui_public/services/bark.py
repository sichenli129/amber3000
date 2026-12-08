"""
services/bark.py — Bark push notifications to the owner's iPhone.

Extracted from app.py (2026-07, refactor step 2). _bark_call() sends a push via
the Bark app; tapping it opens the /call page (Cloudflare tunnel URL if TUNNEL_URL
is set by run.bat, else localhost). Key: secrets.json → bark.device_token.
"""

import os

from secrets_util import load_secrets


def _bark_call(title: str = "茶晓茵", body: str = "小叶在呼叫你～", sound: str = "alarm"):
    """Send a Bark push notification to owner's iPhone.
    Tapping the notification opens the /call page via the Cloudflare tunnel URL."""
    import urllib.request, urllib.parse
    try:
        secrets = load_secrets()
        token   = (secrets.get("bark") or {}).get("device_token", "").strip()
        if not token:
            print("[BARK] device_token not set in secrets.json", flush=True)
            return False

        # Build tap-action URL: use Cloudflare tunnel if available, else localhost
        tunnel  = os.environ.get("TUNNEL_URL", "").strip().rstrip("/")
        call_url = (tunnel or "http://localhost:5000") + "/call"

        params = urllib.parse.urlencode({
            "sound": sound,
            "level": "timeSensitive",
            "url":   call_url,
        })
        api_url = (
            f"https://api.day.app/{token}"
            f"/{urllib.parse.quote(title, safe='')}"
            f"/{urllib.parse.quote(body, safe='')}"
            f"?{params}"
        )
        req = urllib.request.Request(api_url)
        with urllib.request.urlopen(req, timeout=10) as r:
            result = r.read().decode()
            print(f"[BARK] sent → {call_url} | {result}", flush=True)
            return True
    except Exception as e:
        print(f"[BARK ERROR] {e}", flush=True)
        return False
