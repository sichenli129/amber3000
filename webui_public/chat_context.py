"""
chat_context.py — ambient context injected into a chat turn (writes no memory).

Extracted from app.py (2026-07, refactor step 4d). The chat route splices these
system messages in just before the user's message so a shard is AWARE of its
surroundings without any shard-file edit or memory write:
  _shard_relationships_msg()    the shard's own relationships.txt
  _schedule_view_msg()          the current schedule (all shards may VIEW)
  _schedule_write_capability()  how to write the schedule (Ivy only — sole writer)
  _plaza_chat_context()         POST capability + recent plaza activity
  _device_switch_capability()   pet-only: how to hand the pendant to another shard
  _CALL_MODE_BREVITY            voice-call "keep it short" note (call/pet source)

Pure builders — each returns a {"role":"system","content":...} dict (or None).
Imports foundations + core only (never app.py).
"""

from shard_web import _list_shard_folders, _agent_config_for
from core import plaza as _plaza
from core import plaza_minds as _plaza_minds
from core import schedule as _schedule


# Injected into the turn when the /call or /pet page is the client → short replies.
_CALL_MODE_BREVITY = {
    "role": "system",
    "content": (
        "【语音通话模式】你现在是在和十分语音通话（电话里），不是打字聊天。"
        "请把回复说得简短、口语化——少说几句、尽量不要分行，像真的打电话那样自然，"
        "一两句话就好，别长篇大论。"
    ),
}

_WD_CN = {1: "一", 2: "二", 3: "三", 4: "四", 5: "五", 6: "六", 7: "日"}


def _shard_relationships_msg(shard_name: str) -> dict | None:
    """Inject the active shard's own relationships.txt into normal chat so she
    knows who the other shards (and 十分) are — consistent with the plaza. Reads
    the shard's own file at the call-site: no shard-code edits, no memory writes.
    Returns None if the shard has no relationships.txt."""
    try:
        rel = _plaza_minds._load_relationships(shard_name)
    except Exception:
        rel = ""
    if not rel:
        return None
    return {"role": "system",
            "content": "【你和其他 shard / 十分 的关系（保持称呼与态度一致）】\n" + rel}


def _device_switch_capability(bound_shard: str) -> dict:
    """Pet-only: teach the bound shard how to hand the pendant to another shard."""
    available = ", ".join(_list_shard_folders())
    return {
        "role": "system",
        "content": (
            f"【AMBER PET 吊坠】你正在通过吊坠与十分对话（当前绑定：{bound_shard}）。\n"
            "· 切换能力：仅当十分明确要求另一位 shard 接管吊坠（如「请让糯米上线」「换回小叶」「让呆呆兽来」）时，"
            "在回复末尾加 [DEVICE_SWITCH:ShardFolderName] 标签。\n"
            f"  目标必须是 shards 目录下已存在的文件夹名。当前可用：{available}。\n"
            "  例：十分说「请让糯米上线」→ 你口头答应后在末尾加 [DEVICE_SWITCH:Nomi]。\n"
            "  本句仍由你本人说完；从下一句起由目标 shard 接管。其余时候不要使用此标签。"
        ),
    }


def _plaza_chat_context(limit: int = 5) -> dict | None:
    """System note injected into normal chat: (1) the POST capability — how to
    post to the plaza when 十分 asks — and (2) recent plaza activity so the shard
    is AWARE of it (cross-recall). Injected at the /api/chat call site → reaches
    ALL shards with NO shard-file edits and NO memory writes. Always returns a
    message (the capability line is always present).

    The activity is rendered as a NUMBERED, newest-first list, followed by a
    scoped anti-confabulation clause ("answer only from this list, don't invent /
    reorder") — this curbs the model reordering/inventing posts when asked to
    recite them (2026-07 fix). Kept at 5 on purpose: the ambient block is for
    awareness, not faithful enumeration. limit stays 5 — do NOT bump it just to
    improve recall; a faithful "read the board" path is the deterministic fix."""
    lines = [
        "【碎片广场 / Shard Plaza】",
        "· 发帖能力：仅当十分明确叫你「发帖 / 发个 post / 发到广场」时，在回复最后加一个 "
        "[POST:要发布到广场的内容] 标签——系统会把标签里的内容发到广场，所有 shard 都能看到。"
        "其余任何时候都不要使用这个标签。",
    ]
    try:
        posts = _plaza.list_feed(limit)
    except Exception:
        posts = []
    if posts:
        lines.append(f"· 广场最新动态（共 {len(posts)} 条，已按从新到旧编号）：")
        lines.extend(_render_feed_lines(posts))
        lines.append(
            "· 如果十分问起广场或其他 shard 的近况，只依据上面这份编号列表回答："
            "列表之外的一律当作不存在，不要凭记忆补充或编造，也不要改变它们的先后顺序。"
        )
    return {"role": "system", "content": "\n".join(lines)}


# The exact, case-sensitive magic word 十分 types to trigger the faithful read.
# Case-sensitivity means casual "广场 / plaza" mentions in normal chat NEVER fire it.
PLAZA_READ_KEYWORD = "PLAZA"


def _render_feed_lines(posts: list, txt_max: int | None = 240,
                       ct_max: int | None = 160, max_comments: int = 3) -> list:
    """Render feed posts as numbered lines (post + nested comments), newest-first.
    txt_max / ct_max = None → no truncation (used by the verbatim PLAZA read)."""
    out = []
    for i, p in enumerate(posts, 1):
        who = p.get("author", "")
        txt = (p.get("text") or "").strip().replace("\n", " ")
        if txt_max and len(txt) > txt_max:
            txt = txt[:txt_max] + "…"
        tag = "[公告]" if p.get("is_announcement") else ""
        out.append(f"  {i}. {tag}{who}：{txt}")
        for c in (p.get("comments") or [])[:max_comments]:
            ct = (c.get("text") or "").strip().replace("\n", " ")
            if ct_max and len(ct) > ct_max:
                ct = ct[:ct_max] + "…"
            out.append(f"      └ {c.get('author', '')}：{ct}")
    return out


def _plaza_read_display_name(author: str) -> str:
    """Map a feed author's folder name (Ivy / Nomi) → display name (小叶 / 糯米)."""
    try:
        cfg = _agent_config_for(author)
        return cfg.get("name") or author
    except Exception:
        return author


def _plaza_read_render(limit: int = 10) -> str:
    """Flavor B — build the ENTIRE reply text for a PLAZA read on the SERVER, so the
    model is never in the recall loop → zero confabulation, 100% faithful. Returns
    the display text (verbatim feed, newest-first) that the chat route streams back
    DIRECTLY instead of calling the LLM. Triggered by the exact magic word PLAZA.

    Why Flavor B and not A: a strong "read this verbatim" system directive (A) still
    lost — DeepSeek blended the injected list with its vivid episodic memory of old/
    archived posts and hallucinated. The only cure is to remove the model from the
    recall loop entirely; the server owns the text, the model owns nothing."""
    try:
        posts = _plaza.list_feed(limit)
    except Exception:
        posts = []
    if not posts:
        return "广场现在还没有任何动态哦，空荡荡的。"
    out = [f"广场最新 {len(posts)} 条动态（从新到旧）："]
    for i, p in enumerate(posts, 1):
        who = _plaza_read_display_name(p.get("author", ""))
        tag = "［公告］" if p.get("is_announcement") else ""
        ts  = (p.get("created_at") or "")[:16]
        txt = (p.get("text") or "").strip().replace("\n", "\n　　")
        out.append("")
        out.append(f"{i}. {tag}{who}　{ts}")
        out.append(f"　　{txt}")
        for c in (p.get("comments") or []):
            cwho = _plaza_read_display_name(c.get("author", ""))
            ctxt = (c.get("text") or "").strip().replace("\n", " ")
            out.append(f"　　└ {cwho}：{ctxt}")
    return "\n".join(out)


def _plaza_read_memory_note(limit: int = 10) -> str:
    """A COMPACT record of a PLAZA read, logged to conversation memory so the shard
    REMEMBERS what was just read (continuity for follow-ups like「第一条是什么意思」)
    WITHOUT dumping the full feed into memory_logs. One short line per post. The
    full verbatim text is what 十分 SEES; this trimmed note is what gets stored."""
    try:
        posts = _plaza.list_feed(limit)
    except Exception:
        posts = []
    if not posts:
        return "（应十分要求查看了广场，但广场当前没有任何动态。）"
    lines = [f"（应十分要求，朗读了广场最新 {len(posts)} 条动态，编号从新到旧：）"]
    for i, p in enumerate(posts, 1):
        who = _plaza_read_display_name(p.get("author", ""))
        snip = (p.get("text") or "").strip().replace("\n", " ")
        if len(snip) > 30:
            snip = snip[:30] + "…"
        lines.append(f"{i}. {who}：{snip}")
    return "\n".join(lines)


def _schedule_view_msg() -> dict | None:
    """Render the current schedule for injection — ALL shards may view it."""
    items = [it for it in _schedule.list_items() if it.get("enabled", True)]
    if not items:
        return None
    lines = ["【当前日程表（十分的安排，由小叶管理；其他 shard 只读）】"]
    for it in items:
        rec = it.get("recurrence") or {}
        t = rec.get("type")
        if t == "daily":
            when = "每天"
        elif t == "weekly":
            when = "每周" + "、".join("周" + _WD_CN.get(d, str(d)) for d in (rec.get("days") or []))
        elif t == "once":
            when = rec.get("date", "")
        else:
            when = ""
        note = it.get("note", "")
        note_s = f"（{note}）" if note else ""
        lines.append(f"- [{it.get('id')}] {when} {it.get('time')} {it.get('title')}{note_s}")
    return {"role": "system", "content": "\n".join(lines)}


def _schedule_write_capability() -> dict:
    """The schedule WRITE instruction — injected only for Ivy (sole writer)."""
    return {"role": "system", "content": (
        "【日程管理（只有你 / 小叶能写）】\n"
        "你替十分管理上面的日程表。当他让你安排 / 添加 / 取消日程时：\n"
        "1) 先用自然语言跟他确认：做什么、几点提醒、是否重复，等他点头同意；\n"
        "2) 他同意后，在回复最后，于 [SCHEDULE] 与 [/SCHEDULE] 之间放一个 JSON 数组，"
        '每条形如 {"title":"健身","time":"15:55","recurrence":{"type":"weekly","days":[1,3,5]},"note":"练腿"}；\n'
        'recurrence 三选一：{"type":"daily"} / {"type":"weekly","days":[1,3,5]}（1=周一..7=周日）/ '
        '{"type":"once","date":"2026-06-20"}；time 是你打电话提醒他的时刻（HH:MM，24小时制，补零）。\n'
        "3) 要取消某条日程，用 [SCHEDULE_DEL:它的id]（id 见上面的日程表）。\n"
        "没到确认那一步、或他没让你动日程时，绝对不要输出这些标签；标签里只放规定内容，不写多余文字。\n"
        "⚠️ 口头说“已写入 / 已安排 / 记好了”一律无效——系统只认 [SCHEDULE]…[/SCHEDULE] "
        "标签。十分一旦点头同意，你必须在【本回合】回复的末尾真正输出标签，绝不能只用文字说你写好了。"
    )}
