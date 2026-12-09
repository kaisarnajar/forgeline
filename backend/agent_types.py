"""Custom sub agent and teammate types: agents/<name>.md with a prompt, a tool list and a model."""

from pathlib import Path

from backend.skills import parse_front_matter
from backend.workspace import WORKSPACE, safe_path

BUILT_IN = {"explore": "read-only tools, for looking into code", "general": "all tools, for changing files"}
BUNDLED_AGENTS = Path(__file__).parent.parent / "agents"  # ship with Forgeline; the workspace's win by name
AGENTS_FOLDER = "agents"  # relative to the workspace


def find() -> dict[str, dict]:
    """Every custom type by name, read on each call so edits apply at once."""
    types: dict[str, dict] = {}
    for file in sorted(BUNDLED_AGENTS.glob("*.md")):
        add(types, file)
    try:
        folder = safe_path(AGENTS_FOLDER)
    except ValueError:
        return types  # agents/ is a symlink pointing outside the workspace
    for file in sorted(folder.glob("*.md")):
        try:
            add(types, safe_path(str(file.relative_to(WORKSPACE))))  # a file could be a symlink pointing outside
        except ValueError:
            continue
    return types


def add(types: dict[str, dict], file: Path) -> None:
    try:
        fields, instructions = parse_front_matter(file.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        return
    name = fields.get("name") or file.stem
    if name in BUILT_IN:
        return
    tools = fields.get("tools", "")
    types[name] = {
        "description": fields.get("description", ""),
        "tools": [t.strip() for t in tools.split(",") if t.strip()] or None,  # None: every tool
        "model": fields.get("model", ""),  # "": the main model
        "budget": parse_budget(fields.get("budget", "")),  # e.g. "web_search=5, fetch_url=7"; {}: no limits
        "instructions": instructions,
    }


def parse_budget(text: str) -> dict[str, int]:
    budget = {}
    for part in text.split(","):
        tool, _, limit = part.partition("=")
        if tool.strip() and limit.strip().isdigit():
            budget[tool.strip()] = int(limit)
    return budget


def budget_for(agent_type: str, card: dict[str, int] | None = None) -> dict[str, int]:
    """Tool-call limits: the type's budget, which a card's own budget can lower but never raise."""
    budget = dict(find().get(agent_type, {}).get("budget", {}))
    for tool, limit in (card or {}).items():
        budget[tool] = min(limit, budget.get(tool, limit))
    return budget


def names() -> list[str]:
    return [*BUILT_IN, *find()]


def unknown(agent_type: str) -> str:
    """An error for the model if there's no such type, else ""."""
    if agent_type in names():
        return ""
    return f"Error: there is no agent type called {agent_type}. Use one of: {', '.join(names())}."


def prompt_section() -> str:
    custom = find()
    if not custom:
        return ""
    descriptions = {**BUILT_IN, **{name: t["description"] for name, t in custom.items()}}
    lines = "\n".join(f"- {name}: {text}" for name, text in descriptions.items())
    return f"Agent types (for run_subagents' agent_type and team hire):\n{lines}"
