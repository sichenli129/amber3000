"""
core/agent_tools.py — Tool registry for the agent loop (Phase 1).

A "tool" = a plain Python function + an OpenAI-style JSON schema + a risk level.
The registry is the shelf; Phase 2's MCP client will add store-bought tools
onto this same shelf, so the agent loop never needs to know where a tool
came from.

Design rules:
  1. Every file operation is JAILED to <project_root>/agent_workspace/.
     _safe_path() rejects any path that resolves outside it (e.g. "..\\secrets.json").
  2. Tool errors are returned as STRINGS, not raised — the model reads the
     error text and adapts. To the agent loop, a failed tool is data, not a crash.
  3. Risk levels: "safe" runs freely, "guarded"/"dangerous" will require
     owner confirmation once the web UI gate exists (Chunk C). The terminal
     harness runs everything; the registry just carries the label.
"""

import ipaddress
import json
import os
import re
import socket
import subprocess
from pathlib import Path
from urllib.parse import urlparse

import requests

PROJECT_ROOT = Path(__file__).resolve().parents[1]
WORKSPACE    = PROJECT_ROOT / "agent_workspace"


def _load_tavily_key() -> str:
    """Resolve the Tavily API key: TAVILY_API_KEY env wins, else secrets.json.

    agent_tools stays self-contained (no app.py import) so the tool works the
    same from the web UI, cli.py, agent_test.py, and the eval harness.
    """
    env = os.environ.get("TAVILY_API_KEY", "").strip()
    if env:
        return env
    try:
        with open(PROJECT_ROOT / "secrets.json", "r", encoding="utf-8") as f:
            key = ((json.load(f).get("tavily") or {}).get("api_key") or "").strip()
    except Exception:
        return ""
    return "" if "PASTE" in key.upper() else key

RISK_SAFE      = "safe"
RISK_GUARDED   = "guarded"
RISK_DANGEROUS = "dangerous"

# The gate rule (enforced by agent_loop): risk != "safe" → owner must approve
# each call. Workspace-jailed file ops are "safe" BECAUSE of the jail; anything
# that reaches outside the jail (run_command) is "dangerous". Phase 2 MCP tools
# will default to "guarded" until the owner promotes them.

READ_CHAR_CAP   = 30_000   # max chars returned by read_file (keeps prompts sane)
FETCH_CHAR_CAP  = 30_000   # max chars returned by fetch_url
CMD_OUTPUT_CAP  = 10_000   # max chars of command output returned
CMD_TIMEOUT_SEC = 60       # hard wall-clock limit per command

# web_search (Tavily). Free tier is 1000 credits/month, so defaults stay cheap:
# search_depth="basic" = 1 credit/call, results capped low. See 花钱的地方.txt.
TAVILY_URL          = "https://api.tavily.com/search"
SEARCH_MAX_RESULTS  = 8        # hard ceiling on results per call
SEARCH_SNIPPET_CAP  = 800      # max chars of snippet shown per result


class ToolError(Exception):
    """Raised inside tool functions; execute_tool converts it to an error string."""


def _safe_path(rel_path: str) -> Path:
    """Resolve rel_path inside WORKSPACE; refuse anything that escapes it.

    The model WILL eventually try paths like "../secrets.json" — not maliciously,
    just confusedly. resolve() collapses ".." before we compare, so symlink-free
    escapes are caught regardless of how they're spelled.
    """
    WORKSPACE.mkdir(exist_ok=True)
    p = (WORKSPACE / str(rel_path)).resolve()
    if p != WORKSPACE and WORKSPACE not in p.parents:
        raise ToolError(
            f"路径越界：'{rel_path}' 解析到了工作区 agent_workspace/ 之外，已拒绝。"
            f"只能使用工作区内的相对路径，例如 'notes.txt' 或 '子文件夹/文件.txt'。"
        )
    return p


# ── Tool implementations ──────────────────────────────────────────────────────

def tool_list_dir(path: str = ".") -> str:
    target = _safe_path(path)
    if not target.exists():
        raise ToolError(f"文件夹不存在：{path}")
    if not target.is_dir():
        raise ToolError(f"'{path}' 是一个文件，不是文件夹。要读取它请用 read_file。")
    entries = sorted(target.iterdir(), key=lambda e: (e.is_file(), e.name))
    if not entries:
        return f"文件夹 '{path}' 是空的。"
    lines = []
    for e in entries:
        if e.is_dir():
            lines.append(f"[目录] {e.name}/")
        else:
            lines.append(f"[文件] {e.name}  ({e.stat().st_size} 字节)")
    return "\n".join(lines)


def tool_read_file(path: str) -> str:
    target = _safe_path(path)
    if not target.exists():
        raise ToolError(f"文件不存在：{path}。可以先用 list_dir 看看工作区里有什么。")
    if target.is_dir():
        raise ToolError(f"'{path}' 是文件夹，不是文件。请用 list_dir 查看它。")
    try:
        text = target.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        raise ToolError(f"'{path}' 不是 UTF-8 文本文件（可能是图片或二进制文件），无法读取。")
    if len(text) > READ_CHAR_CAP:
        return text[:READ_CHAR_CAP] + f"\n\n【系统：文件太长，已截断。原文共 {len(text)} 字符。】"
    return text if text else "（文件是空的）"


def tool_write_file(path: str, content: str) -> str:
    target = _safe_path(path)
    existed = target.exists()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    verb = "覆盖" if existed else "创建"
    return f"已{verb}文件 '{path}'（{len(content)} 字符）。"


_TAG_RE        = re.compile(r"<(script|style)[^>]*>.*?</\1>", re.S | re.I)
_HTML_TAG_RE   = re.compile(r"<[^>]+>")
_BLANKLINES_RE = re.compile(r"\n{3,}")


def tool_fetch_url(url: str) -> str:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise ToolError(f"只支持 http/https 链接，收到：{url}")
    # Light SSRF guard: refuse private/loopback hosts so a confused model can't
    # poke the Flask server itself (or the router) through this tool.
    try:
        addr = socket.getaddrinfo(parsed.hostname, None)[0][4][0]
        if ipaddress.ip_address(addr).is_private or ipaddress.ip_address(addr).is_loopback:
            raise ToolError(f"拒绝访问内网/本机地址：{parsed.hostname}")
    except (socket.gaierror, ValueError) as e:
        raise ToolError(f"无法解析主机名 {parsed.hostname}：{e}")

    try:
        resp = requests.get(url, timeout=20, headers={"User-Agent": "amber3000-agent/0.1"})
    except requests.RequestException as e:
        raise ToolError(f"请求失败：{e}")

    ctype = resp.headers.get("content-type", "")
    if "html" in ctype:
        text = _TAG_RE.sub("", resp.text)
        text = _HTML_TAG_RE.sub(" ", text)
        text = _BLANKLINES_RE.sub("\n\n", text)
        text = "\n".join(line.strip() for line in text.splitlines() if line.strip())
    elif "text" in ctype or "json" in ctype or "xml" in ctype:
        text = resp.text
    else:
        return f"【提示】该链接返回的是 {ctype or '未知类型'}（非文本），共 {len(resp.content)} 字节，无法以文本读取。"

    header = f"[HTTP {resp.status_code}] {url}\n\n"
    if len(text) > FETCH_CHAR_CAP:
        return header + text[:FETCH_CHAR_CAP] + f"\n\n【系统：网页太长，已截断。原文共 {len(text)} 字符。】"
    return header + (text if text.strip() else "（页面没有可读文本）")


def tool_web_search(query: str, max_results: int = 5) -> str:
    """Search the live web via Tavily and return ranked results for the model.

    Discovery half of the web toolset: use this to FIND pages, then fetch_url a
    promising link to read it in full. Read-only, so RISK_SAFE.
    """
    query = (query or "").strip()
    if not query:
        raise ToolError("搜索关键词不能为空。")

    key = _load_tavily_key()
    if not key:
        raise ToolError(
            "没有配置 Tavily API key，无法联网搜索。请在 secrets.json 里加上 "
            '{"tavily": {"api_key": "tvly-..."}}，或设置环境变量 TAVILY_API_KEY。'
        )

    try:
        n = int(max_results)
    except (TypeError, ValueError):
        n = 5
    n = max(1, min(n, SEARCH_MAX_RESULTS))

    try:
        resp = requests.post(
            TAVILY_URL,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {key}",
            },
            json={
                "query": query,
                "search_depth": "basic",   # 1 credit/call — protects the free quota
                "max_results": n,
                "include_answer": True,
            },
            timeout=25,
        )
    except requests.RequestException as e:
        raise ToolError(f"搜索请求失败：{e}")

    if resp.status_code == 401:
        raise ToolError("Tavily 拒绝了这个 API key（401 未授权），请检查 secrets.json 里的 key。")
    if resp.status_code == 429:
        raise ToolError("Tavily 额度用完或触发限流（429）。免费额度是每月 1000 次，可在控制台查看/升级。")
    if resp.status_code != 200:
        raise ToolError(f"Tavily 返回错误 HTTP {resp.status_code}：{resp.text[:300]}")

    try:
        data = resp.json()
    except ValueError:
        raise ToolError(f"无法解析 Tavily 的返回内容：{resp.text[:300]}")

    results = data.get("results") or []
    if not results and not data.get("answer"):
        return f"没有搜到关于「{query}」的结果。"

    parts = [f"【搜索】{query}"]
    answer = (data.get("answer") or "").strip()
    if answer:
        parts.append(f"\n摘要：{answer}")

    if results:
        parts.append("\n结果：")
        for i, r in enumerate(results, 1):
            title = (r.get("title") or "(无标题)").strip()
            url   = (r.get("url") or "").strip()
            score = r.get("score")
            snippet = (r.get("content") or "").strip().replace("\n", " ")
            if len(snippet) > SEARCH_SNIPPET_CAP:
                snippet = snippet[:SEARCH_SNIPPET_CAP] + "…"
            score_txt = f"[{score:.2f}] " if isinstance(score, (int, float)) else ""
            parts.append(f"{i}. {score_txt}{title}\n   {url}\n   {snippet}")
        parts.append("\n如需读取某个链接的全文，请用 fetch_url。")

    return "\n".join(parts)


def tool_run_command(command: str) -> str:
    """Runs in PowerShell with cwd = the workspace. The command itself can
    reach the whole machine — that is exactly why this tool is RISK_DANGEROUS
    and every call goes through the owner's confirm gate."""
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", command],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=CMD_TIMEOUT_SEC,
            cwd=str(WORKSPACE),
        )
    except subprocess.TimeoutExpired:
        raise ToolError(f"命令超时（>{CMD_TIMEOUT_SEC} 秒），已强制终止。")

    out = (proc.stdout or "").strip()
    err = (proc.stderr or "").strip()
    parts = [f"[退出码 {proc.returncode}]"]
    if out:
        parts.append(out[:CMD_OUTPUT_CAP] + ("\n【输出已截断】" if len(out) > CMD_OUTPUT_CAP else ""))
    if err:
        parts.append("[stderr]\n" + err[:2000])
    if not out and not err:
        parts.append("（命令没有输出）")
    return "\n".join(parts)


def tool_pet_face(emotion: str = "neutral") -> str:
    """Show one of the 17 amber3000 pixel faces on the pet pendant's screen.

    Blocking variant so the shard hears back whether the body answered.
    Lazy import keeps agent_tools loadable when the mcp SDK isn't installed
    (pet_body → mcp_sse → mcp package)."""
    from core import pet_body
    return pet_body.show_emotion(emotion, block=True)


# ── The registry (the shelf) ──────────────────────────────────────────────────

TOOLS = {
    "list_dir": {
        "func": tool_list_dir,
        "risk": RISK_SAFE,
        "schema": {
            "name": "list_dir",
            "description": "列出工作区（agent_workspace）中某个文件夹里的所有文件和子文件夹。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "相对路径，省略或 '.' 表示工作区根目录",
                    },
                },
                "required": [],
            },
        },
    },
    "read_file": {
        "func": tool_read_file,
        "risk": RISK_SAFE,
        "schema": {
            "name": "read_file",
            "description": "读取工作区内一个文本文件的全部内容。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "工作区内的相对路径，例如 'notes.txt'",
                    },
                },
                "required": ["path"],
            },
        },
    },
    "write_file": {
        "func": tool_write_file,
        # Safe BECAUSE of the jail — a write that can only land inside
        # agent_workspace/ can't hurt anything the owner didn't put there.
        "risk": RISK_SAFE,
        "schema": {
            "name": "write_file",
            "description": "在工作区内创建或覆盖一个文本文件。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "工作区内的相对路径，例如 'summary.txt'",
                    },
                    "content": {
                        "type": "string",
                        "description": "要写入的完整文件内容",
                    },
                },
                "required": ["path", "content"],
            },
        },
    },
    "fetch_url": {
        "func": tool_fetch_url,
        "risk": RISK_SAFE,
        "schema": {
            "name": "fetch_url",
            "description": "下载一个网页并返回它的文本内容（HTML 标签已去除）。只支持 http/https。",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {
                        "type": "string",
                        "description": "完整的网址，例如 'https://example.com/page'",
                    },
                },
                "required": ["url"],
            },
        },
    },
    "web_search": {
        "func": tool_web_search,
        # Read-only web search (Tavily). Safe like fetch_url — no machine side
        # effects, only spends the search quota.
        "risk": RISK_SAFE,
        "schema": {
            "name": "web_search",
            "description": (
                "联网搜索：用一句自然语言查询，返回排序后的网页结果"
                "（标题、网址、相关度分数、摘要片段）和一个综合答案。"
                "适合查最新信息、发现网址。想读某个结果的全文时，再用 fetch_url。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "搜索关键词或问题，例如 '2026 年最好的本地大模型'",
                    },
                    "max_results": {
                        "type": "integer",
                        "description": f"返回结果数量，1-{SEARCH_MAX_RESULTS}，默认 5",
                    },
                },
                "required": ["query"],
            },
        },
    },
    "pet_face": {
        "func": tool_pet_face,
        # SAFE by owner's decision (2026-07-11): the only thing this can do
        # is change which cartoon face the pendant screen shows — no storage,
        # no motion, no audio. Shards may emote freely without the gate.
        "risk": RISK_SAFE,
        "schema": {
            "name": "pet_face",
            "description": (
                "把宠物机身（AMBER PET 吊坠）的屏幕切换成指定表情的像素脸。"
                "机身不在线时会返回失败说明，不影响别的事。"
                "注意：平时聊天里的 [EMOTION:xxx] 标签会自动同步到机身，"
                "只有想单独控制机身表情时才需要这个工具。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "emotion": {
                        "type": "string",
                        "description": (
                            "表情名，17 选 1：angry, comforting, confused, flustered, "
                            "focus, happy, neutral, proud, sad, shy, skeptical, smug, "
                            "speechless, surprised, thinking, worried, sleepy"
                        ),
                    },
                },
                "required": ["emotion"],
            },
        },
    },
    "run_command": {
        "func": tool_run_command,
        "risk": RISK_DANGEROUS,
        "schema": {
            "name": "run_command",
            "description": (
                "在 PowerShell 中执行一条命令（工作目录是 agent_workspace）。"
                "每次调用都需要主人在界面上点击批准后才会真正执行；被拒绝是正常情况，"
                "请尊重主人的决定并换个方式或如实汇报。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {
                        "type": "string",
                        "description": "要执行的 PowerShell 命令，一条字符串",
                    },
                },
                "required": ["command"],
            },
        },
    },
}


def get_openai_tools() -> list:
    """The registry in the shape the OpenAI SDK's tools= parameter expects."""
    return [{"type": "function", "function": t["schema"]} for t in TOOLS.values()]


def execute_tool(name: str, args: dict) -> str:
    """Run a registered tool. ALWAYS returns a string — errors come back as
    【工具错误】 text so the model can read what went wrong and try again."""
    entry = TOOLS.get(name)
    if entry is None:
        return f"【工具错误】不存在名为 '{name}' 的工具。可用工具：{', '.join(TOOLS)}"
    try:
        return entry["func"](**args)
    except ToolError as e:
        return f"【工具错误】{e}"
    except TypeError as e:
        return f"【工具错误】参数不对：{e}"
    except Exception as e:
        return f"【工具错误】执行时出错（{type(e).__name__}）：{e}"
