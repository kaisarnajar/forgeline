"""Forgeline backend: forwards chat requests to the model.

Also shows every model call's request and response at /inspect,
and lists and switches Ollama models at /models and /model.
"""

import json
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from backend import model
from backend.model import combine_chunks, list_models, stream_model, switch_model

app = FastAPI(title="Forgeline")

# Sent to the model before every conversation. Read on each request, so
# edits to the file apply to the next message without a restart.
SYSTEM_PROMPT_FILE = Path(__file__).parent / "system_prompt.md"

# Model calls for each chat session, oldest first, for /inspect.
# The frontend makes a new session id on every page load (and later on
# "new chat"), so each fresh chat starts with an empty list.
# Kept in memory only, so it resets when the backend restarts.
sessions: dict[str, list[dict]] = {}


class Message(BaseModel):
    role: str  # "system", "user" or "assistant"
    content: str


class ChatRequest(BaseModel):
    messages: list[Message]
    session_id: str = "default"  # which chat this message belongs to


@app.post("/chat")
def chat(request: ChatRequest) -> StreamingResponse:
    """Stream the model's reply as Server-Sent Events.

    Each event is one of {"reasoning": "..."} (the next piece of a thinking
    model's reasoning), {"text": "..."} (the next piece of the answer), or
    {"error": "..."} (the model call failed). The stream ends when the reply
    is complete.
    """
    system_prompt = {"role": "system", "content": SYSTEM_PROMPT_FILE.read_text().strip()}
    messages = [system_prompt] + [m.model_dump() for m in request.messages]
    calls = sessions.setdefault(request.session_id, [])

    def events():
        try:
            for kind, piece in stream_model(messages, calls):  # kind: "reasoning" or "text"
                yield f"data: {json.dumps({kind: piece})}\n\n"
        except httpx.HTTPError as error:
            yield f"data: {json.dumps({'error': f'Model request failed: {error}'})}\n\n"

    # "no-transform" stops proxies (like the Next.js dev server) from
    # gzipping the stream, which would hold every chunk until the end.
    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache, no-transform"},
    )


@app.get("/inspect")
def inspect(session_id: str = "default") -> list[dict]:
    """Every model call in this chat session, oldest first: the exact JSON sent
    to the model, and what it returned (its streamed chunks merged into one)."""
    return [
        {
            "time": call["time"],
            "request": call["request"],
            "response": combine_chunks(call["response"]),
        }
        for call in sessions.get(session_id, [])
    ]


class ModelChoice(BaseModel):
    name: str


@app.get("/models")
def models() -> dict:
    """The chat models Ollama has downloaded, and which one is in use."""
    try:
        available = list_models()
    except httpx.HTTPError as error:
        raise HTTPException(status_code=502, detail=f"Could not list models: {error}")
    return {"current": model.current_model, "models": available}


@app.post("/model")
def set_model(choice: ModelChoice) -> dict:
    """Unload the current model in Ollama and switch to the chosen one."""
    try:
        switch_model(choice.name)
    except httpx.HTTPError as error:
        raise HTTPException(status_code=502, detail=f"Could not switch model: {error}")
    return {"current": model.current_model}
