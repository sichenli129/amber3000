"""
memory_context.py — Memory v2 recall as one more ambient turn-context injector.

The ONLY chat-side file that may touch Memory v2 (a guard test enforces it,
tests/test_memory_v2_amber.py). It is a thin door: every rule (which channels,
the on/off/shadow mode, health, never blocking chat) lives behind it in
core/memory_v2/chat_recall.py.

  _memory_recall_msg(shard, user_message, source)   a system message with the
      few stored memories relevant to this message, or None. Read-only: writes
      no memory, touches no shard file. `source` is the chat route's own value:
      "" = the web text chat (the only channel that gets recall in Stage 6);
      "call" / "pet" and anything else get None.
  warm_up_memory()   start loading the embedding model in the background at
      boot (only when the owner switched chat recall on); returns at once.

Both never raise: a Memory v2 problem must never break a chat turn.
"""

from core.memory_v2.chat_recall import get_service


def _memory_recall_msg(shard_name: str, user_message: str, source: str = "") -> dict | None:
    try:
        text = get_service().recall_for_turn(
            shard_name, user_message, channel=source or "web")
    except Exception:
        return None
    return {"role": "system", "content": text} if text else None


def warm_up_memory() -> None:
    try:
        get_service().warm_up()
    except Exception:
        pass
