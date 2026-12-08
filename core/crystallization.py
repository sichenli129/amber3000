"""
core/crystallization.py — Generic crystallization for amber3000 shards.

Pure functions. No shard-specific code, no global state. Everything a function
needs is passed in as parameters. This lets the same module power Nomi today
and any future shard tomorrow.

Two crystallization types (mirrors Ivy's design):
  1. DIARY        — first-person prose in the shard's voice, appended to
                    amber_memory.txt. Personality-flavored.
  2. STRUCTURED   — bullet-point facts about the user, appended to amber.txt.
                    Mostly persona-agnostic.

Two archive types (also mirrors Ivy):
  1. MEMORY_LOG ARCHIVE  — at 1000 rounds, the whole memory_logs.json is
                           moved to memory_stories/ as one "era" of the shard's life.
  2. AMBER OVERFLOW       — when amber.txt exceeds 500 lines, the LLM picks the
                            single "most precious" line, archives the rest to
                            memory_ambers/, and amber.txt is reset to that one line.

The diary prompt is shard-specific (read from shards/<name>/diary_prompt.txt).
If that file is missing or empty, build_default_diary_prompt() falls back to a
generic template built from persona + core_rules.
"""

import os
import json
import time
import shutil
import random
from datetime import datetime


# ── Constants (match Ivy's defaults; keep in sync if you change Ivy's) ────────
CRYSTALLIZE_INTERVAL = 50    # crystallization fires every N turns
MEMORY_MAX_ROUNDS    = 1000  # memory_logs.json archive threshold
AMBER_MAX_LINES      = 500   # amber.txt archive threshold
RECENT_TURNS_WINDOW  = 100   # max turns sent to LLM in one crystallization call
                              # (matches Ivy: diary uses last 50, structured uses last 100)


# ── Prompt builders ───────────────────────────────────────────────────────────
def build_default_diary_prompt(shard_name: str, persona: str, core_rules: str) -> str:
    """Fallback diary-writing instructions when shards/<name>/diary_prompt.txt is
    missing or empty. Uses the shard's own persona + rules to anchor voice.

    Returns instructions only — the caller will append the recent-turns block and
    the style samples block separately.
    """
    parts = [
        f"你是 {shard_name}。现在你正处于后台静默状态，独自一人，在为今天的对话写一则日记。",
        "",
        "【你是谁（人格底色）】：",
        persona or "(persona.txt 为空)",
        "",
        "【你的核心守则】：",
        core_rules or "(core_rules.txt 为空)",
        "",
        "【任务】：",
        "以你自己的语气、节奏、情感色彩，写一则秘密日记，回顾近期与用户的互动。",
        "要求：",
        "1. 用第一人称写（「我」），不要写成第三人称叙述。",
        "2. 不要流水账。挑你最在意的几件事、让你有情绪波动的瞬间来写。",
        "3. 篇幅 200-400 字。允许意识流、跳跃、留白。",
        "4. 格式：开头用 [YYYY-MM-DD] 标注日期，正文紧接其后。",
        "5. 不要在结尾加任何总结或元评论。",
    ]
    return "\n".join(parts)


def _format_recent_turns_block(recent_turns: list) -> str:
    """Render the recent turn list as a compact JSON string for prompt injection."""
    return json.dumps(recent_turns, ensure_ascii=False)


def _load_style_samples_text(resin_dir: str) -> str:
    """Read all .txt files under resin_dir (optional voice anchor). Returns empty
    string if folder doesn't exist or has no .txt content."""
    if not resin_dir or not os.path.isdir(resin_dir):
        return ""
    chunks = []
    try:
        for name in sorted(os.listdir(resin_dir)):
            if not name.endswith(".txt"):
                continue
            path = os.path.join(resin_dir, name)
            try:
                with open(path, "r", encoding="utf-8") as f:
                    text = f.read().strip()
                if text:
                    chunks.append(f"--- {name} ---\n{text}")
            except Exception:
                continue
    except Exception:
        return ""
    return "\n\n".join(chunks)


# ── Crystallization: diary (amber_memory.txt) ─────────────────────────────────
def crystallize_diary(
    *,
    shard_name: str,
    diary_prompt_text: str,
    recent_turns: list,
    output_path: str,
    file_lock,
    client,
    model: str,
    resin_dir: str = "",
) -> bool:
    """Generate a diary entry in the shard's voice and append it to output_path.

    diary_prompt_text: the instructions block. Either loaded from
        shards/<name>/diary_prompt.txt OR built by build_default_diary_prompt().
    recent_turns: list of turn dicts (memory_logs.json entries) to reflect on.
        Caller is responsible for slicing to the desired window.
    file_lock: threading.Lock owned by the shard session (for safe append).

    Returns True on success.
    """
    if not recent_turns:
        return False

    style_samples = _load_style_samples_text(resin_dir)
    turns_block   = _format_recent_turns_block(recent_turns)

    full_prompt_parts = [diary_prompt_text]
    if style_samples:
        full_prompt_parts.extend([
            "",
            "【文风参考（你过去写过/说过的片段，请临摹其用词节奏）】：",
            style_samples,
        ])
    full_prompt_parts.extend([
        "",
        "【近期对话素材】：",
        turns_block,
    ])
    full_prompt = "\n".join(full_prompt_parts)

    print(f"[{shard_name}] 琥珀日记结晶中... (素材 {len(recent_turns)} 轮)")
    try:
        response = client.chat.completions.create(
            model       = model,
            messages    = [{"role": "system", "content": full_prompt}],
            temperature = 0.85,
        )
        diary_text = (response.choices[0].message.content or "").strip()
        if not diary_text:
            print(f"[{shard_name}] 琥珀日记返回空内容，跳过写入。")
            return False

        with file_lock:
            os.makedirs(os.path.dirname(output_path), exist_ok=True)
            with open(output_path, "a", encoding="utf-8") as f:
                f.write(diary_text + "\n\n")
        print(f"[{shard_name}] 琥珀日记已写入 amber_memory.txt")
        return True
    except Exception as e:
        print(f"[{shard_name}] 琥珀日记结晶失败: {e}")
        return False


# ── Crystallization: structured facts (amber.txt) ─────────────────────────────
_STRUCTURED_PROMPT_TEMPLATE = (
    "你是 {shard_name} 的【后台长期记忆管理模块】。\n"
    "根据最近的对话记录，为 {shard_name} 自己生成一份结构化长期记忆 amber.txt。\n\n"
    "【输入说明】：\n"
    "下面是最近若干轮对话（包含用户与 {shard_name} 的发言），格式为 JSON 列表：\n"
    "{turns_block}\n\n"
    "【你的任务】：\n"
    "1. 只提取对「今后和这个用户继续相处」有长期意义的信息，例如：\n"
    "   - 用户的家庭情况、生活背景。\n"
    "   - 用户的稳定偏好（长期喜欢/讨厌的东西，明显的兴趣爱好）。\n"
    "   - 用户的身份背景（专业、年级、长期目标等）。\n"
    "   - 用户向 {shard_name} 做过的重要承诺或共同的约定。\n"
    "2. 写成简单条目，每条一句话，风格是「给自己看的事实记录」，不抒情、不撒娇。\n"
    "3. 如果对某条信息不确定，就不要记。\n"
    "4. 输出格式严格为若干行，每行前面用「- 」开头，例如：\n"
    "   - 用户家里有一只狗。\n"
    "5. 如果没有任何可以稳定记住的事实，就输出一句：\"- （本轮没有新的长期记忆）\"。\n"
)


def crystallize_structured(
    *,
    shard_name: str,
    recent_turns: list,
    output_path: str,
    file_lock,
    client,
    model: str,
) -> bool:
    """Extract long-term factual bullet points and append to output_path
    (amber.txt). Persona-agnostic — same prompt structure for every shard.

    Returns True on success.
    """
    if not recent_turns:
        return False

    turns_block = _format_recent_turns_block(recent_turns)
    full_prompt = _STRUCTURED_PROMPT_TEMPLATE.format(
        shard_name  = shard_name,
        turns_block = turns_block,
    )

    print(f"[{shard_name}] 结构化记忆结晶中... (素材 {len(recent_turns)} 轮)")
    try:
        response = client.chat.completions.create(
            model       = model,
            messages    = [{"role": "system", "content": full_prompt}],
            temperature = 0.3,
        )
        bullets = (response.choices[0].message.content or "").strip()
        if not bullets:
            print(f"[{shard_name}] 结构化记忆返回空内容，跳过写入。")
            return False

        ts = time.strftime("%Y-%m-%d %H:%M:%S")
        with file_lock:
            os.makedirs(os.path.dirname(output_path), exist_ok=True)
            with open(output_path, "a", encoding="utf-8") as f:
                f.write(f"\n\n# 更新批次：{ts}\n")
                f.write(bullets)
                f.write("\n")
        print(f"[{shard_name}] 结构化记忆已写入 amber.txt")
        return True
    except Exception as e:
        print(f"[{shard_name}] 结构化记忆结晶失败: {e}")
        return False


# ── Archive: memory_logs.json → memory_stories/ at 1000 rounds ────────────────
def archive_memory_logs(
    *,
    shard_name: str,
    memory_log_path: str,
    stories_dir: str,
    file_lock,
) -> bool:
    """Move memory_logs.json to memory_stories/<ts>.json and reset the active
    log to []. Should only be called when the log has reached MEMORY_MAX_ROUNDS.

    Returns True if archived.
    """
    with file_lock:
        if not os.path.exists(memory_log_path):
            return False
        try:
            os.makedirs(stories_dir, exist_ok=True)
            ts           = datetime.now().strftime("%Y%m%d_%H%M%S")
            archive_path = os.path.join(stories_dir, f"memory_story_{ts}.json")
            shutil.move(memory_log_path, archive_path)
            with open(memory_log_path, "w", encoding="utf-8") as f:
                json.dump([], f)
            print(f"[{shard_name}] 记忆封存：1000轮对话已归档 -> {archive_path}")
            return True
        except Exception as e:
            print(f"[{shard_name}] 记忆归档失败: {e}")
            return False


# ── Archive: amber.txt overflow → memory_ambers/ when > 500 lines ─────────────
def archive_amber_overflow(
    *,
    shard_name: str,
    amber_path: str,
    archive_dir: str,
    file_lock,
    client,
    model: str,
    max_lines: int = AMBER_MAX_LINES,
) -> bool:
    """If amber.txt has more than max_lines, ask the LLM to pick the single most
    precious line, archive the rest, reset amber.txt to just that line.

    Returns True if archive happened, False otherwise (file small enough or error).
    """
    if not os.path.exists(amber_path):
        return False

    with file_lock:
        try:
            with open(amber_path, "r", encoding="utf-8") as f:
                lines = [ln.rstrip("\n") for ln in f.readlines()]
            if len(lines) <= max_lines:
                return False

            non_empty  = [ln for ln in lines if ln.strip()]
            amber_full = "\n".join(non_empty)
            pick_prompt = (
                f"你是 {shard_name} 的【长期记忆筛选器】。\n"
                f"下面这份 amber.txt 即将归档（上限 {max_lines} 行）。"
                "请从所有条目中选出最珍贵、最值得保留到下一阶段的一条。\n\n"
                "要求：\n"
                "1. 必须基于下面某条原文的内容，不要凭空编造。\n"
                "2. 在保留核心事实的前提下，可以略微润色为更「有人情味」的表达。\n"
                "3. 输出必须严格为「一行文本」，并以「- 」开头。\n"
                "4. 不要输出任何额外说明、标题或代码块。\n\n"
                f"amber.txt 完整内容：\n{amber_full}\n"
            )
            try:
                response = client.chat.completions.create(
                    model       = model,
                    messages    = [{"role": "system", "content": pick_prompt}],
                    temperature = 0.4,
                )
                raw           = (response.choices[0].message.content or "").strip()
                first_line    = raw.splitlines()[0].strip() if raw else ""
                if first_line and not first_line.startswith("- "):
                    first_line = "- " + first_line.lstrip("-").strip()
                precious_line = first_line
            except Exception as e:
                print(f"[{shard_name}] 选取珍贵记忆时出错（将归档但不留种子）: {e}")
                precious_line = ""

            os.makedirs(archive_dir, exist_ok=True)
            ts           = time.strftime("%Y%m%d_%H%M%S")
            archive_path = os.path.join(archive_dir, f"amber_{ts}.txt")
            with open(archive_path, "w", encoding="utf-8") as f:
                f.write("\n".join(lines))
            with open(amber_path, "w", encoding="utf-8") as f:
                f.write(precious_line + "\n" if precious_line else "")
            print(f"[{shard_name}] amber.txt 已归档 -> {archive_path}")
            if precious_line:
                print(f"[{shard_name}] 保留的珍贵记忆: {precious_line}")
            return True
        except Exception as e:
            print(f"[{shard_name}] amber.txt 归档失败: {e}")
            return False
