"""
mcp_servers/amber_test_server.py — a tiny local MCP server for testing the
amber3000 MCP client (Chunk D). No Node, no internet, fully deterministic.

It exposes two trivial tools so we can prove the whole pipeline end-to-end:
discover → schema-convert → register → call. Once real servers are wired
(Chunk F), this stays as a known-good smoke test.

Run standalone:  python mcp_servers/amber_test_server.py   (speaks MCP on stdio)
"""

from mcp.server.fastmcp import FastMCP

mcp = FastMCP("amber-test")


@mcp.tool()
def add(a: int, b: int) -> int:
    """把两个整数相加并返回结果。"""
    return a + b


@mcp.tool()
def reverse_text(text: str) -> str:
    """把一段文字前后颠倒过来。"""
    return text[::-1]


@mcp.tool()
def secret_word() -> str:
    """返回一个测试用的暗号，用来证明这个工具确实被真正调用了。"""
    return "琥珀三千-MCP-2026"


if __name__ == "__main__":
    mcp.run()
