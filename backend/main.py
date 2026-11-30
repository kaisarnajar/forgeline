"""Forgeline backend: forwards chat requests to the model.

Also shows every model call's request and response at /inspect.
"""

import json
from pathlib import Path

import httpx
from fastapi import FastAPI
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from backend.model import combine_chunks, stream_model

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

    Each event is either {"text": "..."} (the next piece of the reply)
    or {"error": "..."} (the model call failed). The stream ends when
    the reply is complete.
    """
    system_prompt = {"role": "system", "content": SYSTEM_PROMPT_FILE.read_text().strip()}
    messages = [system_prompt] + [m.model_dump() for m in request.messages]
    calls =sessions.setdefault(request.session_id, [])

    def events():
        try:
            for text in stream_model(messages, calls):
                yield f"data: {json.dumps({'text': text})}\n\n"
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
