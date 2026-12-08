"""Mock of the ESP-Claw pet device: a real MCP server over SSE on
127.0.0.1:8901, with pet-flavored fake tools. The SSE sibling of
amber_test_server.py — run it manually, then point an mcp_servers.json
entry {"transport":"sse","url":"http://127.0.0.1:8901/sse"} at it to
verify the core/mcp_sse.py bridge without the physical device."""

from mcp.server.fastmcp import FastMCP

mcp = FastMCP("AmberPetMock", host="127.0.0.1", port=8901)


@mcp.tool()
def pet_emote(emotion: str) -> str:
    """在吊坠屏幕上显示一个表情（mock）"""
    return f"pet face -> {emotion}"


@mcp.tool()
def read_light_sensor() -> str:
    """读取环境光传感器（mock）"""
    return "light: 412 lux"


if __name__ == "__main__":
    mcp.run(transport="sse")
