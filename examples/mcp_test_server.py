"""A tiny MCP server for testing Forgeline's MCP client.

stdio:  python examples/mcp_test_server.py
HTTP:   python examples/mcp_test_server.py http 8765
"""

import sys

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

server = MCPServer("forgeline-test")
NOTES: list[str] = []


@server.tool(annotations=ToolAnnotations(read_only_hint=True))
def add(a: int, b: int) -> str:
    """Add two whole numbers."""
    return str(a + b)


@server.tool(annotations=ToolAnnotations(read_only_hint=True))
def echo(text: str) -> str:
    """Repeat the text back."""
    return text


@server.tool()
def save_note(note: str) -> str:
    """Save a note (changes the server's state)."""
    NOTES.append(note)
    return f"Saved note {len(NOTES)}: {note}"


@server.tool(annotations=ToolAnnotations(read_only_hint=True))
def always_fails() -> str:
    """A tool that always fails, for testing errors."""
    raise ValueError("this tool always fails")


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "http":
        server.run("streamable-http", port=int(sys.argv[2]))
    else:
        server.run()
