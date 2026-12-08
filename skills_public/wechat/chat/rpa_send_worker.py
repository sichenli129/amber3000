"""
Minimal entry point: reads text from argv[1] and calls send_to_wechat.
Launched as a subprocess by main.py using the ivy_3 Python.
"""
import sys
import os

from pathlib import Path
_chat_dir = str(Path(__file__).resolve().parent)
if _chat_dir not in sys.path:
    sys.path.insert(0, _chat_dir)

if len(sys.argv) < 2:
    print("[RPA worker] 没有收到文本参数，退出。")
    sys.exit(1)

text = sys.argv[1]

from rpa_sender import send_to_wechat
ok = send_to_wechat(text)
sys.exit(0 if ok else 1)
