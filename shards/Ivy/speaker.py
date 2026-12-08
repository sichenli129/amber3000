import re
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from ivy_core import IvySession, client, IVY_CHAT_MODEL, ivy_api_temperature

_EMOTION_RE = re.compile(r'\[EMOTION:([^\]]+)\]')


def strip_emotion(text: str) -> tuple[str, str]:
    """Return (clean_text, emotion_name). Defaults to 'neutral' if tag absent."""
    m = _EMOTION_RE.search(text)
    emotion = m.group(1).strip() if m else "neutral"
    clean = _EMOTION_RE.sub("", text).strip()
    return clean, emotion


class Session:
    """
    Thin entry point for the Ivy shard.
    The web UI and cli.py both talk to this class only — never to core.py directly.
    """

    def __init__(self, owner_name: str = ""):
        self._session = IvySession(owner_name=owner_name)

    def get_reply(self, user_input: str, **kwargs) -> tuple[str, str, bool]:
        """
        Non-streaming reply. Returns (clean_text, emotion, diary_triggered).
        clean_text has the [EMOTION:...] tag already stripped.
        kwargs are forwarded to IvySession.get_reply (e.g. source="vision",
        contact_name="...") so callers don't need to reach past the facade.
        If source is not given, defaults to "terminal" (non-streaming path).
        """
        kwargs.setdefault("source", "terminal")
        raw, diary_triggered = self._session.get_reply(user_input, **kwargs)
        clean, emotion = strip_emotion(raw)
        return clean, emotion, diary_triggered

    def prepare_turn(self, user_input: str, **kwargs) -> dict:
        """Build the turn for streaming callers (web UI).

        Augments the dict returned by IvySession.prepare_turn with the
        client/model/temperature the caller needs to make the API call —
        so the web UI doesn't need to know whether Ivy or another shard is
        active, it just uses turn['client'].chat.completions.create(...)
        with turn['model'] / turn['temperature'].
        """
        turn = self._session.prepare_turn(user_input, **kwargs)
        turn["client"]      = client
        turn["model"]       = IVY_CHAT_MODEL
        turn["temperature"] = ivy_api_temperature(0.9)
        return turn

    def get_llm_runtime(self) -> dict:
        """Return transport settings without constructing Ivy's private prompt.

        Quarantined external-contact paths use this accessor so they can call
        the same backend without touching Amber, owner history, or Ivy internals.
        """
        return {
            "client": client,
            "model": IVY_CHAT_MODEL,
            "temperature": ivy_api_temperature(0.9),
        }

    def get_last_activity_at(self):
        """Expose Ivy's owner-activity anchor without exposing mutable session state."""
        return self._session.get_last_activity_at()

    def finish_turn(self, user_message, full_text, *,
                    user_sent_at, reply_done_at, is_owner=True,
                    owner_activity=False,
                    **_ignored) -> bool:
        """Passthrough for streaming callers (web UI). **_ignored swallows any
        kwargs the web UI passes that are generic-shard-specific (e.g.
        matched_kw) — IvySession doesn't expect them, so we filter."""
        return self._session.finish_turn(
            user_message, full_text,
            user_sent_at  = user_sent_at,
            reply_done_at = reply_done_at,
            is_owner      = is_owner,
            owner_activity = owner_activity,
        )
