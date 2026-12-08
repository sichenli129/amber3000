"""
webui_public/daemons/ — the long-running background threads.

Extracted from app.py in the 2026-07 refactor (step 5). Each module holds one
concern's loop(s); start_all() spins them up as daemon threads. They import
their deps from the neutral foundations (state / config / shard_web /
system_control / call_system / core / services) — never from app.py, so the
dependency arrow is one-way (app → daemons → foundations).

Modules:
  vision.py    vision_file_poller() + nav_bg_checker()  (WeChat OCR + red-dot nav)
  plaza.py     plaza_scheduler_loop()                   (Shard Plaza heartbeat)
  schedule.py  schedule_loop() + _fire_schedule_reminder() (Ivy's 日程 CALL)
  qq.py        run_qq_listener()                    (NapCat / OneBot QQ bridge)

start_all() is called once by app.start_runtime() at launch. Nothing runs on
import, so `import daemons` (or any submodule) stays side-effect-free.
"""

import threading

from daemons.vision import vision_file_poller, nav_bg_checker
from daemons.plaza import plaza_scheduler_loop
from daemons.schedule import schedule_loop
from daemons.qq import run_qq_listener


def start_all() -> None:
    """Spin up every background daemon thread. Call ONCE at launch."""
    for _target in (
        vision_file_poller,
        nav_bg_checker,
        plaza_scheduler_loop,
        schedule_loop,
        run_qq_listener,
    ):
        threading.Thread(target=_target, daemon=True).start()
