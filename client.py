"""Forgeline client: sends one message to the backend and prints the reply.

Usage: python client.py "your message"
"""

import os
import sys

import httpx

SERVER_URL = os.getenv("FORGELINE_SERVER_URL", "http://localhost:8000")

message = " ".join(sys.argv[1:]) or "Hello!"

response = httpx.post(
    f"{SERVER_URL}/chat",
    json={"messages": [{"role": "user", "content": message}]},
    timeout=300,
)
response.raise_for_status()
print(response.json()["reply"])
