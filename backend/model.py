"""Talks to the model.

Works with any OpenAI-compatible API (Ollama, Groq, OpenRouter, ...).
Pick the model with environment variables; no code changes needed.
"""

import json
import os
from collections.abc import Iterator

import httpx

BASE_URL = os.getenv("FORGELINE_BASE_URL", "http://localhost:11434/v1")
API_KEY = os.getenv("FORGELINE_API_KEY", "ollama")  # Ollama ignores the key
MODEL = os.getenv("FORGELINE_MODEL", "devstral-small-2:24b")

# The last JSON sent to the model and the raw JSON chunks it streamed back,
# for /inspect. Kept in memory only, so it resets when the backend restarts.
last_call: dict = {"request": None, "response": None}


def stream_model(messages: list[dict]) -> Iterator[str]:
    """Send the conversation to the model and yield its reply piece by piece.

    Raises httpx.HTTPError if the model can't be reached or returns an error.
    """
    payload = {
        "model": MODEL,
        "messages": messages,
        "stream": True,
        "stream_options": {"include_usage": True},  # token counts in the last chunk
    }
    chunks: list[dict] = []
    last_call["request"] = payload
    last_call["response"] = chunks  # filled in as chunks arrive

    try:
        with httpx.stream(
            "POST",
            f"{BASE_URL}/chat/completions",
            headers={"Authorization": f"Bearer {API_KEY}"},
            json=payload,
            timeout=300,  # local models can be slow
        ) as response:
            if response.is_error:
                response.read()
                chunks.append({"status": response.status_code, "body": response.text})
                response.raise_for_status()

            # The model streams Server-Sent Events: "data: {json}" lines,
            # ending with "data: [DONE]".
            for line in response.iter_lines():
                if not line.startswith("data: ") or line == "data: [DONE]":
                    continue
                chunk = json.loads(line.removeprefix("data: "))
                chunks.append(chunk)
                for choice in chunk["choices"]:
                    text = choice["delta"].get("content")
                    if text:
                        yield text
    except httpx.HTTPError as error:
        chunks.append({"error": str(error)})
        raise
