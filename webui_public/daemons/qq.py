"""
webui_public/daemons/qq.py — QQ (NapCat / OneBot) background listener.

Started by daemons.start_all() when amber3000 boots. All logic lives in
core/im/; this file is only the thread entry point.
"""

from core.im.qq_listener import run_qq_listener
