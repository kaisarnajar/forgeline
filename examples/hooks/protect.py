"""PreToolUse hook: refuse changes to files in protected folders."""

import json
import sys

PROTECTED = ("config/", ".env")

event = json.load(sys.stdin)
arguments = event["arguments"] if isinstance(event["arguments"], dict) else {}
paths = [str(arguments.get(key, "")) for key in ("path", "source", "destination")]
hit = next((p for p in paths if p.startswith(PROTECTED)), None)
if hit:
    print(f"{hit} is protected. Don't change it; tell the user what you wanted to do instead.", file=sys.stderr)
    sys.exit(2)  # block: the model gets this reason as the tool result
