"""
core/mcp_sse.py — network transport bridge for NETWORK MCP servers.

Why this file exists (2026-07): the ESP-Claw pet device (AMBER PET Phase 2
body) exposes its hardware — display/emote, audio, camera, sensors, GPIO — as
MCP tools over HTTP on the LAN. core/mcp_client.py only spoke stdio (local
subprocess servers). This module adds the network leg.

TWO network dialects exist in the MCP spec, and this bridge speaks both:
  • "sse"  — legacy HTTP+SSE (2024-11-05 spec): GET an /sse endpoint, server
    replies with a per-session POST url. Used by our mock server.
  • "http" — Streamable HTTP (2025-03-26 spec): single endpoint, POST with a
    session-id header. This is what the real pet firmware (espressif
    mcp-c-sdk v2) speaks at http://<device-ip>:18791/mcp.

QUARANTINE RULE (owner's request): ALL network-transport logic lives HERE.
core/mcp_client.py holds only a 2-point dispatch (params_from_cfg + _run).
To remove the bridge entirely: delete this file, revert the two dispatch
lines in mcp_client.py, drop the "transport" entries from mcp_servers.json.
Nothing else in amber3000 knows this file exists.

Config shape (mcp_servers.json entry):

    "amber_pet": {
      "transport": "http",                             ← or "sse" for legacy
      "url":       "http://192.168.43.58:18791/mcp",
      "headers":   {"Authorization": "Bearer ..."}     ← optional
    }

Design mirrors mcp_client.py on purpose (boring + robust):
  • Per-call connections — connect, do one operation, tear down. No
    persistent session to leak when the pendant walks out of Wi-Fi range.
  • The SSEParams object carries an `is_sse` marker; mcp_client._run
    duck-types on it, so stdio servers never touch this code path.
  • Tools registered through this transport get the SAME RISK_GUARDED
    default as every MCP tool — the owner's confirm gate stays closed.
"""

import asyncio
from dataclasses import dataclass
from typing import Optional

try:
    from mcp import ClientSession
    from mcp.client.sse import sse_client
    from mcp.client.streamable_http import streamablehttp_client
    _SSE_AVAILABLE = True
    _IMPORT_ERROR = ""
except Exception as e:                        # pragma: no cover
    _SSE_AVAILABLE = False
    _IMPORT_ERROR = f"{type(e).__name__}: {e}"

#: transport strings (mcp_servers.json) handled by this bridge
_NETWORK_TRANSPORTS = {"sse", "http", "streamable-http", "streamable_http"}


@dataclass(frozen=True)
class SSEParams:
    """Connection parameters for one network MCP server.

    `is_sse` is the duck-type marker mcp_client._run dispatches on —
    keep it True and keep the attribute name stable.
    `streamable` picks the dialect: True → Streamable HTTP, False → legacy SSE.
    """
    url: str
    headers: Optional[dict] = None
    streamable: bool = True
    is_sse: bool = True


def is_available() -> bool:
    return _SSE_AVAILABLE


def is_sse_cfg(cfg: dict) -> bool:
    """True when an mcp_servers.json entry asks for a network transport."""
    return (cfg.get("transport") or "stdio").strip().lower() in _NETWORK_TRANSPORTS


def params_from_cfg(cfg: dict) -> SSEParams:
    url = (cfg.get("url") or "").strip()
    if not url:
        raise ValueError('network transport requires a "url" (e.g. "http://192.168.43.58:18791/mcp")')
    transport = (cfg.get("transport") or "").strip().lower()
    return SSEParams(url=url,
                     headers=cfg.get("headers") or None,
                     streamable=(transport != "sse"))


async def _with_session(params: SSEParams, coro_fn):
    """Open a network MCP session, run coro_fn(session), close. One shot."""
    kwargs = {"headers": params.headers} if params.headers else {}
    if params.streamable:
        async with streamablehttp_client(params.url, **kwargs) as (read, write, _get_sid):
            async with ClientSession(read, write) as session:
                await session.initialize()
                return await coro_fn(session)
    else:
        async with sse_client(params.url, **kwargs) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                return await coro_fn(session)


def run(params: SSEParams, coro_fn, timeout: float):
    """Synchronous one-shot against a network server (mirror of mcp_client._run)."""
    if not _SSE_AVAILABLE:
        raise RuntimeError(f"mcp SDK network transport unavailable: {_IMPORT_ERROR}")
    return asyncio.run(asyncio.wait_for(_with_session(params, coro_fn), timeout))
