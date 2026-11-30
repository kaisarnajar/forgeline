"""Talks to the model.

Works with any OpenAI-compatible API (Ollama, Groq, OpenRouter, ...).
Pick the model with environment variables; no code changes needed.
"""

import json
import os
from collections.abc import Iterator
from datetime import datetime

import httpx

BASE_URL = os.getenv("FORGELINE_BASE_URL", "http://localhost:11434/v1")
API_KEY = os.getenv("FORGELINE_API_KEY", "ollama")  # Ollama ignores the key
MODEL = os.getenv("FORGELINE_MODEL", "devstral-small-2:24b")

# Every model call since the backend started, oldest first, for /inspect:
# when it started, the JSON sent, and the raw JSON chunks streamed back.
# Kept in memory only, so it resets when the backend restarts.
calls: list[dict] = []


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
    chunks: list[dict] = []  # filled in as chunks arrive
    calls.append({
        "time": datetime.now().strftime("%H:%M:%S"),
        "request": payload,
        "response": chunks,
    })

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


def combine_chunks(chunks: list[dict] | None) -> dict | None:
    """Merge streamed chunks into one response, shaped like a non-streamed reply.

    Returns None if nothing has arrived yet, or {"errors": [...]} if the call failed.
    """
    if not chunks:
        return None
    errors = [c for c in chunks if "choices" not in c]
    if errors:
        return {"errors": errors}

    with_choices = [c for c in chunks if c["choices"]]
    content = "".join(c["choices"][0]["delta"].get("content") or "" for c in with_choices)
    finish_reasons = [c["choices"][0]["finish_reason"] for c in with_choices]
    usage = [c["usage"] for c in chunks if c.get("usage")]

    first = chunks[0]
    return {
        "id": first["id"],
        "object": "chat.completion",
        "created": first["created"],
        "model": first["model"],
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": finish_reasons[-1] if finish_reasons else None,
            }
        ],
        "usage": usage[-1] if usage else None,  # only in the last chunk
    }
