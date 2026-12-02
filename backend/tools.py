"""Tools the model can call during the agent loop.

To add a tool: write its function, write its schema (how it's described to
the model), and register both in setup_tools() at the bottom.
"""

import json
import os
import re
import shlex
import subprocess
from collections.abc import Callable, Iterator
from fnmatch import fnmatch
from pathlib import Path

# The sandbox: the only folder the agent's tools can reach. Defaults to the
# workspace/ folder in this project, so the agent can't change Forgeline itself.
WORKSPACE = Path(
    os.getenv("FORGELINE_WORKSPACE", Path(__file__).parent.parent / "workspace")
).resolve()
WORKSPACE.mkdir(parents=True, exist_ok=True)

# Longest file content or command output sent back to the model, so one
# result can't fill the context.
MAX_FILE_CHARS = 6000
# Most file names (list_files) or matching lines (search_files) returned at once.
MAX_RESULTS = 200
# Folders that list_files and search_files skip: version control, installed
# packages and build output, which are huge and rarely what the user means.
SKIPPED_FOLDERS = {".git", "node_modules", ".venv", "__pycache__", ".next"}
# search_files skips files bigger than this (in bytes), like logs or data dumps.
MAX_SEARCH_FILE_SIZE = 1_000_000

# run_command safety rules. Only these programs can run. For each one, the
# set lists the only allowed first arguments (None = any arguments).
ALLOWED_COMMANDS = {
    "ls": None,
    "pwd": None,
    "cat": None,
    "head": None,
    "tail": None,
    "wc": None,
    "grep": None,
    "find": None,
    "echo": None,
    "date": None,
    "git": {"status", "log", "diff", "show"},  # read-only git commands
    "python3": {"--version"},  # not "python3 script.py": that could do anything
    "node": {"--version"},
    "npm": {"--version", "list", "ls"},
}
# Arguments that would let an allowed program change files or run other programs.
BLOCKED_ARGUMENTS = {"-delete", "-exec", "-execdir", "-ok", "-okdir", "-fprint", "-fprintf", "-fls"}
# Shell features for chaining commands, redirecting output or running sub-commands.
SHELL_CHARACTERS = set(";&|<>`$\n")
COMMAND_TIMEOUT = 15  # seconds


# ---- Helpers ----


def cut_off(text: str) -> str:
    """Shorten text to MAX_FILE_CHARS, saying so if it was cut."""
    if len(text) <= MAX_FILE_CHARS:
        return text
    return text[:MAX_FILE_CHARS] + f"\n... (cut off: {len(text)} characters in total)"


def safe_path(path: str) -> Path:
    """The full path for a path relative to the workspace.

    This is the sandbox check: every file tool goes through it. resolve()
    follows "..", absolute paths and symlinks, so ../../etc/passwd, /etc or a
    link pointing outside all end up outside WORKSPACE and are refused.

    Raises ValueError if the path leaves the workspace.
    """
    target = (WORKSPACE / path).resolve()
    if not target.is_relative_to(WORKSPACE):
        raise ValueError(
            f"{path} is outside the workspace. All file operations must stay inside the workspace folder."
        )
    return target


def writable_path(path: str) -> Path:
    """Like safe_path, but also refuses the .git folder, where a changed file
    could break the repository or run code (git hooks)."""
    target = safe_path(path)
    if ".git" in target.relative_to(WORKSPACE).parts:
        raise ValueError(f"{path} is inside .git, which cannot be changed.")
    return target


def walk_files(folder: Path) -> Iterator[Path]:
    """Every file under folder, in a stable order, skipping SKIPPED_FOLDERS."""
    for root, folders, files in os.walk(folder):
        folders[:] = sorted(f for f in folders if f not in SKIPPED_FOLDERS)
        for name in sorted(files):
            yield Path(root) / name


def matches_glob(relative_path: str, pattern: str) -> bool:
    """Whether a path matches a glob pattern. "*" also matches across folders,
    so "*.py" finds Python files anywhere; "**/" at the start is optional."""
    return fnmatch(relative_path, pattern) or (
        pattern.startswith("**/") and fnmatch(relative_path, pattern[3:])
    )


# ---- Tools ----


def read_file(path: str, offset: int = 1, limit: int = 2000) -> str:
    """Return lines of a file, each with its line number, or an error message."""
    try:
        target = safe_path(path)
    except ValueError as error:
        return f"Error: {error}"
    if not target.is_file():
        return f"Error: {path} is not a file."
    try:
        lines = target.read_text(encoding="utf-8").splitlines()
    except UnicodeDecodeError:
        return f"Error: {path} is not a text file."

    start = max(0, offset - 1)
    selected = lines[start : start + limit]
    if not selected:
        return "(empty file)" if not lines else f"Error: {path} has only {len(lines)} lines."
    numbered = "\n".join(f"{n:>6}\t{line}" for n, line in enumerate(selected, start=start + 1))
    return cut_off(numbered)


def write_file(path: str, content: str) -> str:
    """Create or replace a file with the given content."""
    try:
        target = writable_path(path)
    except ValueError as error:
        return f"Error: {error}"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return f"Wrote {len(content)} characters to {path}."


def edit_file(path: str, old_string: str, new_string: str) -> str:
    """Replace one exact piece of text in a file."""
    try:
        target = writable_path(path)
    except ValueError as error:
        return f"Error: {error}"
    if not target.is_file():
        return f"Error: {path} is not a file."
    if not old_string:
        return "Error: old_string is empty. Give the exact text to replace."

    content = target.read_text(encoding="utf-8")
    count = content.count(old_string)
    if count == 0:
        return f"Error: old_string was not found in {path}. Use read_file to check the current text."
    if count > 1:
        return (
            f"Error: old_string appears {count} times in {path}. "
            "Include more surrounding lines so it matches only once."
        )
    target.write_text(content.replace(old_string, new_string, 1), encoding="utf-8")
    return f"Edited {path}: replaced 1 occurrence."


def list_files(pattern: str, path: str = "") -> str:
    """List files whose path matches a glob pattern, like **/*.py."""
    try:
        folder = safe_path(path)
    except ValueError as error:
        return f"Error: {error}"
    if not folder.is_dir():
        return f"Error: {path} is not a folder."

    files = [
        str(file.relative_to(WORKSPACE))
        for file in walk_files(folder)
        if matches_glob(str(file.relative_to(folder)), pattern)
    ]
    if not files:
        return f"No files matching {pattern} in {path or '.'}"
    result = "\n".join(files[:MAX_RESULTS])
    if len(files) > MAX_RESULTS:
        result += f"\n... and {len(files) - MAX_RESULTS} more files"
    return result


def search_files(pattern: str, path: str = "", file_pattern: str = "") -> str:
    """Find lines matching a regular expression, as path:line: text."""
    try:
        folder = safe_path(path)
    except ValueError as error:
        return f"Error: {error}"
    if not folder.is_dir():
        return f"Error: {path} is not a folder."
    try:
        regex = re.compile(pattern)
    except re.error as error:
        return f"Error: invalid regular expression: {error}"

    matches = []
    for file in walk_files(folder):
        if file_pattern and not matches_glob(str(file.relative_to(folder)), file_pattern):
            continue
        if file.stat().st_size > MAX_SEARCH_FILE_SIZE:
            continue
        try:
            lines = file.read_text(encoding="utf-8").splitlines()
        except (UnicodeDecodeError, OSError):
            continue  # binary or unreadable file
        for number, line in enumerate(lines, start=1):
            if regex.search(line):
                matches.append(f"{file.relative_to(WORKSPACE)}:{number}: {line.strip()[:200]}")
                if len(matches) >= MAX_RESULTS:
                    return "\n".join(matches) + f"\n... (stopped at {MAX_RESULTS} matches)"
    return "\n".join(matches) or f"No matches for {pattern}"


def run_command(command: str) -> str:
    """Run one simple, allowed command in the workspace and return its output,
    or an error message explaining why it was refused."""
    if any(character in command for character in SHELL_CHARACTERS):
        return "Error: ; & | < > ` $ are not allowed. Run one simple command at a time."
    try:
        args = shlex.split(command)
    except ValueError as error:
        return f"Error: could not read the command: {error}"
    if not args:
        return "Error: the command is empty."

    program, rest = args[0], args[1:]
    if program not in ALLOWED_COMMANDS:
        return f"Error: {program} is not allowed. Allowed: {', '.join(sorted(ALLOWED_COMMANDS))}."
    allowed_first = ALLOWED_COMMANDS[program]
    if allowed_first is not None and (not rest or rest[0] not in allowed_first):
        options = ", ".join(f"{program} {first}" for first in sorted(allowed_first))
        return f"Error: {program} is only allowed as: {options}."
    for arg in rest:
        if arg in BLOCKED_ARGUMENTS or arg.startswith("--output"):
            return f"Error: {arg} is not allowed."
        if arg.startswith(("/", "~")) or ".." in arg:
            return f"Error: {arg} points outside the workspace."

    # Stop git from looking above the workspace for a repository. Otherwise git
    # commands run in workspace/ would see Forgeline's own repository.
    env = {**os.environ, "GIT_CEILING_DIRECTORIES": str(WORKSPACE.parent)}
    try:
        # No shell: the command runs exactly as split above, nothing else.
        result = subprocess.run(
            args, cwd=WORKSPACE, env=env, capture_output=True, text=True, timeout=COMMAND_TIMEOUT
        )
    except FileNotFoundError:
        return f"Error: {program} is not installed."
    except subprocess.TimeoutExpired:
        return f"Error: the command took longer than {COMMAND_TIMEOUT} seconds and was stopped."
    output = (result.stdout + result.stderr) or "(no output)"
    return f"Exit code {result.returncode}\n{cut_off(output)}"


# ---- Skills ----
#
# A skill is a file skills/<name>/SKILL.md in the workspace: front-matter
# (name and description) between --- lines, then the full instructions.
# Only the front-matter goes into the system prompt on every request; the
# model loads the full instructions with load_skill when a task needs them,
# so long instructions don't cost tokens on every message.

SKILLS_FOLDER = "skills"  # relative to the workspace


def parse_skill(text: str) -> tuple[dict, str]:
    """Split a SKILL.md into its front-matter (as a dict) and its instructions.

    The front-matter is simple "key: value" lines between two --- lines.
    """
    if not text.startswith("---"):
        return {}, text.strip()
    _, front_matter, instructions = text.split("---", 2)
    fields = {}
    for line in front_matter.strip().splitlines():
        key, colon, value = line.partition(":")
        if colon:
            fields[key.strip()] = value.strip().strip("\"'")
    return fields, instructions.strip()


def find_skills() -> dict[str, dict]:
    """Every skill in the workspace, by name: its description and instructions.

    Read on every call, so adding or editing a skill works without a restart.
    """
    try:
        folder = safe_path(SKILLS_FOLDER)
    except ValueError:
        return {}  # skills/ is a symlink pointing outside the workspace
    skills = {}
    for file in sorted(folder.glob("*/SKILL.md")):
        try:
            # safe_path again: a skill folder could be a symlink pointing outside.
            text = safe_path(str(file.relative_to(WORKSPACE))).read_text(encoding="utf-8")
        except (ValueError, OSError, UnicodeDecodeError):
            continue  # outside the workspace, unreadable or not text
        fields, instructions = parse_skill(text)
        name = fields.get("name") or file.parent.name
        skills[name] = {"description": fields.get("description", ""), "instructions": instructions}
    return skills


def skills_prompt() -> str:
    """The Skills section of the system prompt: each skill's name and
    description only. Empty if the workspace has no skills."""
    skills = find_skills()
    if not skills:
        return ""
    lines = "\n".join(f"- {name}: {skill['description']}" for name, skill in skills.items())
    return (
        "Skills:\n"
        "Skills hold detailed instructions for specific tasks. Only their names and "
        "descriptions are listed here. When a task matches a skill, call load_skill "
        "with its name first, then follow its instructions.\n"
        f"{lines}"
    )


def load_skill(skill: str) -> str:
    """Return a skill's full instructions, or an error message."""
    skills = find_skills()
    if skill not in skills:
        available = ", ".join(skills) or "none"
        return f"Error: there is no skill called {skill}. Available skills: {available}."
    return cut_off(skills[skill]["instructions"]) or "(this skill has no instructions)"


# ---- Tool schemas: how each tool is described to the model ----


def schema(name: str, description: str, properties: dict, required: list[str]) -> dict:
    """One tool schema in the OpenAI "tools" format."""
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {"type": "object", "properties": properties, "required": required},
        },
    }


PATH = {"type": "string", "description": "Path relative to the workspace root, e.g. src/app.py"}
FOLDER = {"type": "string", "description": "Folder to look in, relative to the workspace root. Default: the whole workspace."}

READ_FILE_SCHEMA = schema(
    "read_file",
    "Read a text file from the workspace. Each line starts with its line number and a tab; "
    "the numbers are not part of the file.",
    {
        "path": PATH,
        "offset": {"type": "integer", "description": "First line to read, starting at 1. Default: 1."},
        "limit": {"type": "integer", "description": "How many lines to read. Default: 2000."},
    },
    ["path"],
)

WRITE_FILE_SCHEMA = schema(
    "write_file",
    "Create a new file, or replace a whole file, with the given content. "
    "Folders are created as needed. For small changes to an existing file, use edit_file instead.",
    {"path": PATH, "content": {"type": "string", "description": "The complete new content of the file."}},
    ["path", "content"],
)

EDIT_FILE_SCHEMA = schema(
    "edit_file",
    "Replace one exact piece of text in a file. old_string must match the file exactly "
    "(without line numbers) and appear only once; include surrounding lines to make it unique.",
    {
        "path": PATH,
        "old_string": {"type": "string", "description": "The exact text to replace."},
        "new_string": {"type": "string", "description": "The text to put in its place."},
    },
    ["path", "old_string", "new_string"],
)

LIST_FILES_SCHEMA = schema(
    "list_files",
    "List files whose path matches a glob pattern, like **/*.py or src/*.py. "
    "Skips .git, node_modules, .venv, __pycache__ and .next.",
    {"pattern": {"type": "string", "description": "Glob pattern, e.g. **/*.tsx"}, "path": FOLDER},
    ["pattern"],
)

SEARCH_FILES_SCHEMA = schema(
    "search_files",
    "Search file contents with a regular expression. Returns matching lines as path:line: text. "
    "Skips .git, node_modules, .venv, __pycache__ and .next.",
    {
        "pattern": {"type": "string", "description": "Regular expression, e.g. def \\w+\\("},
        "path": FOLDER,
        "file_pattern": {"type": "string", "description": "Only search files matching this glob, e.g. *.py"},
    },
    ["pattern"],
)

RUN_COMMAND_SCHEMA = schema(
    "run_command",
    "Run one simple command in the workspace folder and return its exit code and output. "
    f"Only these programs are allowed: {', '.join(sorted(ALLOWED_COMMANDS))}. "
    "git is limited to status, log, diff and show. "
    "No chaining, pipes or redirects (; & | < > ` $), and no paths outside the workspace.",
    {"command": {"type": "string", "description": "The command to run, e.g. ls -la src"}},
    ["command"],
)

LOAD_SKILL_SCHEMA = schema(
    "load_skill",
    "Load the full instructions of a skill listed in the Skills section of the system prompt. "
    "Call it before a task that matches the skill's description.",
    # Called "skill", not "name": Ollama mistakes {"name": ...} arguments for a
    # tool call of their own and drops the call.
    {"skill": {"type": "string", "description": "The skill's name, e.g. python-tests"}},
    ["skill"],
)


# ---- Registry ----


class ToolRegistry:
    """The tools the model can use: their schemas (sent to the model) and
    the functions that run them."""

    def __init__(self) -> None:
        self.schemas: list[dict] = []
        self.handlers: dict[str, Callable[..., str]] = {}

    def register(self, schema: dict, handler: Callable[..., str]) -> None:
        """Add a tool: its schema, and the function that runs it."""
        self.schemas.append(schema)
        self.handlers[schema["function"]["name"]] = handler

    def run(self, name: str, arguments: str) -> str:
        """Run a tool the model asked for. Problems come back as an error message
        for the model to read, instead of crashing the loop."""
        handler = self.handlers.get(name)
        if handler is None:
            return f"Error: there is no tool called {name}."
        try:
            return handler(**json.loads(arguments or "{}"))
        except (json.JSONDecodeError, TypeError) as error:
            return f"Error: bad arguments for {name}: {error}"


def setup_tools() -> ToolRegistry:
    """Register all available tools."""
    registry = ToolRegistry()
    registry.register(READ_FILE_SCHEMA, read_file)
    registry.register(WRITE_FILE_SCHEMA, write_file)
    registry.register(EDIT_FILE_SCHEMA, edit_file)
    registry.register(LIST_FILES_SCHEMA, list_files)
    registry.register(SEARCH_FILES_SCHEMA, search_files)
    registry.register(RUN_COMMAND_SCHEMA, run_command)
    registry.register(LOAD_SKILL_SCHEMA, load_skill)
    return registry
