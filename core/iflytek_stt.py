"""Shared iFlytek (讯飞) 语音听写流式版 client.

Used by BOTH:
  - the web STT endpoint (webui_public/app.py /api/stt — push-to-talk on /call, /pet)
  - the LISTEN module (skills_public/listen/listener.py — continuous mic)

Keeping the WebSocket client here (not in app.py) means there is one place to
maintain the 讯飞 protocol, and both callers stay engine-agnostic. No Flask, no
shard imports — pure protocol + a couple of audio helpers.

Audio in: raw PCM s16le, 16 kHz, mono (what 讯飞 IAT expects).
  - app.py transcodes browser webm/mp4 → PCM via ffmpeg, then calls transcribe_pcm.
  - listener.py hands float32 numpy segments → float32_to_pcm16 → transcribe_pcm.
"""

import json
import time
import base64
import threading

DEFAULT_HOST   = "iat-api.xfyun.cn"
DEFAULT_PATH   = "/v2/iat"
FRAME_BYTES    = 1280     # 40 ms @ 16 kHz / 16-bit / mono
FRAME_INTERVAL = 0.005    # seconds between frames; recorded audio can burst fast
WS_TIMEOUT_S   = 25


def float32_to_pcm16(audio):
    """Convert a float32 numpy array in [-1, 1] (16 kHz mono) → PCM s16le bytes."""
    import numpy as np
    a = np.clip(np.asarray(audio, dtype="float32").flatten(), -1.0, 1.0)
    return (a * 32767.0).astype("<i2").tobytes()


def _auth_url(api_key, api_secret, host, path):
    """Build the signed wss:// URL (HMAC-SHA256 over host / date / request-line)."""
    import hmac, hashlib, datetime as _dt
    from wsgiref.handlers import format_date_time
    from time import mktime
    from urllib.parse import urlencode

    date = format_date_time(mktime(_dt.datetime.now().timetuple()))
    signature_origin = f"host: {host}\ndate: {date}\nGET {path} HTTP/1.1"
    signature = base64.b64encode(
        hmac.new(api_secret.encode("utf-8"), signature_origin.encode("utf-8"), hashlib.sha256).digest()
    ).decode("utf-8")
    authorization_origin = (
        f'api_key="{api_key}", algorithm="hmac-sha256", '
        f'headers="host date request-line", signature="{signature}"'
    )
    authorization = base64.b64encode(authorization_origin.encode("utf-8")).decode("utf-8")
    query = urlencode({"authorization": authorization, "date": date, "host": host})
    return f"wss://{host}{path}?{query}"


def transcribe_pcm(pcm, app_id, api_key, api_secret,
                   host=DEFAULT_HOST, path=DEFAULT_PATH, frame_interval=FRAME_INTERVAL):
    """Stream PCM to 讯飞 IAT over WebSocket; return the concatenated transcript.

    Raises RuntimeError on an iflytek error code or transport failure."""
    import websocket  # pip install websocket-client
    if not pcm:
        return ""

    url   = _auth_url(api_key, api_secret, host, path)
    parts = []
    err   = {}
    done  = threading.Event()

    def on_message(ws, message):
        try:
            data = json.loads(message)
            if data.get("code") != 0:
                err["msg"] = f'iflytek {data.get("code")}: {data.get("message")}'
                ws.close()
                return
            d = data.get("data") or {}
            for w in (d.get("result") or {}).get("ws", []):
                for cw in w.get("cw", []):
                    parts.append(cw.get("w", ""))
            if d.get("status") == 2:
                ws.close()
        except Exception as e:
            err["msg"] = str(e)
            ws.close()

    def on_error(ws, error):
        err["msg"] = str(error)
        done.set()

    def on_close(ws, *_a):
        done.set()

    def on_open(ws):
        def run():
            total = len(pcm)
            i     = 0
            first = True
            while i < total:
                chunk = pcm[i:i + FRAME_BYTES]
                i += FRAME_BYTES
                frame = {"data": {"status":   0 if first else 1,
                                  "format":   "audio/L16;rate=16000",
                                  "encoding": "raw",
                                  "audio":    base64.b64encode(chunk).decode()}}
                if first:
                    frame["common"]   = {"app_id": app_id}
                    frame["business"] = {"language": "zh_cn", "domain": "iat",
                                         "accent": "mandarin", "vad_eos": 3000}
                    first = False
                ws.send(json.dumps(frame))
                if frame_interval > 0:
                    time.sleep(frame_interval)
            # explicit end-of-stream frame
            ws.send(json.dumps({"data": {"status": 2, "format": "audio/L16;rate=16000",
                                         "encoding": "raw", "audio": ""}}))
        threading.Thread(target=run, daemon=True).start()

    ws = websocket.WebSocketApp(url, on_open=on_open, on_message=on_message,
                                on_error=on_error, on_close=on_close)
    threading.Thread(target=ws.run_forever, daemon=True).start()
    done.wait(timeout=WS_TIMEOUT_S)
    try:
        ws.close()
    except Exception:
        pass
    if err:
        raise RuntimeError(err["msg"])
    return "".join(parts).strip()
