"""Tool search: deferred tools are listed by name only, and loaded when the model searches for them.

Every tool definition is sent with every request, and MCP servers can bring dozens. Deferring
them keeps the context small: the system prompt lists their names, and tool_search loads the
ones the model needs for the rest of the reply.
"""

import re

from backend.tools import schema

MAX_RESULTS = 5
MAX_DESCRIPTION = 200  # characters of each found tool's description in the search result

# Every deferred tool by name: its full schema, sent only once it's loaded.
deferred: dict[str, dict] = {}

TOOL_SEARCH_SCHEMA = schema(
    "tool_search",
    "Find and load deferred tools (listed by name in the system prompt) so you can call them. "
    "Give words for what you need, like \"directory tree\", or \"select:name1,name2\" for exact names. "
    "Matching tools are loaded for the rest of this reply.",
    {"query": {"type": "string", "description": 'What the tool should do, or "select:" and exact names'}},
    ["query"],
)


def search(query: str, available: dict[str, dict]) -> list[str]:
    """Names of the available deferred tools that match, best first."""
    query = query.strip()
    if query.lower().startswith("select:"):
        wanted = [name.strip() for name in query[len("select:"):].split(",") if name.strip()]
        # A full name, or the tool's own name without mcp__<server>__ (models often use that).
        return [
            name for want in wanted for name in available if name == want or name.endswith(f"__{want}")
        ][:MAX_RESULTS]
    words = [w for w in re.findall(r"[a-z0-9]+", query.lower()) if len(w) > 1]
    scored = []
    for name, tool in available.items():
        text = f"{name} {tool['function']['description']}".lower().replace("_", " ")
        score = sum(text.count(word) + 2 * (word in name.lower()) for word in words)
        if score:
            scored.append((-score, name))
    return [name for _, name in sorted(scored)][:MAX_RESULTS]


def result_text(query: str, found: list[str], available: dict[str, dict]) -> str:
    """What tool_search returns to the model: the tools it can now call, or what to try instead."""
    if not found:
        return (
            f'No deferred tool matches "{query}". Try other words, or "select:" with a name '
            "from the deferred tools list."
        )
    lines = [f"Loaded {len(found)} tools; you can call them now:"]
    for name in found:
        description = available[name]["function"]["description"]
        lines.append(f"- {name}: {description[:MAX_DESCRIPTION]}")
    return "\n".join(lines)


def prompt_section() -> str:
    """The system prompt's list of deferred tools (names only), or "" if there are none."""
    if not deferred:
        return ""
    names = "\n".join(f"- {name}" for name in deferred)
    return (
        "Deferred tools:\n"
        "These tools exist but aren't loaded, to save space; only their names are listed. To use "
        "one, first call tool_search with what you need (or \"select:\" and its name). That loads "
        "it, and then you can call it.\n"
        f"{names}"
    )
