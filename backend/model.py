"""Talks to the model.

Works with any OpenAI-compatible API (Ollama, Groq, OpenRouter, ...).
Pick the model with environment variables; no code changes needed.
"""

import os

import httpx

BASE_URL = os.getenv("FORGELINE_BASE_URL", "http://localhost:11434/v1")
API_KEY = os.getenv("FORGELINE_API_KEY", "ollama")  # Ollama ignores the key
MODEL = os.getenv("FORGELINE_MODEL", "devstral-small-2:24b")

# The last JSON sent to the model and the raw JSON it returned, for /inspect.
# Kept in memory only, so it resets when the backend restarts.
last_call: dict = {"request": None, "response": None}


def ask_model(messages: list[dict]) -> str:
    """Send the conversation to the model and return its reply.

    Raises httpx.HTTPError if the model can't be reached.
    """
    payload = {"model": MODEL, "messages": messages}
    last_call["request"] = payload
    last_call["response"] = None

    try:
        response = httpx.post(
            f"{BASE_URL}/chat/completions",
            headers={"Authorization": f"Bearer {API_KEY}"},
            json=payload,
            timeout=300,  # local models can be slow
        )
    except httpx.HTTPError as error:
        last_call["response"] = {"error": str(error)}
        raise

    try:
        last_call["response"] = response.json()
    except ValueError:  # not JSON, e.g. an HTML error page
        last_call["response"] = {"status": response.status_code, "body": response.text}

    response.raise_for_status()
    return last_call["response"]["choices"][0]["message"]["content"]
