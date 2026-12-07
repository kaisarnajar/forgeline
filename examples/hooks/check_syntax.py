"""PostToolUse hook: after a Python file is written or edited, report syntax errors to the model."""

import json
import py_compile
import sys

event = json.load(sys.stdin)
arguments = event["arguments"] if isinstance(event["arguments"], dict) else {}
path = str(arguments.get("path", ""))
if path.endswith(".py") and not event["result"].startswith("Error"):
    try:
        py_compile.compile(path, doraise=True)  # hooks run in the workspace, so the path works as is
    except py_compile.PyCompileError as error:
        print(f"Syntax error after this change:\n{error.msg}")  # added to the tool result
