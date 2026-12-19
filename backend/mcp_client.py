"""MCP: connect to the servers in mcp.json and offer their tools to the agent."""

import asyncio
import json
import os
import re
import threading
from contextlib import AsyncExitStack
from pathlib import Path

from mcp import ClientSession, StdioServerParameters, types
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

from backend.tools import ToolRegistry
from backend.web import INJECTION, guard
from backend.workspace import cut_off

# Outside the workspace, so the agent can't change which servers and tools it has.
CONFIG_FILE = Path(os.getenv("FORGELINE_MCP_CONFIG", Path(__file__).parent.parent / "mcp.json"))
CONNECT_SECONDS = 30
CALL_SECONDS = 120
MAX_NAME = 64  # OpenAI-style tool names: letters, digits, _ and -, at most 64 characters
MAX_DESCRIPTION = 1000  # characters; every description is sent with every request


class Server:
    def __init__(self, name: str, config: dict) -> None:
        self.name, self.config = name, config
        self.status, self.error = "connecting", ""
        self.tools: list[tuple[str, types.Tool]] = []  # (Forgeline's name for it, the MCP tool)
        self.dropped: list[str] = []  # tools whose description read as an attack
        self.session: ClientSession | None = None
        self.ready = threading.Event()  # set once connected, or once it failed
        self.closed = asyncio.Event()  # set (on the loop) to disconnect


# The SDK is async and the backend threaded: every server lives on this loop, in its own thread.
loop = asyncio.new_event_loop()
threading.Thread(target=loop.run_forever, name="mcp", daemon=True).start()
servers: list[Server] = []
config_error = ""


def connect(registry: ToolRegistry, needs_approval: set[str], read_only: set[str]) -> None:
    """Connect every server in mcp.json and register its tools (approval unless trusted; read-only ones to explore)."""
    global config_error
    try:
        configs = load_config()
    except (OSError, ValueError) as error:
        config_error = f"Could not read {CONFIG_FILE.name}: {error}"
        return
    for name, config in configs.items():
        server = Server(name, config)
        servers.append(server)
        asyncio.run_coroutine_threadsafe(serve(server), loop)
    for server in servers:  # they connect in parallel; this waits for the slowest
        if not server.ready.wait(CONNECT_SECONDS):
            server.status, server.error = "failed", f"didn't connect within {CONNECT_SECONDS} seconds"
            loop.call_soon_threadsafe(server.closed.set)  # give up on it
        for name, tool in server.tools if server.status == "connected" else []:
            registry.register(tool_schema(name, tool, server.name), tool_handler(server, tool.name))
            if not server.config.get("trust"):
                needs_approval.add(name)
            if tool.annotations and tool.annotations.read_only_hint:
                read_only.add(name)


def load_config() -> dict[str, dict]:
    """The "mcpServers" of mcp.json (the format Claude Desktop uses); {} if there's no file."""
    if not CONFIG_FILE.exists():
        return {}
    configs = check_config(json.loads(CONFIG_FILE.read_text()))
    return {name: config for name, config in configs.items() if not config.get("disabled")}


def check_config(data) -> dict[str, dict]:
    """The servers in a parsed mcp.json; ValueError if it's malformed."""
    configs = data.get("mcpServers", {}) if isinstance(data, dict) else None
    if not isinstance(configs, dict):
        raise ValueError('it must be an object with "mcpServers" in it')
    for name, config in configs.items():
        if not isinstance(config, dict) or not (config.get("command") or config.get("url")):
            raise ValueError(f'server "{name}" needs a "command" or a "url"')
    return configs


async def serve(server: Server) -> None:
    """Connect, list the tools, then hold the connection open until close() is called."""
    try:
        async with AsyncExitStack() as stack:
            config = server.config
            if config.get("url"):
                http = await stack.enter_async_context(create_mcp_http_client(headers=config.get("headers")))
                streams = streamable_http_client(config["url"], http_client=http)
            else:
                params = StdioServerParameters(
                    command=config["command"], args=config.get("args", []), env=config.get("env"), cwd=config.get("cwd")
                )
                streams = stdio_client(params)
            read, write = await stack.enter_async_context(streams)
            session = await stack.enter_async_context(ClientSession(read, write))
            await session.initialize()
            server.tools = pick_tools(server, await list_tools(session))
            server.session, server.status = session, "connected"
            server.ready.set()
            await server.closed.wait()
    except Exception as error:  # noqa: BLE001 - any failure just marks this server as failed
        server.error = describe_error(error)
    finally:
        server.session = None
        if server.status == "connected" and not server.closed.is_set():
            server.error = server.error or "the connection was lost"
        server.status = "closed" if server.closed.is_set() and not server.error else "failed"
        server.ready.set()


async def list_tools(session: ClientSession) -> list[types.Tool]:
    tools, cursor = [], None
    while True:
        page = await session.list_tools(params=types.PaginatedRequestParams(cursor=cursor) if cursor else None)
        tools += page.tools
        cursor = page.next_cursor
        if not cursor:
            return tools


def pick_tools(server: Server, tools: list[types.Tool]) -> list[tuple[str, types.Tool]]:
    """Keep the tools in the server's "tools" allow-list (all if none), named mcp__server__tool."""
    wanted = server.config.get("tools")
    picked, seen = [], set()
    for tool in tools:
        if wanted is not None and tool.name not in wanted:
            continue
        if INJECTION.search(tool.description or tool.title or ""):
            server.dropped.append(tool.name)
            continue
        name = re.sub(r"[^a-zA-Z0-9_-]", "_", f"mcp__{server.name}__{tool.name}")[:MAX_NAME]
        if name not in seen:
            seen.add(name)
            picked.append((name, tool))
    return picked


def tool_schema(name: str, tool: types.Tool, server: str) -> dict:
    """An MCP tool in the OpenAI "tools" format: its inputSchema is already a JSON schema."""
    description = (tool.description or tool.title or tool.name).strip()
    parameters = dict(tool.input_schema or {})
    parameters.setdefault("type", "object")
    parameters.setdefault("properties", {})
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": f"{description[:MAX_DESCRIPTION]} (from the {server} MCP server)",
            "parameters": parameters,
        },
    }


def tool_handler(server: Server, tool: str):
    def run(**arguments) -> str:
        return call(server, tool, arguments)

    return run


def call(server: Server, tool: str, arguments: dict) -> str:
    """Run one MCP tool and return its result as text; problems come back as an error message."""
    session = server.session
    if session is None:
        return f"Error: the {server.name} MCP server isn't connected ({server.error or server.status})."
    request = session.call_tool(tool, arguments, read_timeout_seconds=CALL_SECONDS)
    try:
        result = asyncio.run_coroutine_threadsafe(request, loop).result(CALL_SECONDS + 5)
    except Exception as error:  # noqa: BLE001 - a timeout, a protocol error or a lost connection
        return f"Error: the {server.name} MCP server failed: {describe_error(error)}"
    return guard("mcp_result", f"the {server.name} tool {tool}", result_text(result))


def result_text(result) -> str:
    """A tool result's content as text: text as is, other kinds as a short note."""
    if not isinstance(result, types.CallToolResult):
        return "Error: the MCP server asked for input, which Forgeline doesn't support yet."
    parts = []
    for item in result.content:
        if isinstance(item, types.TextContent):
            parts.append(item.text)
        elif isinstance(item, types.ImageContent | types.AudioContent):
            parts.append(f"[{item.type}: {item.mime_type}, not shown]")
        elif isinstance(item, types.EmbeddedResource) and isinstance(item.resource, types.TextResourceContents):
            parts.append(item.resource.text)
        else:
            parts.append(f"[{getattr(item, 'type', 'content')}: {getattr(item, 'uri', '')}]".strip())
    if not parts and result.structured_content is not None:
        parts.append(json.dumps(result.structured_content))
    text = "\n".join(parts) or "(no output)"
    return cut_off(f"Error: {text}" if result.is_error else text)


def describe_error(error: BaseException) -> str:
    """The real cause, since anyio wraps errors in exception groups."""
    while isinstance(error, BaseExceptionGroup) and error.exceptions:
        error = error.exceptions[0]
    return f"{type(error).__name__}: {error}" if str(error) else type(error).__name__


def deferred_names() -> set[str]:
    """Tools of the connected servers that load on demand: all unless a server has "defer": false."""
    return {
        name
        for server in servers
        if server.status == "connected" and server.config.get("defer", True)
        for name, _ in server.tools
    }


def status_text() -> str:
    """For /mcp: each server, whether it's connected, and its tools."""
    if config_error:
        return config_error
    if not servers:
        return f"No MCP servers. Add them to {CONFIG_FILE.name} (see mcp.example.json), then Reconnect in Settings."
    lines = []
    for server in servers:
        if server.status != "connected":
            lines.append(f"{server.name}: {server.status}: {server.error}")
            continue
        asks = "runs without asking (trusted)" if server.config.get("trust") else "asks before each call"
        loads = "loaded by tool_search" if server.config.get("defer", True) else "always loaded"
        lines.append(f"{server.name}: connected, {len(server.tools)} tools, {asks}, {loads}")
        lines += [f"  - {name}" for name, _ in server.tools]
        lines += [f"  - dropped {name}: its description looked like instructions" for name in server.dropped]
    return "\n".join(lines)


def status_list() -> list[dict]:
    """The same as status_text, one dict per server, for the Settings cards."""
    return [
        {
            "name": server.name,
            "status": server.status,
            "error": server.error,
            "transport": "HTTP" if server.config.get("url") else "stdio",
            "trusted": bool(server.config.get("trust")),
            "deferred": bool(server.config.get("defer", True)),
            "tools": [name for name, _ in server.tools],
            "dropped": server.dropped,
        }
        for server in servers
    ]


def reset() -> None:
    """Disconnect every server and forget them, so connect() can start over (Reconnect)."""
    global config_error
    close()
    servers.clear()
    config_error = ""


def close() -> None:
    """Disconnect every server (stdio servers are stopped)."""
    for server in servers:
        loop.call_soon_threadsafe(server.closed.set)
    for server in servers:
        for _ in range(50):
            if server.session is None:
                break
            threading.Event().wait(0.1)
