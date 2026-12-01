"""Tools the model can call during the agent loop.

To add a tool: write its function, describe it in TOOLS, and add it to
TOOL_FUNCTIONS.
"""

import json
import os
import shlex
import subprocess
from pathlib import Path

# The folder the agent works in. Defaults to the Forgeline project itself.
WORKSPACE = Path(os.getenv("FORGELINE_WORKSPACE", Path(__file__).parent.parent)).resolve()

# Longest file content or command output sent back to the model, so one
# result can't fill the context.
MAX_FILE_CHARS = 6000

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


def cut_off(text: str) -> str:
    """Shorten text to MAX_FILE_CHARS, saying so if it was cut."""
    if len(text) <= MAX_FILE_CHARS:
        return text
    return text[:MAX_FILE_CHARS] + f"\n... (cut off: {len(text)} characters in total)"


def read_file(path: str) -> str:
    """Return the text of a file inside the workspace, or an error message."""
    file = (WORKSPACE / path).resolve()
    if not file.is_relative_to(WORKSPACE):
        return f"Error: {path} is outside the workspace."
    if not file.is_file():
        return f"Error: {path} is not a file."
    try:
        text = file.read_text()
    except UnicodeDecodeError:
        return f"Error: {path} is not a text file."
    return cut_off(text)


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
            return f"Error: {arg} points outside the project folder."

    try:
        # No shell: the command runs exactly as split above, nothing else.
        result = subprocess.run(
            args, cwd=WORKSPACE, capture_output=True, text=True, timeout=COMMAND_TIMEOUT
        )
    except FileNotFoundError:
        return f"Error: {program} is not installed."
    except subprocess.TimeoutExpired:
        return f"Error: the command took longer than {COMMAND_TIMEOUT} seconds and was stopped."
    output = (result.stdout + result.stderr) or "(no output)"
    return f"Exit code {result.returncode}\n{cut_off(output)}"


# Tool descriptions sent to the model, in the OpenAI "tools" format.
TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read a text file from the user's project and return its contents.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Path relative to the project root, e.g. backend/main.py",
                    }
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_command",
            "description": (
                "Run one simple command in the project folder and return its exit code and output. "
                f"Only these programs are allowed: {', '.join(sorted(ALLOWED_COMMANDS))}. "
                "git is limited to status, log, diff and show. "
                "No chaining, pipes or redirects (; & | < > ` $), and no paths outside the project."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {
                        "type": "string",
                        "description": "The command to run, e.g. ls -la backend",
                    }
                },
                "required": ["command"],
            },
        },
    },
]

TOOL_FUNCTIONS = {"read_file": read_file, "run_command": run_command}


def run_tool(name: str, arguments: str) -> str:
    """Run a tool the model asked for. Problems come back as an error message
    for the model to read, instead of crashing the loop."""
    function = TOOL_FUNCTIONS.get(name)
    if function is None:
        return f"Error: there is no tool called {name}."
    try:
        return function(**json.loads(arguments or "{}"))
    except (json.JSONDecodeError, TypeError) as error:
        return f"Error: bad arguments for {name}: {error}"
