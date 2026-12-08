"""
webui_public/routes/ — Flask blueprints, one file per concern.

Each module here defines a Blueprint (`bp`) carrying a group of related routes,
registered onto the app in app.py (and, after step 4i, inside create_app()).
Blueprints import their dependencies from the neutral foundation modules —
config / state / shard_web / services — never from app.py, so registration
can't create a circular import.

Blueprints (added incrementally during the 2026-07 refactor):
  assets.py      static-ish serving: /ping, portraits, logs, farewell          [step 4c]
  companion.py   companion state + sessions + chat-history + /api/switch-shard  [step 4c/4h]
  chat.py        POST /api/chat — the streaming SSE reply (the heart)           [step 4d]
  agent.py       POST /api/task(/approve) — agent loop + confirm gate           [step 4d]
  tts.py         POST /api/tts — Fish Audio                                     [step 4e]
  stt.py         POST /api/stt — 讯飞 / faster-whisper                          [step 4e]
  call.py        /call + /api/call-reason + /api/call-notify                    [step 4e]
  pet.py         /pet + /api/device                                            [step 4f]
  plaza.py       /plaza + /api/plaza/{feed,spark,post,auto}                     [step 4g]
  system.py      /api/vision/* + /api/listen/* + /api/mcp/* (engines in         [step 4h]
                 system_control.py)
  schedule.py    /api/schedule{,/add,/remove} (firing daemon stays in app.py)   [step 4h]
  qq.py          GET/POST /api/qq/access — QQ whitelist/blacklist editor         [2026-07]
  qq_events.py   authenticated QQ request inbox + accept/reject decisions        [2026-07]
  pages.py       /login + /logout + / (the auth-gated HTML entry pages)         [step 4h]
"""
