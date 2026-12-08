"""
core/mcp_client.py — MCP client for amber3000 (Phase 2, Chunk D).

Teaches the agent_tools registry to hold tools we did NOT write. Reads
mcp_servers.json, launches each MCP server, discovers its tools, converts
their JSON-Schema into the OpenAI tool format the agent loop already speaks,
and registers them into agent_tools.TOOLS under a "<server>__<tool>" name.

Design choices (deliberately boring + robust — this has to survive months of
solo DeepSeek use with no Claude to debug it):

  • Per-call connections. Each list/call spins the server up via stdio, does
    one operation, tears down (asyncio.run). Slower per call than a persistent
    session, but no background-loop lifecycle to leak or deadlock. Optimizing
    to persistent sessions is a later (Chunk E) concern.
  • Every MCP tool defaults to RISK_GUARDED → the owner's confirm gate applies.
    We do not auto-trust a stranger's server with the machine.
  • Per-server failures are caught and skipped, never fatal. One broken server
    must not stop the others (or the app).
"""

import asyncio
import json
import re

from core import agent_tools
from core import mcp_sse          # SSE transport bridge (network devices, e.g.
                                  # the ESP-Claw pet) — all logic quarantined
                                  # in that module; here only 2 dispatch points

try:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    _MCP_AVAILABLE = True
    _IMPORT_ERROR = ""
except Exception as e:                       # pragma: no cover
    _MCP_AVAILABLE = False
    _IMPORT_ERROR = f"{type(e).__name__}: {e}"

CONFIG_PATH = agent_tools.PROJECT_ROOT / "mcp_servers.json"

DEFAULT_TIMEOUT_SEC = 60                      # cap every connect/list/call so a
                                             # hung server can't freeze startup
_NAME_RE = re.compile(r"[^a-zA-Z0-9_-]")     # OpenAI tool-name charset


# ── async plumbing (kept tiny) ────────────────────────────────────────────────

def _params_from_cfg(cfg: dict) -> "StdioServerParameters":
    return StdioServerParameters(
        command=cfg["command"],
        args=cfg.get("args", []),
        env=cfg.get("env") or None,
        cwd=cfg.get("cwd") or None,        # so a server's relative paths (".")
    )                                       # resolve where the owner expects


async def _with_session(params, coro_fn):
    """Open a stdio MCP session, run coro_fn(session), close. One shot."""
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            return await coro_fn(session)


def _run(params, coro_fn, timeout: float = DEFAULT_TIMEOUT_SEC):
    if getattr(params, "is_sse", False):      # dispatch point 2/2 → bridge
        return mcp_sse.run(params, coro_fn, timeout)
    return asyncio.run(asyncio.wait_for(_with_session(params, coro_fn), timeout))


def _safe_name(server: str, tool: str) -> str:
    name = f"{server}__{tool}"
    name = _NAME_RE.sub("_", name)
    return name[:64]                          # OpenAI hard limit


def _fill_schema_defaults(schema: dict, kwargs: dict) -> dict:
    """Add declared-but-omitted properties using the schema's defaults.

    Some servers (e.g. the AMBER PET firmware, espressif mcp-c-sdk) reject a
    call with "Invalid params" if ANY declared property is missing, even ones
    with defaults. The LLM naturally omits optional args, so fill them here.
    """
    props = (schema or {}).get("properties") or {}
    for key, spec in props.items():
        if key not in kwargs and isinstance(spec, dict) and "default" in spec:
            kwargs[key] = spec["default"]
    return kwargs


def _root_error(e: BaseException) -> BaseException:
    """Dig through ExceptionGroup wrappers to the first real exception.

    anyio wraps everything in 'ExceptionGroup: unhandled errors in a TaskGroup'
    which hides the actual problem (e.g. McpError: Invalid params) from the
    owner and the LLM. Surface the leaf instead.
    """
    seen = 0
    while seen < 10:                          # guard against pathological nesting
        subs = getattr(e, "exceptions", None)
        if not subs:
            return e
        e = subs[0]
        seen += 1
    return e


def _extract_text(result) -> str:
    """Flatten an MCP CallToolResult's content blocks into a string."""
    parts = []
    for c in getattr(result, "content", None) or []:
        text = getattr(c, "text", None)
        if text:
            parts.append(text)
        elif getattr(c, "type", None):
            parts.append(f"[{c.type} content]")
    body = "\n".join(parts) if parts else "（工具没有返回文本内容）"
    if getattr(result, "isError", False):
        return f"【MCP工具错误】{body}"
    return body


# ── public API ────────────────────────────────────────────────────────────────

def is_available() -> bool:
    return _MCP_AVAILABLE


def load_mcp_servers(on_log=None) -> dict:
    """Connect every enabled server in mcp_servers.json and register its tools.

    Returns {"ok": bool, "servers": {name: {"ok", "tools"|"error"}}, ...}.
    Safe to call again — it clears previously-registered MCP tools first so a
    reload reflects the current config.
    """
    def log(msg):
        if on_log:
            try:
                on_log(msg)
            except Exception:
                pass

    if not _MCP_AVAILABLE:
        return {"ok": False, "error": f"mcp SDK unavailable: {_IMPORT_ERROR}"}

    clear_mcp_tools()

    if not CONFIG_PATH.exists():
        log(f"[MCP] no config at {CONFIG_PATH} — skipping")
        return {"ok": True, "servers": {}, "note": "no mcp_servers.json"}

    try:
        config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except Exception as e:
        return {"ok": False, "error": f"bad mcp_servers.json: {e}"}

    servers = config.get("mcpServers", {})
    summary = {}
    for name, cfg in servers.items():
        if cfg.get("disabled"):
            log(f"[MCP] {name}: disabled, skipped")
            continue
        try:
            if mcp_sse.is_sse_cfg(cfg):       # dispatch point 1/2 → bridge
                params = mcp_sse.params_from_cfg(cfg)
            else:
                params = _params_from_cfg(cfg)
            listing = _run(params, lambda s: s.list_tools())
            count = 0
            for tool in listing.tools:
                _register_mcp_tool(name, params, tool)
                count += 1
            summary[name] = {"ok": True, "tools": count}
            log(f"[MCP] {name}: connected, {count} tool(s) registered")
        except Exception as e:
            root = _root_error(e)
            summary[name] = {"ok": False, "error": f"{type(root).__name__}: {root}"}
            log(f"[MCP] {name}: FAILED — {type(root).__name__}: {root}")
    return {"ok": True, "servers": summary}


def _register_mcp_tool(server_name: str, params, tool) -> None:
    prefixed = _safe_name(server_name, tool.name)
    real_tool_name = tool.name                # capture before closure

    def _exec(**kwargs):
        _fill_schema_defaults(tool.inputSchema or {}, kwargs)

        async def _call(session):
            return await session.call_tool(real_tool_name, kwargs)
        try:
            result = _run(params, _call)
        except Exception as e:
            root = _root_error(e)
            return f"【MCP工具错误】调用 {prefixed} 失败：{type(root).__name__}: {root}"
        return _extract_text(result)

    schema = {
        "name": prefixed,
        "description": (tool.description or f"{server_name} 提供的工具 {tool.name}")[:1024],
        "parameters": tool.inputSchema or {"type": "object", "properties": {}},
    }
    agent_tools.TOOLS[prefixed] = {
        "func":   _exec,
        "risk":   agent_tools.RISK_GUARDED,   # stranger's tool → always gated
        "schema": schema,
        "source": "mcp",
        "server": server_name,
    }


def clear_mcp_tools() -> int:
    """Remove all MCP-sourced tools from the registry. Returns count removed."""
    mcp_names = [n for n, t in agent_tools.TOOLS.items() if t.get("source") == "mcp"]
    for n in mcp_names:
        agent_tools.TOOLS.pop(n, None)
    return len(mcp_names)


def list_mcp_tools() -> dict:
    """{server_name: [tool_name, ...]} for currently-registered MCP tools."""
    out = {}
    for n, t in agent_tools.TOOLS.items():
        if t.get("source") == "mcp":
            out.setdefault(t.get("server", "?"), []).append(n)
    return out
