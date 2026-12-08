"""amber3000's wiring for the portable memory_system package (Amber only).

memory_system/ is the universal appliance; this package is amber3000's
plumbing for it: where the files live (paths), the on/off switch (settings),
how actors are constructed (identity), and the owner's command line (cli).

Run the owner commands with:  python -m core.memory_v2 <command>

Chat boundary (Stage 6): chat reaches Memory v2 through exactly one door,
webui_public/memory_context.py, which calls chat_recall.py: read-only recall
for the owner's web text chat, as the shard's own agent. Nothing else in chat
(shards/, QQ, WeChat, call, pet, agent tools) may import this package or
memory_system. A test enforces it (tests/test_memory_v2_amber.py).
"""
