"""Talks to the model.

Works with any OpenAI-compatible API (Ollama, Groq, OpenRouter, ...).
Pick the model with environment variables; no code changes needed.
"""

import os

import httpx

BASE_URL = os.getenv("FORGELINE_BASE_URL", "http://localhost:11434/v1")
API_KEY = os.getenv("FORGELINE_API_KEY", "ollama")  # Ollama ignores the key
MODEL = os.getenv("FORGELINE_MODEL", "devstral-small-2:24b")


def ask_model(messages: list[dict]) -> str:
    """Send the conversation to the model and return its reply.

    Raises httpx.HTTPError if the model can't be reached.
    """
    response = httpx.post(
        f"{BASE_URL}/chat/completions",
        headers={"Authorization": f"Bearer {API_KEY}"},
        json={"model": MODEL, "messages": messages},
        timeout=300,  # local models can be slow
    )
    response.raise_for_status()
    return response.json()["choices"][0]["message"]["content"]
