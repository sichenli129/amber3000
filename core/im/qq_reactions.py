"""Conservative, ephemeral policy for reacting to incoming QQ messages.

The LLM still writes the reply.  This module only decides whether a clearly
emotional incoming message also deserves a native QQ emoji reaction.  State is
process-local and bounded; no contact history or shard memory is written here.
"""

from __future__ import annotations

from collections import OrderedDict, deque
import random
import re
import threading
from typing import Callable


# NapCat accepts decimal Unicode code points as emoji_id values (emoji type 2).
REACTION_EMOJI_IDS = {
    "heart": "10084",       # ❤ U+2764
    "joy": "128514",        # 😂 U+1F602
    "cry": "128557",        # 😭 U+1F62D
    "mind_blown": "129327", # 🤯 U+1F92F
}

_URL_OR_CODE_RE = re.compile(r"https?://|```|`[^`]+`", re.IGNORECASE)
_CANDIDATE_RULES = (
    (
        "heart",
        re.compile(r"爱你|喜欢你|想你|抱抱|么么|亲亲|❤|❤️|💕|💗|💖", re.IGNORECASE),
    ),
    (
        "joy",
        re.compile(r"哈哈|笑死|笑疯|绷不住|乐死|hh+h*|lol|😂|🤣", re.IGNORECASE),
    ),
    (
        "mind_blown",
        re.compile(r"卧槽|震惊|居然|真的假的|天啊|不会吧|离谱|omg|🤯|😱", re.IGNORECASE),
    ),
    (
        "cry",
        re.compile(r"呜呜|哭了|哭死|难过|委屈|破防|😭|😢", re.IGNORECASE),
    ),
)


def _candidate_for(text: str) -> str | None:
    """Return a semantic reaction candidate only for clear, compact signals."""
    content = str(text or "").strip()
    if not content or len(content) > 160 or _URL_OR_CODE_RE.search(content):
        return None
    for name, pattern in _CANDIDATE_RULES:
        if pattern.search(content):
            return name
    return None


class QQReactionPolicy:
    """Bounded per-conversation reaction gate.

    A message first needs an unambiguous semantic candidate.  Randomness only
    decides whether to use that suitable reaction; it never chooses an unrelated
    emoji.  The rolling limits prevent streaks and periodic-looking behavior.
    """

    def __init__(
        self,
        *,
        chance: float = 0.35,
        random_value: Callable[[], float] | None = None,
        max_conversations: int = 256,
    ):
        self.chance = max(0.0, min(float(chance), 1.0))
        self._random_value = random_value or random.random
        self._max_conversations = max(1, int(max_conversations))
        self._history: OrderedDict[str, deque[str | None]] = OrderedDict()
        self._lock = threading.Lock()

    def choose(self, conversation_key: str, user_text: str) -> str | None:
        candidate = _candidate_for(user_text)
        key = str(conversation_key or "").strip()
        if not key:
            return None

        with self._lock:
            history = self._history.setdefault(key, deque(maxlen=10))
            self._history.move_to_end(key)
            while len(self._history) > self._max_conversations:
                self._history.popitem(last=False)
            chosen = None
            if (
                candidate is not None
                and (not history or history[-1] is None)
                and sum(item is not None for item in history) < 2
                and candidate not in list(history)[-5:]
                and self._random_value() < self.chance
            ):
                chosen = candidate
            history.append(chosen)

        return REACTION_EMOJI_IDS.get(chosen) if chosen else None
