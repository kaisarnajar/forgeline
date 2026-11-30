"""Forgeline client: sends one message to the backend and prints the reply
as it streams in.

Usage: python client.py "your message"
"""

import json
import os
import sys

import httpx

SERVER_URL = os.getenv("FORGELINE_SERVER_URL", "http://localhost:8000")

message = " ".join(sys.argv[1:]) or "Hello!"

with httpx.stream(
    "POST",
    f"{SERVER_URL}/chat",
    json={"messages": [{"role": "user", "content": message}]},
    timeout=300,
) as response:
    response.raise_for_status()
    # Each event is a "data: {json}" line with "reasoning", "text" or "error".
    # Only the answer ("text") is printed; a thinking model's reasoning is skipped.
    for line in response.iter_lines():
        if not line.startswith("data: "):
            continue
        data = json.loads(line.removeprefix("data: "))
        if "error" in data:
            sys.exit(data["error"])
        if "text" in data:
            print(data["text"], end="", flush=True)
print()
