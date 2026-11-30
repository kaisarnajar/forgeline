"""Forgeline backend: forwards chat requests to the model.

Also shows every model call's request and response at /inspect.
"""

import json

import httpx
from fastapi import FastAPI
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from backend.model import calls, combine_chunks, stream_model

app = FastAPI(title="Forgeline")


class Message(BaseModel):
    role: str  # "system", "user" or "assistant"
    content: str


class ChatRequest(BaseModel):
    messages: list[Message]


@app.post("/chat")
def chat(request: ChatRequest) -> StreamingResponse:
    """Stream the model's reply as Server-Sent Events.

    Each event is either {"text": "..."} (the next piece of the reply)
    or {"error": "..."} (the model call failed). The stream ends when
    the reply is complete.
    """
    messages = [m.model_dump() for m in request.messages]

    def events():
        try:
            for text in stream_model(messages):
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
def inspect() -> list[dict]:
    """Every model call so far, oldest first: the exact JSON sent to the model,
    and what it returned (its streamed chunks merged into one response)."""
    return [
        {
            "time": call["time"],
            "request": call["request"],
            "response": combine_chunks(call["response"]),
        }
        for call in calls
    ]
