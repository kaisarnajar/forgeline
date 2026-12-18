"""UserPromptSubmit hook: block messages that contain an API key, and add today's date otherwise."""

import json
import re
import sys
from datetime import date

event = json.load(sys.stdin)
# sk- or sk_ keys, even inside a longer name like test_sk_..., and anything written as API_KEY=...
API_KEY = re.compile(r"(?i)(?<![a-z0-9])sk[-_][a-z0-9_-]{16,}|api[_-]?key\s*[=:]\s*\S{8,}")
if API_KEY.search(event["prompt"]):
    print("Your message contains what looks like an API key. Remove it and send again.", file=sys.stderr)
    sys.exit(2)  # block: the message never reaches the model
print(f"Today's date is {date.today().isoformat()}.")  # added to the message as context
