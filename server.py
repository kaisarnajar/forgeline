"""Forgeline backend: receives chat requests and forwards them to a model.

Works with any OpenAI-compatible API (Ollama, Groq, OpenRouter, ...).
Pick the model with environment variables; no code changes needed.
"""

import os

import httpx
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

BASE_URL = os.getenv("FORGELINE_BASE_URL", "http://localhost:11434/v1")
API_KEY = os.getenv("FORGELINE_API_KEY", "ollama")  # Ollama ignores the key
MODEL = os.getenv("FORGELINE_MODEL", "devstral-small-2:24b")

app = FastAPI(title="Forgeline")


class Message(BaseModel):
    role: str  # "system", "user" or "assistant"
    content: str


class ChatRequest(BaseModel):
    messages: list[Message]


class ChatResponse(BaseModel):
    reply: str


@app.post("/chat")
def chat(request: ChatRequest) -> ChatResponse:
    try:
        response = httpx.post(
            f"{BASE_URL}/chat/completions",
            headers={"Authorization": f"Bearer {API_KEY}"},
            json={
                "model": MODEL,
                "messages": [m.model_dump() for m in request.messages],
            },
            timeout=300,  # local models can be slow
        )
        response.raise_for_status()
    except httpx.HTTPError as error:
        raise HTTPException(status_code=502, detail=f"Model request failed: {error}")

    reply = response.json()["choices"][0]["message"]["content"]
    return ChatResponse(reply=reply)
