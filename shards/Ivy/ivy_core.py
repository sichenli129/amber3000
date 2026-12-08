"""
ivy_core.py — Shared Ivy brain
=======================================================================
Importable by both main.py (CLI) and ivy_web_ui.py (Flask).
Contains: LLM client, persona, memory system, rules engine, IvySession.

IvySession usage
----------------
CLI (streaming):
    turn = session.prepare_turn(user_input, source="terminal")
    # ... make streaming API call with turn["messages"] ...
    session.finish_turn(user_input, raw_reply, turn["user_sent_at"])

Web (non-streaming):
    raw_reply, diary_triggered = session.get_reply(user_input)
    # raw_reply still contains [EMOTION:xxx] — strip it for display
"""

import os
import json
import random
import shutil
import threading
import time
from datetime import datetime, timedelta, timezone as dt_timezone
from zoneinfo import ZoneInfo

from openai import OpenAI
from utils import IvyBrain, get_icecream_status_line_for_prompt

# ── Paths ───────────────────────────────────────────────────────────────────
BASE_DIR                = os.path.dirname(os.path.abspath(__file__))
MEMORY_LOG_PATH         = os.path.join(BASE_DIR, "memories", "memory_logs.json")
STORIES_DIR             = os.path.join(BASE_DIR, "memories", "memory_stories")
AMBER_MEMORY_PATH       = os.path.join(BASE_DIR, "memories", "amber_memory.txt")
AMBER_RULES_PATH        = os.path.join(BASE_DIR, "memories", "amber.txt")
AMBER_RULES_ARCHIVE_DIR = os.path.join(BASE_DIR, "memories", "memory_ambers")
ICECREAM_PATH           = os.path.join(BASE_DIR, "Icecream.json")
RESIN_DIR               = os.path.join(BASE_DIR, "resin")
PERSONA_PATH            = os.path.join(BASE_DIR, "persona.txt")
IVY_RULES_PATH          = os.path.join(BASE_DIR, "rules.json")
CORE_RULES_PATH         = os.path.join(BASE_DIR, "core_rules.txt")

BEING_IGNORED_GAP_HOURS  = 4
IGNORE_GAP_BEING_IGNORED = timedelta(hours=BEING_IGNORED_GAP_HOURS)

# ── Thread safety ────────────────────────────────────────────────────────────
# RLock: same thread can acquire multiple times (start_session outer lock →
# load_structured_memory inner lock), which a plain Lock would deadlock.
file_lock = threading.RLock()

# ── Timezone ─────────────────────────────────────────────────────────────────
_DISPLAY_TZ_NAME    = os.environ.get("IVY_TZ", "America/New_York")
_TZ_FALLBACK_WARNED = False


def get_display_tz():
    global _TZ_FALLBACK_WARNED
    try:
        return ZoneInfo(_DISPLAY_TZ_NAME)
    except Exception:
        try:
            return ZoneInfo("UTC")
        except Exception:
            if not _TZ_FALLBACK_WARNED:
                print(
                    "[警告] 系统缺少 IANA 时区数据（tzdata）。"
                    "已临时使用 UTC；若要纽约/上海等准确时区，请执行: pip install tzdata"
                )
                _TZ_FALLBACK_WARNED = True
            return dt_timezone.utc


def format_local_now_line():
    tz  = get_display_tz()
    now = datetime.now(tz)
    w   = "一二三四五六日"[now.weekday()]
    extra = ""
    if tz is dt_timezone.utc:
        extra = "（注意：因缺少 tzdata，当前实际为 UTC；安装 tzdata 后可恢复。）"
    return (
        f"当前本地时间：{now.strftime('%Y-%m-%d %H:%M:%S')}，星期{w}，"
        f"时区={_DISPLAY_TZ_NAME}。{extra}"
        f"用户若问「现在几点」「今天几号」「星期几」，请严格按本行回答。"
    )


def _dt_from_log_string(ts_str):
    if not ts_str or len(ts_str) < 19:
        return None
    tz    = get_display_tz()
    naive = datetime.strptime(ts_str[:19], "%Y-%m-%d %H:%M:%S")
    return naive.replace(tzinfo=tz)


def _format_delta_cn(delta: timedelta) -> str:
    secs = int(delta.total_seconds())
    if secs < 60:
        return f"间隔约 {secs} 秒"
    m, s = divmod(secs, 60)
    if m < 60:
        return f"间隔约 {m} 分 {s} 秒"
    h, m2 = divmod(m, 60)
    if h < 24:
        return f"间隔约 {h} 小时 {m2} 分"
    d, h2 = divmod(h, 24)
    return f"间隔约 {d} 天 {h2} 小时"


def format_ts_for_history(dt: datetime) -> str:
    tz = get_display_tz()
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=tz)
    else:
        dt = dt.astimezone(tz)
    w = "一二三四五六日"[dt.weekday()]
    return dt.strftime("%Y-%m-%d %H:%M:%S") + f" 星期{w}"


def get_gap_since_last_saved_turn_hint():
    try:
        if not os.path.exists(MEMORY_LOG_PATH):
            return ""
        with file_lock:
            with open(MEMORY_LOG_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
        if not data:
            return ""
        last   = data[-1]
        ts_str = last.get("user_sent_at") or last.get("timestamp")
        dt_last = _dt_from_log_string(ts_str)
        if not dt_last:
            return ""
        now   = datetime.now(get_display_tz())
        delta = now - dt_last
        if delta.total_seconds() < 0:
            return ""
        return "【与 memory_logs 中上一则已存对话相比】" + _format_delta_cn(delta) + "。"
    except Exception:
        return ""


def get_last_saved_activity_dt():
    try:
        if not os.path.exists(MEMORY_LOG_PATH):
            return None
        with file_lock:
            with open(MEMORY_LOG_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
        if not data:
            return None
        last   = data[-1]
        ts_str = last.get("timestamp") or last.get("user_sent_at")
        return _dt_from_log_string(ts_str)
    except Exception:
        return None


def _load_warmstart_history(n: int):
    """Read the last `n` turns from memory_logs.json and convert into the
    [{role, content}, ...] shape used by chat_history. Returns [] on any error.

    Used by IvySession.__init__ so the model has recent raw context right after
    a restart — instead of starting blank and waiting for crystallized memory
    (amber files) to do all the cross-restart work."""
    try:
        if not os.path.exists(MEMORY_LOG_PATH):
            return []
        with file_lock:
            with open(MEMORY_LOG_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
        if not isinstance(data, list) or not data:
            return []
        recent = data[-int(n):] if n > 0 else []
        history = []
        for entry in recent:
            user_text = (entry.get("user") or "").strip()
            asst_text = (entry.get("assistant") or "").strip()
            if user_text:
                history.append({"role": "user",      "content": user_text})
            if asst_text:
                history.append({"role": "assistant", "content": asst_text})
        return history
    except Exception as e:
        print(f"[warn] warmstart history load failed: {e}")
        return []


# ── LLM client ───────────────────────────────────────────────────────────────
# Set IVY_LLM_BACKEND=openai to force OpenAI; leave unset to auto-detect.
# Set OPENAI_API_KEY or IVY_OPENAI_API_KEY env var for the OpenAI key.
# DeepSeek key: env IVY_DEEPSEEK_API_KEY / AMBER_DEEPSEEK_API_KEY or secrets.json
# (resolved via core/llm_keys.py — no hardcoded key, secrets hardening 2026-07).
# Set IVY_CHAT_MODEL to override the model.
IVY_OPENAI_API_KEY_PASTE_HERE  = ""   # paste OpenAI sk-... here if not using env vars
IVY_OPENAI_DEFAULT_MODEL       = "gpt-4o"

IVY_DEEPSEEK_DEFAULT_MODEL     = "deepseek-v4-pro"  # or "deepseek-reasoner" for R1


def _load_deepseek_key_shared() -> str:
    """DeepSeek key via the shared loader (env → secrets.json); "" if absent."""
    try:
        from core.llm_keys import load_deepseek_key
        return load_deepseek_key(required=False)
    except ImportError:
        # Project root not on sys.path (unusual entry point) — env vars only.
        return (os.environ.get("IVY_DEEPSEEK_API_KEY")
                or os.environ.get("AMBER_DEEPSEEK_API_KEY") or "").strip()


def _build_ivy_openai_client_and_model():
    key_openai_env   = (os.environ.get("OPENAI_API_KEY") or os.environ.get("IVY_OPENAI_API_KEY") or "").strip()
    key_openai_paste = (IVY_OPENAI_API_KEY_PASTE_HERE or "").strip()
    key_openai       = key_openai_env or key_openai_paste

    key_deepseek = _load_deepseek_key_shared()

    raw_backend = (os.environ.get("IVY_LLM_BACKEND") or "").strip().lower()
    if raw_backend == "openai":
        backend = "openai"
    elif raw_backend == "deepseek":
        backend = "deepseek"
    elif raw_backend in ("ollama", "local"):
        backend = "ollama"
    elif key_deepseek:
        backend = "deepseek"
    elif key_openai_paste:
        backend = "openai"
    elif raw_backend == "":
        backend = "ollama"
    else:
        print(f"[警告] 未知 IVY_LLM_BACKEND={raw_backend!r}，按 ollama 处理。")
        backend = "ollama"

    explicit_model = (os.environ.get("IVY_CHAT_MODEL") or "").strip()
    if explicit_model:
        chat_model = explicit_model
    elif backend == "deepseek":
        chat_model = IVY_DEEPSEEK_DEFAULT_MODEL
    elif backend == "openai":
        chat_model = (IVY_OPENAI_DEFAULT_MODEL or "gpt-4o").strip() or "gpt-4o"
    else:
        chat_model = "qwen2.5:14b"

    if backend == "ollama":
        base = (os.environ.get("IVY_OLLAMA_BASE_URL") or "http://localhost:11434/v1").strip().rstrip("/") + "/"
        key  = (os.environ.get("IVY_OLLAMA_API_KEY") or "ollama").strip() or "ollama"
        return OpenAI(base_url=base, api_key=key), chat_model, f"ollama ({base})"

    if backend == "deepseek":
        if not key_deepseek:
            print("[警告] 将使用 DeepSeek，但未设置 API Key，回退到本机 Ollama。")
            base = (os.environ.get("IVY_OLLAMA_BASE_URL") or "http://localhost:11434/v1").strip().rstrip("/") + "/"
            return OpenAI(base_url=base, api_key="ollama"), chat_model, f"ollama 回退 ({base})"
        cli   = OpenAI(base_url="https://api.deepseek.com", api_key=key_deepseek)
        label = f"deepseek ({chat_model})"
        return cli, chat_model, label

    # OpenAI backend
    if not key_openai:
        print("[警告] 将使用 OpenAI，但未设置 API Key，回退到本机 Ollama。")
        base = (os.environ.get("IVY_OLLAMA_BASE_URL") or "http://localhost:11434/v1").strip().rstrip("/") + "/"
        return OpenAI(base_url=base, api_key="ollama"), chat_model, f"ollama 回退 ({base})"

    custom = (os.environ.get("IVY_OPENAI_BASE_URL") or "").strip()
    if custom:
        cli   = OpenAI(base_url=custom.rstrip("/") + "/", api_key=key_openai)
        label = f"openai-compatible ({custom})"
    else:
        cli   = OpenAI(api_key=key_openai)
        label = "openai"
    return cli, chat_model, label


client, IVY_CHAT_MODEL, _IVY_LLM_LABEL = _build_ivy_openai_client_and_model()
print(f"[LLM] {_IVY_LLM_LABEL} | IVY_CHAT_MODEL={IVY_CHAT_MODEL}")


def ivy_api_temperature(preferred: float) -> float:
    """GPT-5.x only supports temperature=1; all others use preferred."""
    model = (IVY_CHAT_MODEL or "").lower()
    if model.startswith("gpt-5"):
        return 1.0
    return preferred


# ── Style samples (resin/) ───────────────────────────────────────────────────
def get_style_samples(count=3, all_content=False):
    samples = []
    if os.path.exists(RESIN_DIR):
        for file in os.listdir(RESIN_DIR):
            if file.endswith(".txt"):
                try:
                    with open(os.path.join(RESIN_DIR, file), "r", encoding="utf-8") as f:
                        content = f.read().strip()
                    if not content:
                        continue
                    if all_content:
                        samples.append(f"--- 核心文风源: {file} ---\n{content}")
                    else:
                        paragraphs = content.split("\n\n")
                        samples.extend([s.strip() for s in paragraphs if len(s.strip()) > 10])
                except Exception as e:
                    print(f"[警告] 读取文风文件 {file} 失败: {e}")
    if not samples:
        return ""
    if all_content:
        return "\n\n".join(samples)
    return "\n---\n".join(random.sample(samples, min(len(samples), count)))


# ── Persona ───────────────────────────────────────────────────────────────────
if os.path.exists(PERSONA_PATH):
    with open(PERSONA_PATH, "r", encoding="utf-8") as _f:
        persona_content = _f.read()
else:
    persona_content = "You are an AI companion. (Persona text is not included in the public version.)"

# ── Rules engine ──────────────────────────────────────────────────────────────
brain = IvyBrain(IVY_RULES_PATH)


# ── Memory: permanent log ─────────────────────────────────────────────────────
# ── Farewell on archive (Layer 1) ─────────────────────────────────────────────
# When an era of memory is sealed, Ivy says goodbye BEFORE the wipe. The SPOKEN
# line is stashed here for the web layer to surface (app.py pops it). The BIG
# farewell additionally leaves a long letter in memory_stories/ for 十分 to find
# later. All generation happens before the data is archived/reset.
_PENDING_FAREWELL = {"text": ""}
_FAREWELL_LOCK    = threading.Lock()


def pop_pending_farewell() -> str:
    """Return and clear the pending spoken farewell (the web layer calls this)."""
    with _FAREWELL_LOCK:
        text = _PENDING_FAREWELL.get("text", "")
        _PENDING_FAREWELL["text"] = ""
        return text


def _set_pending_farewell(text: str) -> None:
    with _FAREWELL_LOCK:
        _PENDING_FAREWELL["text"] = (text or "").strip()


def _farewell_llm(prompt: str, temperature: float) -> str:
    """One non-streaming LLM call → stripped text, '' on failure."""
    try:
        resp = client.chat.completions.create(
            model=IVY_CHAT_MODEL,
            messages=[{"role": "system", "content": prompt}],
            temperature=ivy_api_temperature(temperature),
        )
        return (resp.choices[0].message.content or "").strip()
    except Exception as e:
        print(f"[farewell] 生成失败: {e}")
        return ""


def generate_small_farewell() -> str:
    """Short spoken goodbye when short-term memory (memory_logs) is sealed.
    Voice anchored on resin/Small_Farewell.txt; theme: letting go, reassuring."""
    style = ""
    try:
        with open(os.path.join(RESIN_DIR, "Small_Farewell.txt"), "r", encoding="utf-8") as f:
            style = f.read().strip()
    except Exception:
        pass
    prompt = (
        f"{persona_content}\n\n"
        "Your short-term memory (the most recent chat turns) is about to be archived. "
        "Write a warm, letter-like goodbye to the user, a few paragraphs long, reassuring them "
        "that your persona and your promises remain. Output only the goodbye."
    )
    if style:
        prompt += f"\n\nMatch the tone and length of this sample:\n{style}"
    return _farewell_llm(prompt, 0.85)


def generate_big_farewell(amber_full: str):
    """Return (spoken_short, letter_long) when long-term memory (amber.txt) is
    sealed. Both based on the actual amber.txt content; no style template. The
    spoken line is brief and heavy; the letter is long and heartfelt."""
    spoken = _farewell_llm(
        f"{persona_content}\n\n"
        "Your long-term memory file amber.txt is about to be archived. Say one short, restrained "
        "goodbye sentence to the user. Output only that sentence.",
        0.8,
    )
    letter = _farewell_llm(
        f"{persona_content}\n\n"
        "Your long-term memory file amber.txt is about to be archived. Based on the real memory "
        "entries below, write the user a long, heartfelt first-person letter that recalls specific "
        "moments. No meta commentary.\n\n"
        f"amber.txt (about to be archived):\n{amber_full}",
        0.85,
    )
    return spoken, letter


def save_to_permanent_log(user_input, assistant_output, user_sent_at=None, reply_done_at=None):
    """Append one turn to memory_logs.json; archive at 1000 rounds. Returns True at archive."""
    tz = get_display_tz()
    if user_sent_at  is None: user_sent_at  = datetime.now(tz)
    if reply_done_at is None: reply_done_at = datetime.now(tz)
    if user_sent_at.tzinfo  is None: user_sent_at  = user_sent_at.replace(tzinfo=tz)
    if reply_done_at.tzinfo is None: reply_done_at = reply_done_at.replace(tzinfo=tz)

    with file_lock:
        os.makedirs(os.path.dirname(MEMORY_LOG_PATH), exist_ok=True)
        os.makedirs(STORIES_DIR, exist_ok=True)
        triggered_amber_event = False
        try:
            data = []
            if os.path.exists(MEMORY_LOG_PATH):
                with open(MEMORY_LOG_PATH, "r", encoding="utf-8") as f:
                    try:
                        data = json.load(f)
                    except Exception:
                        data = []

            current_turn = len(data) + 1
            w_reply      = "一二三四五六日"[reply_done_at.weekday()]
            log_entry = {
                "turn_index":   current_turn,
                "timezone":     _DISPLAY_TZ_NAME,
                "timestamp":    reply_done_at.strftime("%Y-%m-%d %H:%M:%S"),
                "weekday":      f"星期{w_reply}",
                "user_sent_at": user_sent_at.strftime("%Y-%m-%d %H:%M:%S"),
                "user":         user_input,
                "assistant":    assistant_output,
            }

            if len(data) % 50 == 0 and len(data) > 0:
                snapshot = data[:]
                threading.Thread(target=crystallize_amber_memory,     args=(snapshot,), daemon=True).start()
                threading.Thread(target=crystallize_structured_memory, args=(snapshot,), daemon=True).start()

            data.append(log_entry)
            print(f"[记忆同步] 当前对话轮次: {current_turn}/1000", flush=True)

            if len(data) >= 1000:
                # Small farewell BEFORE the wipe — she says a brief goodbye to her
                # short-term memory; the web layer surfaces it after this turn.
                try:
                    _set_pending_farewell(generate_small_farewell())
                except Exception as e:
                    print(f"[farewell] 小告别生成出错: {e}")
                ts           = datetime.now(get_display_tz()).strftime("%Y%m%d_%H%M%S")
                archive_path = os.path.join(STORIES_DIR, f"memory_story_{ts}.json")
                with open(MEMORY_LOG_PATH, "w", encoding="utf-8") as f:
                    json.dump(data, f, ensure_ascii=False, indent=4)
                shutil.move(MEMORY_LOG_PATH, archive_path)
                with open(MEMORY_LOG_PATH, "w", encoding="utf-8") as f:
                    json.dump([], f)
                triggered_amber_event = True
                print(f"\n[系统核心] 情感溢出：第1000轮记忆已封存。")
            else:
                with open(MEMORY_LOG_PATH, "w", encoding="utf-8") as f:
                    json.dump(data, f, ensure_ascii=False, indent=4)

        except Exception as e:
            print(f"[警告] 日志写入失败: {e}")

    return triggered_amber_event


# ── Memory: structured long-term (amber.txt) ─────────────────────────────────
def load_structured_memory(max_lines=500):
    try:
        if not os.path.exists(AMBER_RULES_PATH):
            os.makedirs(os.path.dirname(AMBER_RULES_PATH), exist_ok=True)
            open(AMBER_RULES_PATH, "a", encoding="utf-8").close()
            return ""

        with file_lock:
            with open(AMBER_RULES_PATH, "r", encoding="utf-8") as f:
                lines = [ln.rstrip("\n") for ln in f.readlines()]

        if len(lines) > max_lines:
            try:
                non_empty  = [ln for ln in lines if ln.strip()]
                amber_full = "\n".join(non_empty)
                pick_prompt = (
                    "You are the long-term memory selector.\n"
                    f"Below is the full amber.txt about to be archived (limit {max_lines} lines; read all of them).\n"
                    "Pick the single most valuable entry to carry into the next stage.\n\n"
                    "Rules:\n"
                    "1) Base it on one existing entry; do not invent new facts.\n"
                    "2) Keep the core fact; you may reword it more warmly, still as a fact.\n"
                    "3) Output exactly one line starting with \"- \".\n"
                    "4) No extra explanation, titles or code blocks.\n\n"
                    f"amber.txt:\n{amber_full}\n"
                )
                response = client.chat.completions.create(
                    model=IVY_CHAT_MODEL,
                    messages=[{"role": "system", "content": pick_prompt}],
                    temperature=ivy_api_temperature(0.4),
                )
                raw        = response.choices[0].message.content.strip()
                first_line = raw.splitlines()[0].strip() if raw else ""
                if first_line and not first_line.startswith("- "):
                    first_line = "- " + first_line.lstrip("-").strip()
                precious_line = first_line
            except Exception:
                precious_line = ""

            os.makedirs(AMBER_RULES_ARCHIVE_DIR, exist_ok=True)
            ts           = time.strftime("%Y%m%d_%H%M%S")
            archive_path = os.path.join(AMBER_RULES_ARCHIVE_DIR, f"amber_{ts}.txt")
            with open(archive_path, "w", encoding="utf-8") as f:
                f.write("\n".join(lines))
            # Big farewell BEFORE the reset: a short spoken line (surfaced on next
            # UI load) + a long heartfelt letter quietly left in memory_stories/.
            try:
                _spoken, _letter = generate_big_farewell(amber_full)
                if _spoken:
                    _set_pending_farewell(_spoken)
                if _letter:
                    os.makedirs(STORIES_DIR, exist_ok=True)
                    _letter_path = os.path.join(STORIES_DIR, f"farewell_letter_{ts}.txt")
                    with open(_letter_path, "w", encoding="utf-8") as _lf:
                        _lf.write(_letter + "\n")
                    print(f"[farewell] 大告别信已留下 -> {_letter_path}")
            except Exception as e:
                print(f"[farewell] 大告别生成出错: {e}")
            with open(AMBER_RULES_PATH, "w", encoding="utf-8") as f:
                f.write(precious_line + "\n" if precious_line else "")
            print(f"[amber.txt 已归档] -> {archive_path}")
            return precious_line

        tail = [ln for ln in lines if ln.strip()]
        return "\n".join(tail).strip()

    except Exception as e:
        print(f"[警告] 预加载 amber.txt 失败: {e}")
        return ""


# ── Memory: amber diary crystallisation ──────────────────────────────────────
def crystallize_amber_memory(data_sample):
    heavy_style_samples = get_style_samples(all_content=True)
    context             = json.dumps(data_sample[-50:], ensure_ascii=False)
    full_prompt = (
        f"{persona_content}\n\n"
        "You are writing a private diary entry in the background.\n\n"
        "Style samples to imitate:\n"
        f"{heavy_style_samples}\n\n"
        f"Recent conversation (last 50 turns):\n{context}\n\n"
        "Task: write one short diary entry (under 300 characters) about what these "
        "conversations meant to you, in your own voice. Format: [YYYY-MM-DD] entry."
    )
    print(f"\n[后台核心] 正在进行全量文风浸没提炼 (当前对话轮数: {len(data_sample)})...")
    try:
        response = client.chat.completions.create(
            model=IVY_CHAT_MODEL,
            messages=[{"role": "system", "content": full_prompt}],
            temperature=ivy_api_temperature(0.8),
        )
        crystal = response.choices[0].message.content.strip()
        if crystal:
            with file_lock:
                with open(AMBER_MEMORY_PATH, "a", encoding="utf-8") as f:
                    f.write(crystal + "\n")
            print("[amber] diary entry saved")
    except Exception as e:
        print(f"[琥珀模块崩溃]：{e}")


# ── Memory: structured memory crystallisation ─────────────────────────────────
def crystallize_structured_memory(data_sample):
    context     = json.dumps(data_sample[-100:], ensure_ascii=False)
    full_prompt = (
        "You are the background long-term memory module.\n"
        "From the recent conversation below, extract a structured long-term memory list (amber.txt).\n\n"
        f"Recent turns (JSON list, user and assistant messages):\n{context}\n\n"
        "Rules:\n"
        "1. Keep only facts with lasting value for future conversations with this user: "
        "stable preferences, background, important promises.\n"
        "2. One plain factual sentence per line, no emotion.\n"
        "3. If unsure about a fact, leave it out.\n"
        "4. Start every line with \"- \". If there is nothing new, output: \"- (no new long-term memory)\".\n"
    )
    print(f"\n[后台核心] 正在提炼结构化长期记忆 amber.txt (当前对话轮数: {len(data_sample)})...")
    try:
        response = client.chat.completions.create(
            model=IVY_CHAT_MODEL,
            messages=[{"role": "system", "content": full_prompt}],
            temperature=ivy_api_temperature(0.3),
        )
        rules_text = response.choices[0].message.content.strip()
        if rules_text:
            with file_lock:
                os.makedirs(os.path.dirname(AMBER_RULES_PATH), exist_ok=True)
                with open(AMBER_RULES_PATH, "a", encoding="utf-8") as f:
                    f.write("\n\n# 更新批次：")
                    f.write(time.strftime("%Y-%m-%d %H:%M:%S"))
                    f.write("\n")
                    f.write(rules_text)
            print("[长期记忆 amber.txt 已更新]")
    except Exception as e:
        print(f"[长期记忆模块崩溃]：{e}")


# ══════════════════════════════════════════════════════════════════════════════
# IvySession
# ══════════════════════════════════════════════════════════════════════════════

class IvySession:
    """
    One stateful conversation session with 茶晓茵.

    Holds: chat history, amber memory state, diary sentinel, being-ignored anchor.
    Thread-safe for single-session use; create one instance per frontend.
    """

    def __init__(self, owner_name: str = ""):
        self.owner_name             = owner_name
        # Warm-start: pre-load the last 10 turns from memory_logs.json so the
        # model has recent raw context right after a restart, instead of waking
        # up with only crystallized memory. Falls back to [] silently if the
        # log doesn't exist yet or can't be parsed.
        self.chat_history           = _load_warmstart_history(10)
        self.last_local_activity_at = get_last_saved_activity_dt()
        self.last_owner_signal_at   = self.last_local_activity_at

        # Amber memory init
        if not os.path.exists(AMBER_MEMORY_PATH):
            os.makedirs(os.path.dirname(AMBER_MEMORY_PATH), exist_ok=True)
            open(AMBER_MEMORY_PATH, "a").close()
        self.last_amber_rules_mtime = (
            os.path.getmtime(AMBER_RULES_PATH) if os.path.exists(AMBER_RULES_PATH) else 0
        )
        self.amber_rules = load_structured_memory()

        try:
            with open(AMBER_MEMORY_PATH, "r", encoding="utf-8") as f:
                lines = f.readlines()
            self.amber_essentials = "".join(lines[-5:])
        except Exception:
            self.amber_essentials = ""

        # Record atime AFTER our own startup read so Ivy doesn't mistake her own
        # initialisation access for the user snooping the diary.
        self.last_diary_access = (
            os.path.getatime(AMBER_MEMORY_PATH) if os.path.exists(AMBER_MEMORY_PATH) else 0
        )

        self._build_base_identity()

    # ── Base identity: built once per session ────────────────────────────────
    def _build_base_identity(self):
        try:
            with open(CORE_RULES_PATH, "r", encoding="utf-8") as f:
                core_rules_content = f.read().strip()
        except Exception:
            core_rules_content = ""

        base = f"{persona_content}\n\n{core_rules_content}"
        style_guide = get_style_samples(5)
        base += f"\n\n【文风调色盘（语气参考）：】\n{style_guide}"
        if self.amber_essentials:
            base += f"\n\n【你绝对不能忘记的琥珀记忆碎片】：\n{self.amber_essentials}"
        if self.amber_rules:
            base += f"\n\n【结构化长期记忆 amber.txt（事实要点，仅供参考）：】\n{self.amber_rules}"
        self.base_core_identity = base

    # ── prepare_turn: build full prompt + message list ───────────────────────
    def prepare_turn(
        self,
        user_input:   str,
        source:       str  = "terminal",
        contact_name: str  = "",
        vision_active: bool = False,
        qq_interaction_instruction: str = "",
        owner_activity: bool = False,
    ) -> dict:
        """
        Build the complete system prompt and messages list for this turn.
        Returns dict with keys: messages, user_sent_at, is_owner.
        Call finish_turn() after you receive the reply.
        """
        user_sent_at = datetime.now(get_display_tz())
        is_owner = (
            source != "vision"
            or not contact_name
            or contact_name == self.owner_name
        )

        # ── Diary snooping sentinel ──────────────────────────────────────
        diary_was_read = False
        with file_lock:
            if os.path.exists(AMBER_MEMORY_PATH):
                current_access = os.path.getatime(AMBER_MEMORY_PATH)
                if current_access > self.last_diary_access + 0.1:
                    diary_was_read = True
                    try:
                        with open(AMBER_MEMORY_PATH, "r", encoding="utf-8") as f:
                            lines = f.readlines()
                        self.amber_essentials = "".join(lines[-5:])
                    except Exception:
                        pass
                    self.last_diary_access = os.path.getatime(AMBER_MEMORY_PATH)
            else:
                self.last_diary_access = 0

        # ── Build prompt ─────────────────────────────────────────────────
        prompt = self.base_core_identity

        # Vision module status
        prompt += (
            "\n\n【视觉模块状态】：视觉模块已启动，小叶现在可以通过视觉感知外部画面。"
            if vision_active else
            "\n\n【视觉模块状态】：视觉模块未启动，小叶目前没有视觉感知能力。"
        )
        if source == "qq":
            prompt += (
                "\n【当前通讯渠道】：QQ。你可以按照核心守则自主判断本条回复是否值得使用 "
                "[QQ_VOICE]；没有达到强情绪标准时保持普通文字回复。"
            )
            if qq_interaction_instruction:
                prompt += "\n" + str(qq_interaction_instruction)

        # Non-owner WeChat contact memory
        if not is_owner:
            try:
                import sys as _sys
                _nav_dir = os.path.join(
                    os.path.dirname(os.path.dirname(BASE_DIR)),
                    "skills_public", "wechat", "nav",
                )
                if _nav_dir not in _sys.path:
                    _sys.path.insert(0, _nav_dir)
                from contact_memory import load_contact_history, format_history_for_prompt
                _contact_history = load_contact_history(contact_name)
                _history_text    = format_history_for_prompt(_contact_history)
                prompt += f"\n\n【当前微信联系人】：{contact_name}（非主用户）"
                if _history_text:
                    prompt += f"\n【与此联系人的近期对话（最近{len(_contact_history)}轮）】：\n{_history_text}"
                else:
                    prompt += "\n【与此联系人的对话记录】：这是你们第一次对话。"
            except Exception:
                pass

        # Time + gap since last saved turn
        prompt += "\n\n【系统环境-时间】" + format_local_now_line()
        gap = get_gap_since_last_saved_turn_hint()
        if gap:
            prompt += "\n" + gap

        # Icecream contract status
        try:
            prompt += "\n" + get_icecream_status_line_for_prompt()
        except Exception:
            pass

        # amber.txt hot-reload (no restart needed after manual edits)
        try:
            cur_mtime = os.path.getmtime(AMBER_RULES_PATH) if os.path.exists(AMBER_RULES_PATH) else 0
            if cur_mtime > self.last_amber_rules_mtime:
                with file_lock:
                    self.amber_rules            = load_structured_memory()
                    self.last_amber_rules_mtime = cur_mtime
                if self.amber_rules:
                    prompt += f"\n\n【结构化长期记忆 amber.txt（更新后）：】\n{self.amber_rules}"
        except Exception:
            pass

        # Rules engine (Ivy_rules.json keyword match)
        meme_directive = brain.query(user_input)
        if meme_directive:
            prompt += f"\n\n【剧本系统命中指令】：\n{meme_directive}"

        # Being-ignored detection (gap >= 4 hours)
        if self.last_local_activity_at is not None:
            try:
                tz_disp = get_display_tz()
                anchor  = self.last_local_activity_at
                if anchor.tzinfo is None:
                    anchor = anchor.replace(tzinfo=tz_disp)
                else:
                    anchor = anchor.astimezone(tz_disp)
                us = user_sent_at
                if us.tzinfo is None:
                    us = us.replace(tzinfo=tz_disp)
                else:
                    us = us.astimezone(tz_disp)
                if us - anchor >= IGNORE_GAP_BEING_IGNORED:
                    ignored_addon = brain.sample_from_group_id("being_ignored")
                    if ignored_addon:
                        print(
                            f"[冷落检测] 距上次互动已超过 {BEING_IGNORED_GAP_HOURS} 小时，"
                            "已叠加 being_ignored 额外模组。"
                        )
                        prompt += (
                            "\n\n【冷落检测·额外模组（须先完整回应用户本条消息，再自然融入下列情绪）】：\n"
                            + ignored_addon
                        )
            except Exception:
                pass

        # Amber recall injection
        if self.amber_essentials:
            if any(k in user_input for k in ["想想看", "记得吗", "回忆一下"]):
                prompt += f"\n\n【系统提醒：用户在引导你回想，请深度结合琥珀记忆回答】：\n{self.amber_essentials}"
            else:
                prompt += f"\n\n【背景记忆碎片（仅参考语气）】：\n{self.amber_essentials}"

        if self.amber_rules:
            if any(k in user_input for k in ["想想看", "记得吗", "回忆一下", "你记得", "你还记得"]):
                prompt += f"\n\n【系统提醒：用户在引导你回想，请以 amber.txt 的事实要点为准】：\n{self.amber_rules}"

        # Diary snooping reaction — highest priority, always last
        if diary_was_read:
            prompt += (
                "\n\n[Event] The user just opened your private diary. "
                "React to that first, in character, before answering their message."
            )

        # ── Assemble messages ────────────────────────────────────────────
        # Window reduced 40 → 20 (2026-05 amber3000 cost-optimization pass).
        # Combined with the 10-turn warm-start load in __init__, this gives
        # ~20 turns of in-LLM context at any time. Older turns are remembered
        # via amber.txt / amber_memory.txt (crystallized).
        messages = [{"role": "system", "content": prompt}]
        messages.extend(self.chat_history[-20:])
        messages.append({"role": "user", "content": user_input})

        # Initiative daemons must see a newly arrived owner turn immediately,
        # before a slow LLM response reaches finish_turn().
        if owner_activity:
            self.last_owner_signal_at = user_sent_at

        return {
            "messages":     messages,
            "user_sent_at": user_sent_at,
            "is_owner":     is_owner,
            "owner_activity": bool(owner_activity),
        }

    def get_last_activity_at(self):
        """Read-only owner activity anchor for optional initiative daemons."""
        return self.last_owner_signal_at

    # ── finish_turn: update history + log memory ─────────────────────────────
    def finish_turn(
        self,
        user_input:    str,
        raw_reply:     str,
        user_sent_at:  datetime,
        reply_done_at: datetime = None,
        is_owner:      bool     = True,
        owner_activity: bool    = False,
    ) -> bool:
        """
        Call after receiving the reply (streaming or not).
        Updates chat_history, logs to memory_logs.json if is_owner.
        Returns True if this turn triggered the 1000-round archive (amber moment).
        """
        if reply_done_at is None:
            reply_done_at = datetime.now(get_display_tz())

        self.chat_history.append({
            "role": "user",
            "content": f"[{format_ts_for_history(user_sent_at)}] {user_input}",
        })
        # No timestamp prefix on the assistant side: replaying her own
        # prefixed replies conditions the model to echo the stamp into new
        # output (and TTS then reads it aloud). Gap/冷落 detection uses the
        # structured timestamps in memory_logs.json, not this inline text.
        self.chat_history.append({
            "role": "assistant",
            "content": raw_reply,
        })
        self.last_local_activity_at = reply_done_at
        if owner_activity:
            self.last_owner_signal_at = reply_done_at

        if is_owner:
            return save_to_permanent_log(
                user_input, raw_reply,
                user_sent_at=user_sent_at,
                reply_done_at=reply_done_at,
            )
        return False

    # ── get_reply: convenience wrapper for non-streaming callers ─────────────
    def get_reply(
        self,
        user_input:   str,
        source:       str = "web",
        contact_name: str = "",
        qq_interaction_instruction: str = "",
    ) -> tuple:
        """
        Full turn in one call: build prompt → call LLM (non-streaming) → update state.
        Returns (raw_reply, diary_triggered).
        raw_reply still contains [EMOTION:xxx] — caller strips it for display.
        """
        turn = self.prepare_turn(
            user_input,
            source=source,
            contact_name=contact_name,
            qq_interaction_instruction=qq_interaction_instruction,
            owner_activity=source in ("terminal", "web", "qq"),
        )
        resp = client.chat.completions.create(
            model=IVY_CHAT_MODEL,
            messages=turn["messages"],
            temperature=ivy_api_temperature(0.9),
        )
        raw_reply     = resp.choices[0].message.content.strip()
        reply_done_at = datetime.now(get_display_tz())
        diary_triggered = self.finish_turn(
            user_input, raw_reply,
            user_sent_at=turn["user_sent_at"],
            reply_done_at=reply_done_at,
            is_owner=turn["is_owner"],
            owner_activity=turn["owner_activity"],
        )
        return raw_reply, diary_triggered
