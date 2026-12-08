"""Curated QQ sticker bank, selection policy, and prompt capability.

Files are owner-managed assets under assets/qq_stickers/<shard>/inbox.  A file
named ``speechless_02.gif`` belongs to intent ``speechless``; a file named
``angry_hurry_up_04.gif`` belongs to ``angry_hurry_up``.  The bank is scanned
on each turn so adding a correctly named file needs no restart or manifest edit.
"""

from __future__ import annotations

from collections import OrderedDict, deque
from pathlib import Path
import random
import re
import threading
from typing import Callable


_PROJECT_ROOT = Path(__file__).resolve().parents[2]
_STICKER_ROOT = _PROJECT_ROOT / "assets" / "qq_stickers"
_ALLOWED_EXTENSIONS = {".gif", ".jpg", ".jpeg", ".png", ".webp"}
_INTENT_RE = re.compile(r"^[a-z][a-z0-9]*(?:_[a-z0-9]+)*$")
_MAX_FILE_BYTES = 10 * 1024 * 1024


def _detected_extension(path: Path) -> str:
    """Detect the real image container; QQ caches often lie via `.jpg` suffix."""
    try:
        with path.open("rb") as handle:
            header = handle.read(16)
    except OSError:
        return ""
    if header.startswith((b"GIF87a", b"GIF89a")):
        return ".gif"
    if header.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if header.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if header.startswith(b"RIFF") and header[8:12] == b"WEBP":
        return ".webp"
    return ""


def _format_matches_extension(path: Path) -> bool:
    detected = _detected_extension(path)
    suffix = path.suffix.lower()
    if suffix == ".jpeg":
        suffix = ".jpg"
    return bool(detected and detected == suffix)


def _bank_dir(shard_name: str, bank_root: Path | None = None) -> Path:
    if bank_root is not None:
        return Path(bank_root).resolve()
    shard = str(shard_name or "Ivy").strip()
    if not _INTENT_RE.fullmatch(shard.lower()):
        raise ValueError("invalid sticker shard name")
    candidate = (_STICKER_ROOT / shard / "inbox").resolve()
    root = _STICKER_ROOT.resolve()
    if root not in candidate.parents:
        raise ValueError("sticker bank escaped asset root")
    return candidate


def _intent_from_filename(path: Path) -> str | None:
    if path.suffix.lower() not in _ALLOWED_EXTENSIONS:
        return None
    stem, separator, number = path.stem.rpartition("_")
    if not separator or not number.isdigit() or not _INTENT_RE.fullmatch(stem):
        return None
    return stem


def discover_stickers(
    shard_name: str = "Ivy",
    *,
    bank_root: Path | None = None,
) -> dict[str, list[Path]]:
    """Return valid, owner-curated files grouped by filename intent."""
    bank = _bank_dir(shard_name, bank_root)
    if not bank.is_dir():
        return {}
    grouped: dict[str, list[Path]] = {}
    for path in sorted(bank.iterdir(), key=lambda item: item.name.lower()):
        try:
            resolved = path.resolve()
            if (
                not resolved.is_file()
                or bank not in resolved.parents
                or resolved.stat().st_size > _MAX_FILE_BYTES
                or not _format_matches_extension(resolved)
            ):
                continue
        except OSError:
            continue
        intent = _intent_from_filename(resolved)
        if intent:
            grouped.setdefault(intent, []).append(resolved)
    return grouped


def prompt_instruction(
    shard_name: str = "Ivy",
    *,
    bank_root: Path | None = None,
) -> str:
    """Describe the live sticker capability without exposing local file paths."""
    intents = tuple(discover_stickers(shard_name, bank_root=bank_root))
    if not intents:
        return ""
    choices = ", ".join(intents)
    return (
        "【QQ 表情包能力】你可以自主决定是否在普通回复文字之后发送一张表情包。"
        f"可用意图只有：{choices}。"
        "表情包是你在 QQ 上的常用自然表达，不必等到情绪极端才使用：闲聊、吐槽、催促、"
        "赞同、庆祝、安慰、装傻、无语或调侃时都应积极考虑。适合的轻松或情绪化对话中，"
        "整体使用率可以接近但不必强求五成，时机要自然且不可规律；若用户明确要求发送某类"
        "且有匹配意图，优先照做。在 [EMOTION] 标签之前加入且只加入一个 "
        "[QQ_STICKER:意图]。若一句简短回应完全可由表情包表达，可改用 "
        "[QQ_STICKER_ONLY:意图]：仍须先写一句很短的文字作为发送失败时的备用文案，"
        "系统成功时只展示表情包。ONLY 仅用于简单回应、确认、调侃或情绪反应，不得用于"
        "回答问题、执行任务、技术说明、隐私/权限处理、报错或真正严肃的话题；两种标签"
        "不可同时使用。"
    )


class QQStickerPolicy:
    """Per-conversation no-streak and rolling-frequency enforcement."""

    def __init__(
        self,
        *,
        max_per_10: int = 5,
        max_conversations: int = 256,
        bank_root: Path | None = None,
        chooser: Callable[[list[Path]], Path] | None = None,
    ):
        self.max_per_10 = max(0, min(int(max_per_10), 5))
        self.max_conversations = max(1, int(max_conversations))
        self.bank_root = Path(bank_root).resolve() if bank_root is not None else None
        self._chooser = chooser or random.choice
        self._history: OrderedDict[str, deque[bool]] = OrderedDict()
        self._lock = threading.Lock()

    def choose(
        self,
        conversation_key: str,
        requested_intent: str | None,
        *,
        shard_name: str = "Ivy",
    ) -> Path | None:
        key = str(conversation_key or "").strip()
        if not key:
            return None
        requested = str(requested_intent or "").strip().lower()
        bank = discover_stickers(
            shard_name,
            bank_root=self.bank_root,
        )

        with self._lock:
            history = self._history.setdefault(key, deque(maxlen=10))
            self._history.move_to_end(key)
            while len(self._history) > self.max_conversations:
                self._history.popitem(last=False)

            eligible = (
                bool(requested)
                and requested in bank
                and self.max_per_10 > 0
                and (not history or not history[-1])
                and sum(history) < self.max_per_10
            )
            selected = self._chooser(bank[requested]) if eligible else None
            history.append(selected is not None)
            return selected


def file_uri(path: Path) -> str:
    """Return a NapCat-compatible local file URI."""
    return Path(path).resolve().as_uri()
