"""Builds the system prompt: the base prompt, the environment, skills and the user's agent.md files."""

import platform
from pathlib import Path

from backend import agent_types, tool_search
from backend.skills import skills_prompt
from backend.workspace import WORKSPACE, cut_off, safe_path, walk_files
from backend.worktrees import WORKTREES_FOLDER

# Read on every request, so edits apply to the next message without a restart.
SYSTEM_PROMPT_FILE = Path(__file__).parent / "system_prompt.md"
AGENT_FILE = "agent.md"  # the user's instructions: in the workspace, or in one of its folders
USER_AGENT_FILE = Path.home() / ".forgeline" / AGENT_FILE  # the user's, for every workspace
LEARNED_HEADING = "## Learned from chats"


def build_system_prompt() -> str:
    prompt = f"{SYSTEM_PROMPT_FILE.read_text().strip()}\n\n{environment()}"
    for section in (skills_prompt(), agent_types.prompt_section(), tool_search.prompt_section()):
        if section:
            prompt = f"{prompt}\n\n{section}"
    found = instruction_files()
    if not found:
        return prompt
    sections = "\n\n".join(f"From {where}:\n{text}" for where, text in found)
    return (
        f"{prompt}\n\n"
        "Project instructions:\n"
        "The user wrote these in agent.md files. Follow them; they take priority over the "
        "general guidance above. A folder's agent.md is for work in that folder. Where they "
        "disagree, the more specific one wins: a folder's, then the workspace's, then the "
        "user-wide one.\n\n"
        f"{cut_off(sections)}"
    )


def environment() -> str:
    """The OS, so the model picks the right commands (a model once tried apt-get on a Mac)."""
    if platform.system() == "Darwin":
        os_name = f"macOS {platform.mac_ver()[0]}"
    else:
        os_name = f"{platform.system()} {platform.release()}"
    return f"Environment:\n- Operating system: {os_name} ({platform.machine()})"


def instruction_files() -> list[tuple[str, str]]:
    """(where, text) of each agent.md, most specific first; skips worktrees, which copy them."""
    paths = [
        file.relative_to(WORKSPACE).as_posix()
        for file in walk_files(WORKSPACE)
        if file.name == AGENT_FILE and file.parent != WORKSPACE
        and WORKTREES_FOLDER not in file.relative_to(WORKSPACE).parts
    ]
    found = []
    for path in paths + [AGENT_FILE]:
        try:
            # safe_path refuses a symlink pointing outside the workspace, like in the tools.
            text = safe_path(path).read_text(encoding="utf-8").strip()
        except (ValueError, OSError, UnicodeDecodeError):
            continue
        where = f"{path} (the workspace's)" if path == AGENT_FILE else path
        found.append((where, text))
    try:
        found.append((f"~/.forgeline/{AGENT_FILE} (user-wide)", USER_AGENT_FILE.read_text(encoding="utf-8").strip()))
    except (OSError, UnicodeDecodeError):
        pass
    return [(where, text) for where, text in found if text]


def add_to_agent_file(file: Path, line: str) -> bool:
    """Add "- line" under the learned heading at the end of an agent.md; False if it was already there."""
    entry = f"- {line}"
    text = file.read_text(encoding="utf-8") if file.exists() else ""
    if entry in text.splitlines():
        return False
    if LEARNED_HEADING not in text.splitlines():
        text = text.rstrip("\n") + ("\n\n" if text.strip() else "") + LEARNED_HEADING + "\n"
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(text.rstrip("\n") + "\n" + entry + "\n", encoding="utf-8")
    return True
