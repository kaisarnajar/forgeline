"""UserPromptSubmit hook: block messages that contain an API key, and add today's date otherwise."""

import json
import re
import sys
from datetime import date

event = json.load(sys.stdin)
if re.search(r"\bsk-[A-Za-z0-9_-]{20,}", event["prompt"]):
    print("Your message contains what looks like an API key. Remove it and send again.", file=sys.stderr)
    sys.exit(2)  # block: the message never reaches the model
print(f"Today's date is {date.today().isoformat()}.")  # added to the message as context
