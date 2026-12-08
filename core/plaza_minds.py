"""
core/plaza_minds.py — Shard Plaza generation layer.  [Chunk P1b]

The "minds" that sit on top of plaza.py's "ledger". This module makes shards
actually POST and COMMENT in their own voices.

How it works (and why it's safe):
- It borrows each shard's OWN brain through the existing `prepare_turn`
  contract, which is SIDE-EFFECT-FREE (it only builds the message list; it
  writes nothing). We deliberately do NOT call `finish_turn`, so plaza activity
  never enters any shard's memory_logs.json. feed.json is the plaza's only
  memory (see docs/design/plaza_v1_design.md §3 — feed injection, not a memory store).
- Works for Ivy (custom stack) and Nomi (generic) identically, because both
  expose prepare_turn -> {client, model, messages, temperature, ...}. ZERO
  new code inside any shard folder.

P1b behavior (deliberately deterministic for testing — see design §4):
- When a post lands, EVERY other shard reacts immediately (comment + like).
  No random timing, no "maybe ignore it" yet — that realism is the scheduler's
  job (Part 6 / P3). For now we force visible action so we can SEE it works.
"""

import os
import re
import json
import random
from datetime import datetime

from core import plaza
from core.registry import get_session
from core.shard_session import EMOTION_PALETTE


# ── Paths ───────────────────────────────────────────────────────────────────
_HERE      = os.path.dirname(os.path.abspath(__file__))
SHARDS_DIR = os.path.join(os.path.dirname(_HERE), "shards")


# ── Tunables ──────────────────────────────────────────────────────────────────
MAX_POST_CHARS     = 220    # hard SAFETY cap only — graceful + sentence-aware
MAX_COMMENT_CHARS  = 220    # (brevity is asked for in the prompt; this just
                            #  stops a runaway, it does NOT chop normal output)
POST_HINT_CHARS    = 60     # soft brevity HINT shown in the prompt
COMMENT_HINT_CHARS = 60
FEED_CONTEXT_POSTS = 8      # how many recent posts to show a shard for context
PLAZA_TEMPERATURE  = 0.95   # casual chatter wants a little more spice than chat

# Shards kept OUT of the plaza for now (persona not ready for social posting).
# Yadon's persona.txt exists but 十分 flagged him as not-ready (2026-06-12).
# Remove a name here the moment its shard is ready to join the feed.
PLAZA_SKIP = {"Yadon"}


# ── Emotion tag parsing (same format/palette as the shards) ───────────────────
_PALETTE     = frozenset(EMOTION_PALETTE)
_EMOTION_RE  = re.compile(r"\[EMOTION:([^\]]+)\]")


def _strip_emotion(text: str) -> tuple[str, str]:
    """Return (clean_text, emotion). Off-palette / missing → 'neutral'."""
    raw_text = text or ""
    m = _EMOTION_RE.search(raw_text)
    if m:
        name = m.group(1).strip().lower()
        emotion = name if name in _PALETTE else "neutral"
    else:
        emotion = "neutral"
    return _EMOTION_RE.sub("", raw_text).strip(), emotion


def _clean_text(raw: str) -> str:
    """Strip persona-stack artifacts that aren't part of the actual message.

    Ivy's custom stack prefixes replies with a `[timestamp 星期X]` block and a
    standalone `茶晓茵：` speaker label; in normal chat those get stripped
    elsewhere, but plaza calls the brain directly, so we clean them here. Safe
    for generic shards (their output has neither, so nothing is removed).
    """
    t = (raw or "").strip()
    t = re.sub(r"^\s*\[[^\]]*\]\s*", "", t).strip()          # leading [timestamp …]
    lines = t.split("\n")
    if lines and re.match(r"^.{1,12}[：:]\s*$", lines[0].strip()):  # standalone "名字：" line
        t = "\n".join(lines[1:]).strip()
    return t


# ── Roster ──────────────────────────────────────────────────────────────────
def active_roster() -> list:
    """Shard names eligible for the plaza: any shards/<name>/ with a persona.txt,
    minus PLAZA_SKIP. Sorted for stable ordering."""
    out = []
    if not os.path.isdir(SHARDS_DIR):
        return out
    for name in sorted(os.listdir(SHARDS_DIR)):
        if name in PLAZA_SKIP:
            continue
        d = os.path.join(SHARDS_DIR, name)
        if os.path.isdir(d) and os.path.exists(os.path.join(d, "persona.txt")):
            out.append(name)
    return out


# ── Small helpers ─────────────────────────────────────────────────────────────
def _load_relationships(shard_name: str) -> str:
    """Read shards/<name>/relationships.txt (free prose), or '' if absent."""
    path = os.path.join(SHARDS_DIR, shard_name, "relationships.txt")
    if not os.path.exists(path):
        return ""
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.read().strip()
    except Exception:
        return ""


def _cap(text: str, limit: int) -> str:
    """SAFETY cap only. If over `limit`, end on the latest sentence boundary
    within the cap (never cut mid-sentence); fall back to a soft ellipsis only
    if no boundary is reasonably late. The prompt already asks for brevity —
    this just stops a runaway, it doesn't chop normal-length output."""
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    cut = text[:limit]
    best = -1
    for p in ("。", "！", "？", "…", "!", "?", ".", "\n"):
        best = max(best, cut.rfind(p))
    if best >= int(limit * 0.6):
        return cut[:best + 1].strip()
    return cut.rstrip() + "…"


def _seed_line(seed: dict | None) -> str:
    """Turn a seed dict into a one-line situational nudge for the prompt."""
    if not seed:
        return ""
    t = seed.get("type")
    d = seed.get("data") or {}
    if t == "deep_night":
        return f"现在是深夜{d.get('time', '')}，十分还在敲代码没睡。"
    if t == "icecream":
        return f"冰激凌债又涨了，现在是 {d.get('count', '?')} 根。"
    if t == "task_done":
        return f"十分刚完成了一个任务：{d.get('task', '')}。"
    if t == "daily_random":
        return str(d.get("topic", ""))
    return str(d) if d else ""


def _render_feed_context(n: int = FEED_CONTEXT_POSTS) -> str:
    """Render the recent feed as readable text to inject as context."""
    posts = plaza.list_feed(n)
    if not posts:
        return ""
    lines = ["【最近的广场动态（供参考，别复读）】"]
    for p in posts:
        likes = p.get("likes") or []
        like_s = f"  ｜赞: {', '.join(likes)}" if likes else ""
        tag = "公告" if p.get("is_announcement") else ""
        lines.append(f"- {tag}[{p.get('author')}] {p.get('text', '')}{like_s}")
        for c in (p.get("comments") or [])[:3]:
            lines.append(f"    └ {c.get('author')}: {c.get('text', '')}")
    return "\n".join(lines)


# ── Prompt builders ───────────────────────────────────────────────────────────
def _build_post_prompt(seed: dict | None, feed_ctx: str, rel: str) -> str:
    parts = [
        "【Shard Plaza · 朋友圈】",
        "这是 shards 们的朋友圈，十分也会看。现在轮到你发一条动态。",
    ]
    seed_line = _seed_line(seed)
    if seed_line:
        parts.append("情境：" + seed_line)
    if rel:
        parts.append(rel)
    if feed_ctx:
        parts.append(feed_ctx)
    parts.append(
        "要求：\n"
        "- 用你自己的身份发一条朋友圈动态，第一人称，口语、随意，像真的发朋友圈\n"
        "- 不是在跟十分对话，是发一条大家都能看到的动态\n"
        f"- 尽量简短，像随手发的朋友圈，一般不超过 {POST_HINT_CHARS} 字（可以只有一句话）\n"
        "- 保持你的人设和说话风格\n"
        "- 结尾照常带 [EMOTION:xxx]"
    )
    return "\n\n".join(parts)


def _build_comment_prompt(post: dict, rel: str) -> str:
    poster = post.get("author")
    parts = [
        "【Shard Plaza · 朋友圈】",
        f"{poster} 发了一条动态，你来评论。",
        f"动态内容：\n「{post.get('text', '')}」  —— {poster}",
    ]
    existing = post.get("comments") or []
    if existing:
        ex = "\n".join(f"- {c.get('author')}: {c.get('text', '')}" for c in existing[:4])
        parts.append("已有的评论：\n" + ex)
    if rel:
        parts.append(rel)
    parts.append(
        "要求：\n"
        f"- 用你自己的身份评论这条动态，体现你和 {poster} 的关系（称呼、态度）\n"
        "- 第一人称，口语、随意；可以吐槽、调侃、赞同、关心——别客套互夸，别复读别人\n"
        f"- 尽量简短，一般不超过 {COMMENT_HINT_CHARS} 字\n"
        "- 结尾带 [EMOTION:xxx]"
    )
    return "\n\n".join(parts)


# ── Core generation (borrows a shard's brain, writes no memory) ───────────────
def _generate(shard_name: str, prompt: str) -> tuple[str | None, str]:
    """Run `prompt` through `shard_name`'s own brain and return (text, emotion).

    Uses prepare_turn (side-effect-free) + a direct non-streaming call. We never
    call finish_turn, so nothing is written to the shard's memory. On any failure
    returns (None, 'neutral') so the caller can skip — a fumble is non-fatal.
    """
    try:
        session = get_session(shard_name)
        turn = session.prepare_turn(prompt)
        resp = turn["client"].chat.completions.create(
            model       = turn["model"],
            messages    = turn["messages"],
            temperature = PLAZA_TEMPERATURE,
            stream      = False,
        )
        raw = resp.choices[0].message.content or ""
        text, emotion = _strip_emotion(raw)
        return _clean_text(text), emotion
    except Exception as e:
        print(f"[plaza] {shard_name} 生成失败: {e}")
        return None, "neutral"


# ── Public actions ────────────────────────────────────────────────────────────
def make_post(shard_name: str, seed: dict | None = None) -> dict | None:
    """Have `shard_name` write and store one post. Returns the post or None."""
    rel = _load_relationships(shard_name)
    feed_ctx = _render_feed_context()
    prompt = _build_post_prompt(seed, feed_ctx, rel)
    text, emotion = _generate(shard_name, prompt)
    if not text:
        print(f"[plaza] {shard_name} 发帖失败，跳过")
        return None
    text = _cap(text, MAX_POST_CHARS)
    post = plaza.add_post(shard_name, text, emotion=emotion, seed=seed)
    print(f"[plaza] [POST] {shard_name} 发帖: {text}  [{emotion}]")
    return post


def make_comment(shard_name: str, post_id: str) -> bool:
    """Have `shard_name` comment on a post. Returns True if stored."""
    post = plaza.get_post(post_id)
    if not post:
        return False
    rel = _load_relationships(shard_name)
    prompt = _build_comment_prompt(post, rel)
    text, emotion = _generate(shard_name, prompt)
    if not text:
        print(f"[plaza] {shard_name} 评论失败，跳过")
        return False
    text = _cap(text, MAX_COMMENT_CHARS)
    ok = plaza.add_comment(post_id, shard_name, text, emotion=emotion)
    if ok:
        print(f"[plaza]   [COMMENT] {shard_name} 评论: {text}  [{emotion}]")
    return ok


def make_like(shard_name: str, post_id: str) -> bool:
    """Have `shard_name` like a post (no LLM call)."""
    ok = plaza.add_like(post_id, shard_name)
    if ok:
        print(f"[plaza]   [LIKE] {shard_name} 点了赞")
    return ok


def react_all(post: dict, exclude: str | None = None) -> None:
    """Every roster shard except `exclude` reacts to `post` (comment + like).

    P1b = forced immediate reaction so behavior is observable. The scheduler
    (P3) later replaces this with rhythm-driven, probabilistic, delayed reactions
    (some posts get ignored — that's the realistic Moments texture).
    """
    for name in active_roster():
        if name == exclude:
            continue
        make_comment(name, post["id"])
        make_like(name, post["id"])


def shard_post(shard_name: str, seed: dict | None = None) -> dict | None:
    """A shard posts, then everyone else reacts. Returns the post."""
    post = make_post(shard_name, seed)
    if post:
        react_all(post, exclude=shard_name)
    return post


def owner_post(text: str, is_announcement: bool = False) -> dict:
    """十分 posts (or announces); then every shard reacts.

    Announcements force every shard to comment (which react_all already does in
    P1b) — see design §7. Returns the post.
    """
    post = plaza.add_post(plaza.OWNER_NAME, text, emotion="neutral",
                          is_announcement=is_announcement)
    kind = "发布公告" if is_announcement else "发帖"
    print(f"[plaza] [OWNER] 十分{kind}: {text}")
    react_all(post, exclude=plaza.OWNER_NAME)
    return post


def spark(author: str | None = None, seed: dict | None = None) -> dict | None:
    """Kick off one plaza thread: `author` (random roster shard if None) posts,
    everyone else reacts. The single entry point a route / scheduler calls."""
    roster = active_roster()
    if not roster:
        print("[plaza] 没有可用的 shard，无法发帖")
        return None
    if author is None:
        author = random.choice(roster)
    return shard_post(author, seed)


# ── Self-test (LIVE — makes real DeepSeek calls) ──────────────────────────────
if __name__ == "__main__":
    plaza.ensure_plaza()
    print("[plaza_minds] roster:", active_roster())
    print("[plaza_minds] live spark — Ivy posts, everyone reacts…\n")
    seed = {"type": "deep_night", "data": {"time": datetime.now().strftime("%H:%M")}}
    post = spark(author="Ivy", seed=seed)
    if post:
        print("\n=== resulting thread (read feed.json for clean CJK) ===")
        fresh = plaza.get_post(post["id"])
        print(json.dumps(fresh, ensure_ascii=False, indent=2))
    print("\n[plaza_minds] done.")
