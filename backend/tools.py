"""Tools the model can call during the agent loop.

To add a tool: write its function, describe it in TOOLS, and add it to
TOOL_FUNCTIONS.
"""

import json
import os
from pathlib import Path

# The folder the agent can read. Defaults to the Forgeline project itself.
WORKSPACE = Path(os.getenv("FORGELINE_WORKSPACE", Path(__file__).parent.parent)).resolve()

# Longest file content sent back to the model, so one file can't fill the context.
MAX_FILE_CHARS = 6000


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
    if len(text) > MAX_FILE_CHARS:
        text = text[:MAX_FILE_CHARS] + f"\n... (cut off: the file has {len(text)} characters)"
    return text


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
    }
]

TOOL_FUNCTIONS = {"read_file": read_file}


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
