"""Forgeline backend: forwards chat requests to the model."""

import httpx
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from backend.model import ask_model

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
        reply = ask_model([m.model_dump() for m in request.messages])
    except httpx.HTTPError as error:
        raise HTTPException(status_code=502, detail=f"Model request failed: {error}")
    return ChatResponse(reply=reply)
