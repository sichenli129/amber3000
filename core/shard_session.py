"""
core/shard_session.py — Generic shard engine for amber3000.

Powers shard #2+ (Nomi and beyond). Ivy does NOT use this — she has her own
fully custom stack in shards/Ivy/.

What this engine DOES (as of v0.2 — crystallization added):
    - Reads persona.txt + core_rules.txt + optional diary_prompt.txt
    - Owns its own DeepSeek client (independent from Ivy's)
    - Persists every turn to shards/<name>/memories/memory_logs.json
    - Loads conversation history from memory_logs.json on init
      (so memory survives across program restarts)
    - Auto-crystallizes diary + structured memory every 50 turns (background threads)
    - Manual crystallization via keyword trigger (e.g. "存入琥珀")
    - Public methods crystallize_diary() / crystallize_structured() for forced runs
    - Injects amber_memory.txt (last 5 lines) + amber.txt (full) into system prompt
    - Auto-archives memory_logs.json at 1000 rounds
    - Auto-archives amber.txt overflow at 500 lines (LLM picks "most precious" line)

What this engine still does NOT do (deliberately, kept simple):
    - No IvyBrain keyword/meme engine
    - No icecream contract system
    - No diary sentinel (atime check)
    - No being-ignored detection

Contract exposed to the registry / CLI / web UI:
    GenericShardSession(shard_name).get_reply(user_input)
        -> (clean_text: str, emotion: str, diary_triggered: bool)
    GenericShardSession(shard_name).prepare_turn(user_input, **kw) -> dict
    GenericShardSession(shard_name).finish_turn(...)               -> bool
        (the streaming pair — same contract as Ivy's custom stack)
    GenericShardSession(shard_name).crystallize_diary()       -> bool
    GenericShardSession(shard_name).crystallize_structured()  -> bool
"""

import os
import re
import json
import threading
from datetime import datetime

from openai import OpenAI

from core import crystallization as cryst
from core.llm_keys import load_deepseek_key


# ── Paths ─────────────────────────────────────────────────────────────────────
_HERE         = os.path.dirname(os.path.abspath(__file__))
_PROJECT_ROOT = os.path.dirname(_HERE)
_SHARDS_DIR   = os.path.join(_PROJECT_ROOT, "shards")


# ── DeepSeek client (independent from Ivy's) ──────────────────────────────────
# Key resolution lives in core/llm_keys.py (env → secrets.json, no hardcoded
# fallback — secrets hardening 2026-07).
_DEEPSEEK_BASE_URL      = "https://api.deepseek.com"
_DEEPSEEK_DEFAULT_MODEL = "deepseek-v4-flash"


def _build_deepseek_client():
    key   = load_deepseek_key(required=True)
    model = (os.environ.get("AMBER_CHAT_MODEL") or _DEEPSEEK_DEFAULT_MODEL).strip()
    client = OpenAI(base_url=_DEEPSEEK_BASE_URL, api_key=key)
    return client, model


# ── Manual crystallization triggers ───────────────────────────────────────────
# Substring match (case-insensitive). When user_input contains ANY of these,
# the shard crystallizes all turns from watermark+1 to current.
# Add more here as you think of them.
MANUAL_TRIGGER_KEYWORDS: list = [
    "存入琥珀",
]


# ── Other constants ───────────────────────────────────────────────────────────
CHAT_HISTORY_WINDOW = 20           # send last N turns to the LLM (matches Ivy)
WARMSTART_TURNS     = 10           # turns pre-loaded from memory_logs.json on init
AMBER_ESSENTIALS_TAIL = 5          # how many recent diary lines to inject
TIMEZONE_NAME = "Asia/Shanghai"    # cosmetic field on log entries (matches Ivy)
_WEEKDAY_CN = "一二三四五六日"


# ── Emotion palette (canonical, shared across all generic shards) ─────────────
# This is the SINGLE SOURCE OF TRUTH for what emotions a generic shard can emit.
# Every generic shard must have shards/<name>/emotions/<emotion>.png for each
# name in this tuple (matches Ivy's 16-emotion set so the web UI can render any
# shard uniformly).
#
# The model is instructed (in the system prompt) to pick EXACTLY ONE of these
# names per reply. _strip_emotion() validates the output and falls back to
# "neutral" if the model emits anything off-palette.
EMOTION_PALETTE: tuple = (
    "angry", "comforting", "confused", "flustered", "focus", "happy",
    "neutral", "proud", "sad", "shy", "skeptical", "smug",
    "speechless", "surprised", "thinking", "worried",
)
_EMOTION_PALETTE_SET = frozenset(EMOTION_PALETTE)


# ── Emotion tag parsing (mirror Ivy's format) ────────────────────────────────
_EMOTION_RE = re.compile(r'\[EMOTION:([^\]]+)\]')


def _strip_emotion(text: str) -> tuple[str, str]:
    """Return (clean_text, emotion_name).

    - If tag absent → emotion = "neutral".
    - If tag present but the name is not in EMOTION_PALETTE → emotion = "neutral"
      (defensive: protects against the model occasionally going off-script).
    - Otherwise → emotion = the matched palette name (lowercased + stripped).
    """
    m = _EMOTION_RE.search(text)
    if m:
        raw = m.group(1).strip().lower()
        emotion = raw if raw in _EMOTION_PALETTE_SET else "neutral"
    else:
        emotion = "neutral"
    clean = _EMOTION_RE.sub("", text).strip()
    return clean, emotion


def _build_emotion_instruction() -> str:
    """Build the strict per-turn instruction. Called every system prompt build."""
    return (
        "【表情标签 — 必须严格遵守】\n"
        "每段回复必须以 [EMOTION:xxx] 结尾，xxx 必须从以下 "
        f"{len(EMOTION_PALETTE)} 个名称中精确选择一个（小写、英文、原样拼写，"
        "不允许自创或翻译）：\n"
        f"  {', '.join(EMOTION_PALETTE)}\n"
        "根据本次回复的情绪基调选择最贴切的一个。标签只出现一次，放在整段回复的最后。"
    )


# ── Generic session ───────────────────────────────────────────────────────────
class GenericShardSession:
    """One conversation with a generic shard. Memory persists across program
    restarts via memory_logs.json + amber.txt + amber_memory.txt."""

    def __init__(self, shard_name: str, owner_name: str = ""):
        self.shard_name = shard_name
        self.owner_name = owner_name
        self.shard_dir  = os.path.join(_SHARDS_DIR, shard_name)

        if not os.path.isdir(self.shard_dir):
            raise FileNotFoundError(
                f"Shard folder not found: {self.shard_dir}\n"
                f"Expected shards/{shard_name}/ to exist."
            )

        # ── Static identity files ────────────────────────────────────────────
        self.persona    = self._read_text("persona.txt")
        self.core_rules = self._read_text("core_rules.txt")
        self.diary_prompt_override = self._read_text("diary_prompt.txt")  # may be ""

        # ── LLM client ───────────────────────────────────────────────────────
        self.client, self.model = _build_deepseek_client()

        # ── Memory layout ────────────────────────────────────────────────────
        self.memories_dir       = os.path.join(self.shard_dir, "memories")
        self.memory_log_path    = os.path.join(self.memories_dir, "memory_logs.json")
        self.amber_path         = os.path.join(self.memories_dir, "amber.txt")
        self.amber_memory_path  = os.path.join(self.memories_dir, "amber_memory.txt")
        self.crystal_state_path = os.path.join(self.memories_dir, "crystal_state.json")
        self.stories_dir        = os.path.join(self.memories_dir, "memory_stories")
        self.amber_archive_dir  = os.path.join(self.memories_dir, "memory_ambers")
        self.resin_dir          = os.path.join(self.shard_dir, "resin")
        self._ensure_memories_layout()

        # ── Thread safety ────────────────────────────────────────────────────
        self._file_lock = threading.Lock()

        # ── Load persistent state ────────────────────────────────────────────
        # Mirrors Ivy's pattern (post-warmstart pass):
        #   - turn_count + watermark: persist (drives crystallization triggers)
        #   - _history: warm-start with the last WARMSTART_TURNS turns from
        #     memory_logs.json so the model has recent raw context right after
        #     a restart. Older context still comes from amber.txt + amber_memory.txt.
        self._turn_count = self._count_turns_in_log()         # int >= 0
        self._watermark  = self._read_watermark_turn()        # int >= 0
        self._history    = self._load_warmstart_history(WARMSTART_TURNS)

        print(
            f"[{shard_name}] generic shard ready | model={self.model} | "
            f"turn_count={self._turn_count} | watermark={self._watermark}"
        )

    # ╔════════════════════════════════════════════════════════════════════════╗
    # ║ Static-file helpers                                                    ║
    # ╚════════════════════════════════════════════════════════════════════════╝
    def _read_text(self, filename: str) -> str:
        path = os.path.join(self.shard_dir, filename)
        if not os.path.exists(path):
            return ""
        try:
            with open(path, "r", encoding="utf-8") as f:
                return f.read().strip()
        except Exception as e:
            print(f"[{self.shard_name}] warn: failed to read {filename}: {e}")
            return ""

    # ╔════════════════════════════════════════════════════════════════════════╗
    # ║ Memory layout / persistence                                            ║
    # ╚════════════════════════════════════════════════════════════════════════╝
    def _ensure_memories_layout(self) -> None:
        """Create the memories/ folder and required files on first run."""
        os.makedirs(self.memories_dir,      exist_ok=True)
        os.makedirs(self.stories_dir,       exist_ok=True)
        os.makedirs(self.amber_archive_dir, exist_ok=True)

        if not os.path.exists(self.memory_log_path):
            with open(self.memory_log_path, "w", encoding="utf-8") as f:
                json.dump([], f)
        if not os.path.exists(self.amber_path):
            open(self.amber_path, "a", encoding="utf-8").close()
        if not os.path.exists(self.amber_memory_path):
            open(self.amber_memory_path, "a", encoding="utf-8").close()
        if not os.path.exists(self.crystal_state_path):
            with open(self.crystal_state_path, "w", encoding="utf-8") as f:
                json.dump({"last_crystallized_turn": 0, "last_crystallized_at": None}, f)

    def _count_turns_in_log(self) -> int:
        try:
            with open(self.memory_log_path, "r", encoding="utf-8") as f:
                return len(json.load(f))
        except Exception:
            return 0

    def _load_warmstart_history(self, n: int) -> list:
        """Read the last `n` entries from memory_logs.json and convert to the
        [{role, content}, ...] shape used as LLM history. Returns [] on any
        error or if the log is empty. Bounded warmstart — does NOT replay the
        entire history (that's what amber.txt / amber_memory.txt are for)."""
        try:
            with open(self.memory_log_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, list) or not data:
                return []
            recent  = data[-int(n):] if n > 0 else []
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
            print(f"[{self.shard_name}] warn: warmstart history load failed: {e}")
            return []

    def _read_watermark_turn(self) -> int:
        try:
            with open(self.crystal_state_path, "r", encoding="utf-8") as f:
                return int(json.load(f).get("last_crystallized_turn", 0))
        except Exception:
            return 0

    def _write_watermark_turn(self, turn_index: int) -> None:
        try:
            with open(self.crystal_state_path, "w", encoding="utf-8") as f:
                json.dump({
                    "last_crystallized_turn": int(turn_index),
                    "last_crystallized_at":   datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                }, f, ensure_ascii=False, indent=2)
            self._watermark = int(turn_index)
        except Exception as e:
            print(f"[{self.shard_name}] 警告：写入 crystal_state.json 失败: {e}")

    def _log_turn(self, user_input: str, assistant_output: str,
                  user_sent_at: datetime, reply_done_at: datetime) -> bool:
        """Append one turn to memory_logs.json. Advances self._turn_count.
        Returns True if this write triggered the 1000-round archive."""
        triggered_amber_event = False
        with self._file_lock:
            try:
                with open(self.memory_log_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except Exception:
                data = []

            current_turn = len(data) + 1
            weekday      = f"星期{_WEEKDAY_CN[reply_done_at.weekday()]}"
            entry = {
                "turn_index":   current_turn,
                "timezone":     TIMEZONE_NAME,
                "timestamp":    reply_done_at.strftime("%Y-%m-%d %H:%M:%S"),
                "weekday":      weekday,
                "user_sent_at": user_sent_at.strftime("%Y-%m-%d %H:%M:%S"),
                "user":         user_input,
                "assistant":    assistant_output,
            }
            data.append(entry)
            self._turn_count = current_turn

            try:
                with open(self.memory_log_path, "w", encoding="utf-8") as f:
                    json.dump(data, f, ensure_ascii=False, indent=2)
            except Exception as e:
                print(f"[{self.shard_name}] 警告：写入 memory_logs.json 失败: {e}")

            print(f"[{self.shard_name}] 记忆同步 当前轮次: {current_turn}/{cryst.MEMORY_MAX_ROUNDS}")

        # Outside the lock — archive uses its own locking inside the function.
        if self._turn_count >= cryst.MEMORY_MAX_ROUNDS:
            triggered_amber_event = cryst.archive_memory_logs(
                shard_name      = self.shard_name,
                memory_log_path = self.memory_log_path,
                stories_dir     = self.stories_dir,
                file_lock       = self._file_lock,
            )
            if triggered_amber_event:
                # Log reset to []; turn count resets to 0; watermark stays as-is
                # (we already crystallized whatever was sealed; the archive is
                # historical).
                self._turn_count = 0
                self._write_watermark_turn(0)
        return triggered_amber_event

    # ╔════════════════════════════════════════════════════════════════════════╗
    # ║ Crystallization triggering                                             ║
    # ╚════════════════════════════════════════════════════════════════════════╝
    def _unsealed_count(self) -> int:
        return max(0, self._turn_count - self._watermark)

    def _detect_manual_trigger(self, user_input: str) -> str:
        """Return the matched keyword, or '' if none matched."""
        s = (user_input or "").lower()
        for kw in MANUAL_TRIGGER_KEYWORDS:
            if kw.lower() in s:
                return kw
        return ""

    def _load_unsealed_turns(self) -> list:
        """Read memory_logs.json, return entries from watermark+1 to current."""
        try:
            with open(self.memory_log_path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            return []
        # turn_index is 1-based; list index is 0-based.
        # Unsealed = entries with turn_index > self._watermark.
        return [e for e in data if e.get("turn_index", 0) > self._watermark]

    def _spawn_crystallization(self, label: str) -> None:
        """Snapshot the unsealed turns, advance watermark IMMEDIATELY (to prevent
        duplicate spawns), then fire daemon threads for diary + structured.

        Failure handling: if EITHER daemon thread fails (LLM error, exception),
        the watermark is rolled back to its previous value so those turns will
        be re-attempted on the next trigger (manual or auto). Successful side
        may be duplicated on retry — acceptable cost for not losing data.
        """
        unsealed = self._load_unsealed_turns()
        if not unsealed:
            return

        prev_watermark = self._watermark
        sealed_up_to   = self._turn_count
        # Advance watermark NOW — concurrent triggers won't double-process.
        self._write_watermark_turn(sealed_up_to)
        print(f"[{self.shard_name}] 触发琥珀结晶 ({label})：封存 {len(unsealed)} 轮，至轮次 {sealed_up_to}")

        diary_prompt_text = self.diary_prompt_override or cryst.build_default_diary_prompt(
            shard_name = self.shard_name,
            persona    = self.persona,
            core_rules = self.core_rules,
        )

        # Per-cycle outcome tracker. Both threads write here; whoever finishes
        # last triggers the rollback decision.
        outcome = {"diary": None, "structured": None, "lock": threading.Lock()}

        def _check_rollback():
            with outcome["lock"]:
                if outcome["diary"] is None or outcome["structured"] is None:
                    return  # at least one thread still running
                if outcome["diary"] and outcome["structured"]:
                    return  # both ok, watermark stays at sealed_up_to
                # At least one failed — roll back so the next trigger retries
                # the whole batch.
                print(
                    f"[{self.shard_name}] 琥珀结晶失败 (diary={outcome['diary']}, "
                    f"structured={outcome['structured']})，水位线回滚 {sealed_up_to} → {prev_watermark}"
                )
                self._write_watermark_turn(prev_watermark)

        def _run_diary():
            ok = False
            try:
                ok = cryst.crystallize_diary(
                    shard_name        = self.shard_name,
                    diary_prompt_text = diary_prompt_text,
                    recent_turns      = unsealed,
                    output_path       = self.amber_memory_path,
                    file_lock         = self._file_lock,
                    client            = self.client,
                    model             = self.model,
                    resin_dir         = self.resin_dir,
                )
            except Exception as e:
                print(f"[{self.shard_name}] 琥珀日记线程异常: {e}")
            finally:
                outcome["diary"] = bool(ok)
                _check_rollback()

        def _run_structured():
            ok = False
            try:
                ok = cryst.crystallize_structured(
                    shard_name   = self.shard_name,
                    recent_turns = unsealed,
                    output_path  = self.amber_path,
                    file_lock    = self._file_lock,
                    client       = self.client,
                    model        = self.model,
                )
                # Archive overflow check only runs on success — no point if the
                # write didn't happen.
                if ok:
                    cryst.archive_amber_overflow(
                        shard_name  = self.shard_name,
                        amber_path  = self.amber_path,
                        archive_dir = self.amber_archive_dir,
                        file_lock   = self._file_lock,
                        client      = self.client,
                        model       = self.model,
                    )
            except Exception as e:
                print(f"[{self.shard_name}] 结构化记忆线程异常: {e}")
            finally:
                outcome["structured"] = bool(ok)
                _check_rollback()

        threading.Thread(target=_run_diary,      daemon=True).start()
        threading.Thread(target=_run_structured, daemon=True).start()

    # ╔════════════════════════════════════════════════════════════════════════╗
    # ║ System prompt assembly                                                 ║
    # ╚════════════════════════════════════════════════════════════════════════╝
    def _load_amber_essentials(self) -> str:
        """Last 5 non-empty lines of amber_memory.txt (recent diary fragments)."""
        try:
            with open(self.amber_memory_path, "r", encoding="utf-8") as f:
                lines = [ln.strip() for ln in f.readlines() if ln.strip()]
            return "\n".join(lines[-AMBER_ESSENTIALS_TAIL:])
        except Exception:
            return ""

    def _load_amber_rules(self) -> str:
        """Full amber.txt content (structured facts), with empty lines stripped."""
        try:
            with open(self.amber_path, "r", encoding="utf-8") as f:
                lines = [ln.rstrip("\n") for ln in f.readlines() if ln.strip()]
            return "\n".join(lines)
        except Exception:
            return ""

    def _build_system_prompt(self, system_note: str = "") -> str:
        parts = []
        if self.persona:
            parts.append(self.persona)
        if self.core_rules:
            parts.append("【核心人格守则】\n" + self.core_rules)

        # Inject persisted memory so crystallization actually affects future replies.
        essentials = self._load_amber_essentials()
        if essentials:
            parts.append("【最近的日记片段（amber_memory.txt）】\n" + essentials)
        amber_rules = self._load_amber_rules()
        if amber_rules:
            parts.append("【关于用户的长期记忆（amber.txt）】\n" + amber_rules)

        # Emotion tag instruction. Lists ALL valid emotions explicitly so the
        # model can't drift off-palette. _strip_emotion validates output and
        # falls back to "neutral" if the model still goes off-script somehow.
        parts.append(_build_emotion_instruction())

        if system_note:
            parts.append(system_note)

        return "\n\n".join(parts)

    # ╔════════════════════════════════════════════════════════════════════════╗
    # ║ Public API                                                             ║
    # ╚════════════════════════════════════════════════════════════════════════╝
    # Shared helpers used by both get_reply (CLI, sync) and prepare_turn /
    # finish_turn (web UI, streaming). Keeps the manual-trigger detection and
    # post-turn bookkeeping in one place so they can't drift apart.

    def _build_turn_messages(self, user_input: str) -> tuple[list, str]:
        """Returns (messages_list, matched_keyword). Handles manual trigger
        detection + system note injection."""
        matched_kw = self._detect_manual_trigger(user_input)
        system_note = ""
        if matched_kw:
            est_n = self._unsealed_count() + 1
            system_note = (
                f"[系统：用户在本轮输入中触发了关键词「{matched_kw}」，"
                f"正在为你后台封存 {est_n} 轮对话到琥珀记忆中。"
                f"你可以自然地回应他/她，无需复述这段系统提示。]"
            )
        messages = [{"role": "system", "content": self._build_system_prompt(system_note)}]
        if self._history:
            messages.extend(self._history[-CHAT_HISTORY_WINDOW * 2:])  # *2 = user+asst pairs
        messages.append({"role": "user", "content": user_input})
        return messages, matched_kw

    def _persist_and_maybe_crystallize(self, user_input: str, assistant_text: str,
                                       user_sent_at: datetime, reply_done_at: datetime,
                                       matched_kw: str) -> bool:
        """Shared post-turn bookkeeping: append to history, log to disk, fire
        crystallization if needed. Returns diary_triggered."""
        self._history.append({"role": "user",      "content": user_input})
        self._history.append({"role": "assistant", "content": assistant_text})
        diary_triggered = self._log_turn(user_input, assistant_text, user_sent_at, reply_done_at)

        # Manual wins over auto. Auto fires at exact %50 marks when there's
        # actually new (unsealed) work to do.
        if matched_kw:
            self._spawn_crystallization(label=f"manual:{matched_kw}")
        elif self._turn_count > 0 and self._turn_count % cryst.CRYSTALLIZE_INTERVAL == 0 \
                                  and self._turn_count > self._watermark:
            self._spawn_crystallization(label=f"auto@{self._turn_count}")
        return diary_triggered

    def get_reply(self, user_input: str) -> tuple[str, str, bool]:
        """Non-streaming reply (CLI path). Returns (clean_text, emotion, diary_triggered).

        diary_triggered = True only when the 1000-round memory_logs archive fires
        on this turn (matches Ivy's "amber moment" semantics).
        """
        user_sent_at = datetime.now()
        messages, matched_kw = self._build_turn_messages(user_input)
        response = self.client.chat.completions.create(
            model       = self.model,
            messages    = messages,
            temperature = 0.9,
        )
        raw = response.choices[0].message.content or ""
        reply_done_at = datetime.now()
        diary_triggered = self._persist_and_maybe_crystallize(
            user_input, raw, user_sent_at, reply_done_at, matched_kw,
        )
        clean, emotion = _strip_emotion(raw)
        return clean, emotion, diary_triggered

    # ── Streaming API (web UI path) — same contract as Ivy's Session ────────
    def prepare_turn(self, user_input: str, **kwargs) -> dict:
        """Build the turn for streaming callers. Returns a dict containing
        everything /api/chat needs to make the API call AND everything
        finish_turn will need afterwards.

        The web UI is shard-agnostic: it does
            turn = session.prepare_turn(user_input)
            turn['client'].chat.completions.create(
                model=turn['model'], messages=turn['messages'],
                temperature=turn['temperature'], stream=True,
            )
        ...without knowing whether `session` is Ivy's custom one or generic.
        """
        user_sent_at = datetime.now()
        messages, matched_kw = self._build_turn_messages(user_input)
        return {
            "messages":     messages,
            "client":       self.client,
            "model":        self.model,
            "temperature":  0.9,
            "user_sent_at": user_sent_at,
            "is_owner":     True,
            "matched_kw":   matched_kw,   # web UI passes back via finish_turn
        }

    def finish_turn(self, user_message: str, full_text: str, *,
                    user_sent_at: datetime, reply_done_at: datetime,
                    is_owner: bool = True, matched_kw: str = "",
                    **_ignored) -> bool:
        """Persist this turn + fire crystallization if needed. **_ignored swallows
        any extra kwargs the web UI passes that this shard doesn't care about."""
        return self._persist_and_maybe_crystallize(
            user_message, full_text, user_sent_at, reply_done_at, matched_kw,
        )

    # ── Public manual triggers (callable from outside, e.g. tests / web UI) ──
    def crystallize_diary(self) -> bool:
        """Force-run diary crystallization on all currently-unsealed turns.
        Advances the watermark to current turn count. Returns False if nothing
        unsealed."""
        unsealed = self._load_unsealed_turns()
        if not unsealed:
            print(f"[{self.shard_name}] 没有未封存的对话，跳过 crystallize_diary。")
            return False
        self._write_watermark_turn(self._turn_count)

        diary_prompt_text = self.diary_prompt_override or cryst.build_default_diary_prompt(
            shard_name = self.shard_name,
            persona    = self.persona,
            core_rules = self.core_rules,
        )
        return cryst.crystallize_diary(
            shard_name        = self.shard_name,
            diary_prompt_text = diary_prompt_text,
            recent_turns      = unsealed,
            output_path       = self.amber_memory_path,
            file_lock         = self._file_lock,
            client            = self.client,
            model             = self.model,
            resin_dir         = self.resin_dir,
        )

    def crystallize_structured(self) -> bool:
        """Force-run structured crystallization on all currently-unsealed turns.
        NOTE: does NOT advance the watermark on its own — call alongside
        crystallize_diary() if you want both. (Watermark advance happens once
        per crystallization cycle to keep them coupled.)"""
        unsealed = self._load_unsealed_turns()
        if not unsealed:
            print(f"[{self.shard_name}] 没有未封存的对话，跳过 crystallize_structured。")
            return False
        ok = cryst.crystallize_structured(
            shard_name   = self.shard_name,
            recent_turns = unsealed,
            output_path  = self.amber_path,
            file_lock    = self._file_lock,
            client       = self.client,
            model        = self.model,
        )
        cryst.archive_amber_overflow(
            shard_name  = self.shard_name,
            amber_path  = self.amber_path,
            archive_dir = self.amber_archive_dir,
            file_lock   = self._file_lock,
            client      = self.client,
            model       = self.model,
        )
        return ok
