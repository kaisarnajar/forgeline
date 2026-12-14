"""Talks to the model over any OpenAI-compatible API (Ollama, Groq, OpenRouter, ...)."""

import json
import threading
import time
from collections.abc import Iterator
from datetime import datetime
from typing import Any

import httpx

from backend import settings

ATTEMPTS = 3
RETRY_STATUSES = {429, 500, 502, 503, 504, 529}  # busy or briefly down: another try may work
MAX_WAIT = 30  # seconds, even if the API's Retry-After asks for more
NO_TEMPERATURE: set[str] = set()  # models whose API refused a temperature since the backend started


def base_url() -> str:
    return settings.get("base_url").rstrip("/")


def api_key() -> str:
    return settings.get("api_key")  # Ollama ignores the key


def auth() -> dict:
    return {"Authorization": f"Bearer {api_key()}"}


def ollama_url() -> str:
    return base_url().removesuffix("/v1")  # Ollama's own API, used by /model


def is_ollama() -> bool:
    return ":11434" in base_url()  # Ollama's port; anything else is a hosted API


def compress_at() -> int:
    """The token count above which earlier messages are summarized."""
    return settings.get("compress_at_local" if is_ollama() else "compress_at_api")


# Starts as the model setting; /model and the settings page change it.
current_model = settings.get("model")


def list_models() -> list[str]:
    """The chat models Ollama has downloaded (not cloud or embedding-only ones), or the hosted API's."""
    if not is_ollama():
        # Anthropic wants x-api-key and a version; the others read the Bearer key.
        headers = {**auth(), "x-api-key": api_key(), "anthropic-version": "2023-06-01"}
        response = httpx.get(f"{base_url()}/models", headers=headers, timeout=10)
        response.raise_for_status()
        return sorted(m["id"] for m in response.json()["data"])
    response = httpx.get(f"{ollama_url()}/api/tags", timeout=10)
    response.raise_for_status()
    return sorted(
        m["name"]
        for m in response.json()["models"]
        if "remote_host" not in m and "completion" in m.get("capabilities", [])
    )


def can_see(name: str) -> bool:
    """Whether a model reads images: Ollama lists "vision" in its capabilities; hosted models are assumed to."""
    if not is_ollama():
        return True
    try:
        response = httpx.get(f"{ollama_url()}/api/tags", timeout=10)
        response.raise_for_status()
    except httpx.HTTPError:
        return False
    return any(m["name"] == name and "vision" in m.get("capabilities", []) for m in response.json()["models"])


def api_messages(messages: list[dict]) -> list[dict]:
    """The messages as the API takes them: a message's images become image parts of its content."""
    sent = []
    for message in messages:
        images = message.get("images")
        message = {key: value for key, value in message.items() if key != "images"}
        if images:
            message["content"] = [{"type": "text", "text": message["content"]}]
            message["content"] += [{"type": "image_url", "image_url": {"url": url}} for url in images]
        sent.append(message)
    return sent


def switch_model(name: str) -> None:
    global current_model
    if name == current_model:
        return
    if not is_ollama():  # hosted models are always loaded
        current_model = name
        return
    # In Ollama, keep_alive 0 unloads a model, and a request without a prompt loads one.
    httpx.post(
        f"{ollama_url()}/api/generate", json={"model": current_model, "keep_alive": 0}, timeout=60
    ).raise_for_status()
    httpx.post(f"{ollama_url()}/api/generate", json={"model": name}, timeout=300).raise_for_status()
    current_model = name


def stream_model(
    messages: list[dict], steps: list[dict], tools: list[dict], purpose: str | None = None, model: str = "",
    stop: threading.Event | None = None, temperature: float | None = None,
) -> Iterator[tuple[str, Any]]:
    """Yield text, reasoning and each tool call as soon as it's complete, then usage; log to steps."""
    payload = {
        "model": model or current_model,
        "messages": api_messages(messages),  # a copy, so Inspect keeps what was sent at this step
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    if tools:  # some APIs refuse an empty list
        payload["tools"] = tools
    if temperature is not None and payload["model"] not in NO_TEMPERATURE:
        payload["temperature"] = temperature
    chunks: list[dict] = []  # filled in below; Inspect reads it live while the reply streams
    sent = 0
    step = {"time": datetime.now().strftime("%H:%M:%S"), "request": payload, "response": chunks}
    if purpose:
        step["purpose"] = purpose
    steps.append(step)

    for attempt in range(1, ATTEMPTS + 1):
        try:
            # Local models can be slow, hence the long timeout.
            with httpx.stream(
                "POST", f"{base_url()}/chat/completions", headers=auth(), json=payload, timeout=300
            ) as response:
                if response.is_error:
                    response.read()
                    if refused_temperature(response, payload):
                        NO_TEMPERATURE.add(payload["model"])
                        del payload["temperature"]
                        retry = {"attempt": attempt, "reason": "temperature refused", "wait": 0}
                        step.setdefault("retries", []).append(retry)
                        continue
                    if response.status_code in RETRY_STATUSES and attempt < ATTEMPTS:
                        wait = retry_wait(attempt, response)
                        yield from wait_to_retry(step, attempt, f"status {response.status_code}", wait, stop)
                        if stop is not None and stop.is_set():
                            return
                        continue
                    chunks.append({"status": response.status_code, "body": response.text})
                    response.raise_for_status()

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
                    if any(choice["delta"].get("tool_calls") for choice in chunk["choices"]):
                        for call in collect_tool_calls(chunks)[sent:]:
                            if not is_complete(call):
                                break  # keep the order: later calls wait for this one
                            sent += 1
                            yield "tool_call", call
            break
        except httpx.TransportError as error:  # no connection, a timeout, a dropped stream
            # Once part of the reply went out, a retry would repeat it.
            if chunks or attempt == ATTEMPTS:
                chunks.append({"error": str(error)})
                raise
            yield from wait_to_retry(step, attempt, type(error).__name__, retry_wait(attempt), stop)
            if stop is not None and stop.is_set():
                return
        except httpx.HTTPError as error:
            chunks.append({"error": str(error)})
            raise

    usage = [c["usage"] for c in chunks if c.get("usage")]
    if usage:
        yield "usage", usage[-1]
    for call in collect_tool_calls(chunks)[sent:]:  # any left, e.g. with broken arguments
        yield "tool_call", call


def refused_temperature(response: httpx.Response, payload: dict) -> bool:
    """Whether the API turned the request down only because of its temperature, which some models don't take."""
    return response.status_code == 400 and "temperature" in payload and "temperature" in response.text


def retry_wait(attempt: int, response: httpx.Response | None = None) -> float:
    """Seconds before the next try: the API's Retry-After if it gives one, else 2, then 4."""
    asked = response.headers.get("retry-after", "") if response is not None else ""
    return min(float(asked), MAX_WAIT) if asked.replace(".", "", 1).isdigit() else 2.0 * attempt


def wait_to_retry(
    step: dict, attempt: int, reason: str, wait: float, stop: threading.Event | None
) -> Iterator[tuple[str, Any]]:
    """Log a failed try for Inspect, tell the chat, and wait; Stop ends the wait early."""
    step.setdefault("retries", []).append({"attempt": attempt, "reason": reason, "wait": wait})
    yield "retry", {"reason": reason, "wait": wait}
    if stop is not None:
        stop.wait(wait)
    else:
        time.sleep(wait)


def ask_model(
    prompt: str, text: str, steps: list[dict], purpose: str, main: bool = False, temperature: float | None = None
) -> str:
    """One call with no tools: its text answer. The side model by default; main=True for planning and writing."""
    request = [{"role": "system", "content": prompt}, {"role": "user", "content": text}]
    model = "" if main else settings.get("side_model")
    stream = stream_model(request, steps, [], purpose, model, temperature=temperature)
    return "".join(piece for kind, piece in stream if kind == "text").strip()


def parse_json(text: str) -> dict | None:
    """The JSON object in a model's reply (it may wrap it in a code fence or a sentence), or None."""
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end < start:
        return None
    try:
        data = json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def count_tokens(messages: list[dict], tools: list[dict]) -> int:
    """Prompt size as the model counts it, via a 1-token reply (no counting endpoint exists)."""
    payload = {"model": current_model, "messages": api_messages(messages), "max_tokens": 1}
    if tools:
        payload["tools"] = tools
    for attempt in range(1, ATTEMPTS + 1):
        try:
            response = httpx.post(f"{base_url()}/chat/completions", headers=auth(), json=payload, timeout=300)
        except httpx.TransportError:
            if attempt == ATTEMPTS:
                raise
            time.sleep(retry_wait(attempt))
            continue
        if response.status_code in RETRY_STATUSES and attempt < ATTEMPTS:
            time.sleep(retry_wait(attempt, response))
            continue
        response.raise_for_status()
        return response.json()["usage"]["prompt_tokens"]


def collect_tool_calls(chunks: list[dict]) -> list[dict]:
    """Glue streamed tool-call pieces with the same index into complete calls."""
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


def is_complete(call: dict) -> bool:
    """Whether a streamed tool call is whole: its arguments are a closed JSON object."""
    try:
        return bool(call["function"]["name"]) and isinstance(json.loads(call["function"]["arguments"]), dict)
    except json.JSONDecodeError:
        return False


def get_reasoning(delta: dict) -> str | None:
    # Ollama and Groq call it "reasoning"; some other providers "reasoning_content".
    return delta.get("reasoning") or delta.get("reasoning_content")


def combine_chunks(chunks: list[dict] | None) -> dict | None:
    """Merge streamed chunks into one non-streamed-style reply; {"errors": [...]} on failure."""
    if not chunks:
        return None
    errors = [c for c in chunks if "choices" not in c]
    if errors:
        return {"errors": errors}

    with_choices = [c for c in chunks if c["choices"]]
    content = "".join(c["choices"][0]["delta"].get("content") or "" for c in with_choices)
    reasoning = "".join(get_reasoning(c["choices"][0]["delta"]) or "" for c in with_choices)
    message = {"role": "assistant", "content": content}
    if reasoning:
        message["reasoning"] = reasoning
    tool_calls = collect_tool_calls(chunks)
    if tool_calls:
        message["tool_calls"] = tool_calls
    # Anthropic leaves finish_reason out of most chunks.
    finish_reasons = [reason for c in with_choices if (reason := c["choices"][0].get("finish_reason"))]
    usage = [c["usage"] for c in chunks if c.get("usage")]

    first = chunks[0]
    return {
        "id": first.get("id"),
        "object": "chat.completion",
        "created": first.get("created"),
        "model": first.get("model"),
        "choices": [
            {
                "index": 0,
                "message": message,
                "finish_reason": finish_reasons[-1] if finish_reasons else None,
            }
        ],
        "usage": usage[-1] if usage else None,
    }
