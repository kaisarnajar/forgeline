"""Talks to the model.

Works with any OpenAI-compatible API (Ollama, Groq, OpenRouter, ...).
Pick the model with environment variables; no code changes needed.
"""

import json
import os
from collections.abc import Iterator
from datetime import datetime
from typing import Any

import httpx

BASE_URL = os.getenv("FORGELINE_BASE_URL", "http://localhost:11434/v1")
API_KEY = os.getenv("FORGELINE_API_KEY", "ollama")  # Ollama ignores the key
OLLAMA_URL = BASE_URL.removesuffix("/v1")  # Ollama's own API, used by /model

# The model used for chat. Starts as FORGELINE_MODEL; /model can change it.
current_model = os.getenv("FORGELINE_MODEL", "devstral-small-2:24b")


def list_models() -> list[str]:
    """The chat models Ollama has downloaded (not cloud or embedding-only ones)."""
    response = httpx.get(f"{OLLAMA_URL}/api/tags", timeout=10)
    response.raise_for_status()
    return sorted(
        m["name"]
        for m in response.json()["models"]
        if "remote_host" not in m and "completion" in m.get("capabilities", [])
    )


def switch_model(name: str) -> None:
    """Unload the current model from Ollama's memory, load `name`, and use it from now on.

    Raises httpx.HTTPError if Ollama can't unload or load the model.
    """
    global current_model
    if name == current_model:
        return
    # In Ollama, keep_alive 0 unloads a model, and a request without a prompt loads one.
    httpx.post(
        f"{OLLAMA_URL}/api/generate", json={"model": current_model, "keep_alive": 0}, timeout=60
    ).raise_for_status()
    httpx.post(f"{OLLAMA_URL}/api/generate", json={"model": name}, timeout=300).raise_for_status()
    current_model = name


def stream_model(
    messages: list[dict], calls: list[dict], tools: list[dict]
) -> Iterator[tuple[str, Any]]:
    """Send the conversation and the available tools to the model, and yield its
    reply piece by piece: ("reasoning", piece) for a thinking model's reasoning,
    ("text", piece) for the answer, and at the end ("usage", {...}) with the
    token counts if the model sent them, and ("tool_calls", [...]) if the model
    asked to use tools.

    Records the call in `calls` for /inspect: when it started, the JSON sent,
    and the raw JSON chunks streamed back (filled in as they arrive).

    Raises httpx.HTTPError if the model can't be reached or returns an error.
    """
    payload = {
        "model": current_model,
        "messages": list(messages),  # a copy, so Inspect keeps what was sent at this step
        "stream": True,
        "stream_options": {"include_usage": True},  # token counts in the last chunk
    }
    if tools:  # left out when there are none; some APIs refuse an empty list
        payload["tools"] = tools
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
                    reasoning = get_reasoning(choice["delta"])
                    if reasoning:
                        yield "reasoning", reasoning
                    text = choice["delta"].get("content")
                    if text:
                        yield "text", text
    except httpx.HTTPError as error:
        chunks.append({"error": str(error)})
        raise

    usage = [c["usage"] for c in chunks if c.get("usage")]
    if usage:  # only in the last chunk
        yield "usage", usage[-1]
    tool_calls = collect_tool_calls(chunks)
    if tool_calls:
        yield "tool_calls", tool_calls


def count_tokens(messages: list[dict], tools: list[dict]) -> int:
    """How many tokens these messages and tools take up, as the model counts them.

    OpenAI-compatible APIs have no counting endpoint, so this asks for a reply of
    one token and reads the prompt size from the usage. Cheap with Ollama, which
    reuses the work for the system prompt and tools it already did.

    Raises httpx.HTTPError if the model can't be reached or returns an error.
    """
    payload = {"model": current_model, "messages": messages, "max_tokens": 1}
    if tools:
        payload["tools"] = tools
    response = httpx.post(
        f"{BASE_URL}/chat/completions",
        headers={"Authorization": f"Bearer {API_KEY}"},
        json=payload,
        timeout=300,
    )
    response.raise_for_status()
    return response.json()["usage"]["prompt_tokens"]


def collect_tool_calls(chunks: list[dict]) -> list[dict]:
    """Join the tool-call pieces in streamed chunks into complete tool calls.

    A call can arrive split over several chunks (its arguments especially),
    so pieces with the same index are glued together.
    """
    calls: dict[int, dict] = {}
    for chunk in chunks:
        for choice in chunk.get("choices", []):
            for piece in choice["delta"].get("tool_calls") or []:
                call = calls.setdefault(
                    piece.get("index", 0),
                    {"id": "", "type": "function", "function": {"name": "", "arguments": ""}},
                )
                if piece.get("id"):
                    call["id"] = piece["id"]
                function = piece.get("function", {})
                call["function"]["name"] += function.get("name") or ""
                call["function"]["arguments"] += function.get("arguments") or ""
    return [calls[index] for index in sorted(calls)]


def get_reasoning(delta: dict) -> str | None:
    """A thinking model's reasoning in a streamed chunk. Ollama and Groq call it
    "reasoning"; some other providers call it "reasoning_content"."""
    return delta.get("reasoning") or delta.get("reasoning_content")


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
    reasoning = "".join(get_reasoning(c["choices"][0]["delta"]) or "" for c in with_choices)
    message = {"role": "assistant", "content": content}
    if reasoning:  # only thinking models have this
        message["reasoning"] = reasoning
    tool_calls = collect_tool_calls(chunks)
    if tool_calls:  # only when the model asked to use tools
        message["tool_calls"] = tool_calls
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
                "message": message,
                "finish_reason": finish_reasons[-1] if finish_reasons else None,
            }
        ],
        "usage": usage[-1] if usage else None,  # only in the last chunk
    }
