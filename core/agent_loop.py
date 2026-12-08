"""
core/agent_loop.py — The agent loop (Phase 1).

This is the piece that turns a shard from a chatbot into an agent:

    messages = [shard persona, agent instructions, the task]
    repeat (max MAX_ITERATIONS):
        reply = LLM(messages, tools=registry)
        if reply wants tool calls:
            execute them, append results to messages, continue
            ← the model SEES what happened and re-decides. This edge is agency.
        else:
            return reply as the final report

Shard-agnostic by construction: it only uses the session contract
(prepare_turn gives us persona messages + client + model), so any shard —
Ivy or generic — becomes an agent with zero changes to shard code.

prepare_turn() is side-effect-free (verified: history mutation lives in
finish_turn), so running a task does NOT touch shard memory. The caller
decides what, if anything, gets remembered (Chunk B logs one clean turn).
"""

import json
import re

from core import agent_tools

MAX_ITERATIONS    = 15    # LLM calls per task; training-wheels number, raise later
AGENT_TEMPERATURE = 0.3   # 0.9 makes her charming; in tool calls it makes her
                          # invent file paths. Low while acting, her own voice
                          # still comes through in the final report.

_EMOTION_RE = re.compile(r"\[EMOTION:([^\]]+)\]")

AGENT_MODE_INSTRUCTIONS = f"""【系统：任务执行模式】
主人给你布置了一个任务。你现在可以使用系统提供的工具来实际完成它（工具列表见 tools）。
执行守则：
1. 一步一步来：先观察（比如先 list_dir 看看有什么），再行动。不要凭空假设文件内容。
2. 每次工具调用的真实结果都会回传给你。如果出现【工具错误】，读懂错误信息后换个办法重试。
3. 所有文件操作（read_file/write_file/list_dir）只能在你的工作区内进行，路径一律写相对路径，例如 "notes.txt"。
4. 你的工作区绝对路径是 `{agent_tools.WORKSPACE}`。run_command 默认就在这个目录里运行，
   所以在命令里用相对路径（如 "Yadon"）即可直接命中工作区内的东西——不要去猜 $env:USERPROFILE 之类的位置。
   需要把东西移出工作区时，用上面这个绝对路径作为来源。注意 PowerShell 的 Move-Item 移动文件夹到“已存在的同名目录”时会出错，
   稳妥写法是移动内容（如 `Move-Item "Yadon\\*" "目标\\Yadon\\"`）或先确认目标不存在。
5. 部分工具（如 run_command）每次调用都需要主人现场批准。如果主人拒绝了，这是主人的决定——
   不要重复请求同一条命令，换个不需要批准的办法，或者把情况如实汇报。
6. 任务完成（或确认无法完成）后，停止调用工具，改用普通回复向主人汇报。
7. 汇报时保持你自己的人格和语气，但要把"做了什么、结果如何"说清楚，并照常以 [EMOTION:xxx] 结尾。
"""

_DENIED_RESULT = (
    "【操作被拒绝】主人没有批准这次调用。请尊重这个决定：换一个不需要批准的方式继续任务，"
    "或者停下来向主人说明情况。不要原样重试同一个请求。"
)

# Narration-stall guard: a chatty persona sometimes SAYS it will use a tool
# ("来吧，试试看") without actually emitting the call. We catch this by the
# absence of an [EMOTION:xxx] tag — every real final report ends with one, a
# mid-task narration doesn't — and nudge her to actually act (or properly
# conclude). Capped so it can never loop forever.
MAX_STALL_NUDGES = 2
_STALL_NUDGE = (
    "【系统提示】你上面只是用文字描述了要做的事，但并没有真正发起工具调用，也没有给出带 "
    "[EMOTION:xxx] 的最终汇报。如果任务还没完成，请立刻直接调用需要的工具（不要只用文字说你要做什么）；"
    "如果任务确实已经完成，请正常向主人汇报并以 [EMOTION:xxx] 结尾。"
)

_CAP_REACHED_NOTE = (
    "【系统：已达到本次任务的最大步数上限，工具已被收回。"
    "请立刻停止行动，向主人如实汇报：已完成了什么、还剩什么没做完。】"
)


def run_task(session, task: str, on_event=None, confirm=None) -> dict:
    """Run `task` as an agent loop on `session` (any shard).

    on_event: optional callback receiving dicts like
        {"type": "llm_call", "iteration": 1}
        {"type": "tool_call", "tool": "read_file", "args": {...}}
        {"type": "tool_result", "tool": "read_file", "preview": "..."}
        {"type": "done", ...}
    Terminal harness prints these; the web route forwards them over SSE.

    confirm: callable(tool_name, args) -> bool, asked before every tool whose
    risk != "safe". The transport owns the UX (terminal: input() prompt; web:
    SSE event + waiting on the owner's click). If confirm is None, all
    non-safe tools are DENIED — no gate means no dangerous tools, never the
    other way around.

    Returns: {"report", "emotion", "iterations", "hit_cap", "tool_calls"}
    """
    def emit(kind, **data):
        if on_event:
            try:
                on_event({"type": kind, **data})
            except Exception:
                pass  # a broken progress display must never kill the task

    turn   = session.prepare_turn(task)
    client = turn["client"]
    model  = turn["model"]

    # Persona system prompt first, agent instructions second (before history),
    # task already sits at the end as the user message.
    messages = list(turn["messages"])
    messages.insert(1, {"role": "system", "content": AGENT_MODE_INSTRUCTIONS})

    tools       = agent_tools.get_openai_tools()
    tool_calls_made = 0
    stall_nudges    = 0

    for iteration in range(1, MAX_ITERATIONS + 1):
        emit("llm_call", iteration=iteration, max=MAX_ITERATIONS)
        response = client.chat.completions.create(
            model       = model,
            messages    = messages,
            tools       = tools,
            temperature = AGENT_TEMPERATURE,
        )
        msg = response.choices[0].message

        if not msg.tool_calls:
            content = msg.content or ""
            # Narration stall: she described an action but didn't call a tool,
            # and there's no [EMOTION:] tag → not a real report. Nudge once or
            # twice to make her actually act (or properly conclude).
            if _EMOTION_RE.search(content) is None and stall_nudges < MAX_STALL_NUDGES:
                stall_nudges += 1
                emit("stall_nudge", iteration=iteration, attempt=stall_nudges)
                messages.append({"role": "assistant", "content": content})
                messages.append({"role": "system", "content": _STALL_NUDGE})
                continue
            # Otherwise this is her final report.
            report, emotion = _split_emotion(content)
            emit("done", iterations=iteration, tool_calls=tool_calls_made)
            return {
                "report":     report,
                "emotion":    emotion,
                "iterations": iteration,
                "hit_cap":    False,
                "tool_calls": tool_calls_made,
            }

        # Echo her tool request back into the transcript (the API requires the
        # assistant turn that *asked* to precede the tool results).
        messages.append({
            "role":       "assistant",
            "content":    msg.content or "",
            "tool_calls": [
                {
                    "id":   tc.id,
                    "type": "function",
                    "function": {
                        "name":      tc.function.name,
                        "arguments": tc.function.arguments,
                    },
                }
                for tc in msg.tool_calls
            ],
        })

        for tc in msg.tool_calls:
            name = tc.function.name
            try:
                args = json.loads(tc.function.arguments or "{}")
            except json.JSONDecodeError as e:
                # Malformed args happen with every model. The error goes BACK
                # to her as a tool result so she can correct herself.
                result = f"【工具错误】参数不是合法的 JSON：{e}"
                emit("tool_call", tool=name, args=tc.function.arguments)
            else:
                emit("tool_call", tool=name, args=args)
                risk = agent_tools.TOOLS.get(name, {}).get("risk", agent_tools.RISK_DANGEROUS)
                if risk != agent_tools.RISK_SAFE:
                    approved = False
                    if confirm is not None:
                        try:
                            approved = bool(confirm(name, args))
                        except Exception:
                            approved = False  # a broken gate fails CLOSED
                    if approved:
                        emit("confirm_result", tool=name, approved=True)
                        result = agent_tools.execute_tool(name, args)
                    else:
                        emit("confirm_result", tool=name, approved=False)
                        result = _DENIED_RESULT
                else:
                    result = agent_tools.execute_tool(name, args)
            tool_calls_made += 1
            emit("tool_result", tool=name, preview=result[:200])
            messages.append({
                "role":         "tool",
                "tool_call_id": tc.id,
                "content":      result,
            })

    # Cap reached: take the tools away and ask for an honest progress report.
    emit("cap_reached", iterations=MAX_ITERATIONS, tool_calls=tool_calls_made)
    messages.append({"role": "system", "content": _CAP_REACHED_NOTE})
    try:
        response = client.chat.completions.create(
            model=model, messages=messages, temperature=AGENT_TEMPERATURE,
        )
        report, emotion = _split_emotion(response.choices[0].message.content or "")
    except Exception as e:
        report, emotion = f"（任务达到最大步数被停止，汇报生成也失败了：{e}）", "worried"
    emit("done", iterations=MAX_ITERATIONS, tool_calls=tool_calls_made)
    return {
        "report":     report,
        "emotion":    emotion,
        "iterations": MAX_ITERATIONS,
        "hit_cap":    True,
        "tool_calls": tool_calls_made,
    }


def _split_emotion(raw: str) -> tuple[str, str]:
    """Strip [EMOTION:xxx] from the final report. Mirrors speaker.strip_emotion;
    duplicated here because the loop must stay shard-agnostic (can't import
    from shards/Ivy/)."""
    m = _EMOTION_RE.search(raw)
    emotion = m.group(1).strip() if m else "neutral"
    return _EMOTION_RE.sub("", raw).strip(), emotion
