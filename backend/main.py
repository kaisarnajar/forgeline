"""Forgeline backend: the HTTP endpoints. The work happens in the modules they call:

    chats.py        saved chats for the sidebar
    agent.py        the agent loop, nags, sub agents and the team tools
    team.py         teams: teammates that keep their history
    jobs.py         background sub agent jobs
    safety.py       the safety check on each new message
    stop.py         the Stop button: each reply's stop flag
    plan.py         plan and execute
    compaction.py   context compression (auto-compact and /compact)
    token_count.py  the /tokens breakdown
    prompts.py      the system prompt and the other prompt texts
    tools.py        the tools, the sandbox and skills
    model.py        talking to the model
"""

import json
from datetime import datetime

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from backend import chats, jobs, model, team
from backend.agent import MAIN_SCHEMAS, agent_loop
from backend.compaction import auto_compact, summarize, summary_message
from backend.model import combine_chunks, count_tokens, list_models, switch_model
from backend.plan import plan_and_execute
from backend.safety import refusal
from backend.stop import new_flag, request_stop
from backend.prompts import build_system_prompt
from backend.token_count import breakdown, latest_request
from backend.tools import all_worktrees

app = FastAPI(title="Forgeline")

# What each chat did, for /inspect and /tokens: per session id, one turn per user message (or
# /compact), each with the model calls ("steps") it made. In memory only.
sessions: dict[str, list[dict]] = {}


class Message(BaseModel):
    role: str  # "system" (an earlier summary), "user" or "assistant"
    content: str


class ChatRequest(BaseModel):
    messages: list[Message]
    session_id: str = "default"
    plan: bool = False  # /plan: always plan, instead of letting the planner decide
    notification: bool = False  # the last message is a finished job's report: no planning


class ModelChoice(BaseModel):
    name: str


class SavedChat(BaseModel):
    messages: list[dict]  # as the browser shows them


class StopRequest(BaseModel):
    session_id: str


class Pin(BaseModel):
    pinned: bool


def new_turn(session_id: str, user: str) -> dict:
    """Start recording a turn (one user message, or /compact) for /inspect."""
    turn = {"time": datetime.now().strftime("%H:%M:%S"), "user": user, "steps": []}
    sessions.setdefault(session_id, []).append(turn)
    return turn


def event(data: dict) -> str:
    """One Server-Sent Event."""
    return f"data: {json.dumps(data)}\n\n"


@app.post("/chat")
def chat(request: ChatRequest) -> StreamingResponse:
    """Answer the latest message, streaming events (text, tools, plan steps, ...) as they happen."""
    messages = [{"role": "system", "content": build_system_prompt()}]
    messages += [m.model_dump() for m in request.messages]
    turn = new_turn(request.session_id, request.messages[-1].content)
    stop = new_flag(request.session_id)

    def events():
        try:
            summary = auto_compact(messages, turn["steps"])
            if summary:
                yield event({"summary": summary})
            # A background job's report is ours, not the user's: only the user's messages are checked.
            refused = "" if request.notification else refusal(messages[-1]["content"], turn["steps"])
            if refused:
                yield event({"text": refused})
                return
            if request.notification:
                loop = agent_loop(messages, turn["steps"], session_id=request.session_id, stop=stop)
            else:
                loop = plan_and_execute(messages, turn["steps"], request.plan, request.session_id, stop)
            for data in loop:
                yield event(data)
        except httpx.HTTPError as error:
            yield event({"error": f"Model request failed: {error}"})

    # "no-transform" stops the Next.js proxy from gzipping, which buffers the stream until the end.
    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache, no-transform"},
    )


@app.post("/stop")
def stop_reply(request: StopRequest) -> dict:
    """The Stop button: end the chat's running reply (its tools, sub agents and teammates too)."""
    return {"stopped": request_stop(request.session_id)}


@app.post("/compact")
def compact(request: ChatRequest) -> dict:
    """Summarize the whole chat now; returns the summary and the new token count (or None)."""
    conversation = [m.model_dump() for m in request.messages]
    if not conversation:
        raise HTTPException(status_code=400, detail="Nothing to compact yet: send a message first.")
    turn = new_turn(request.session_id, "/compact")

    try:
        summary = summarize(conversation, turn["steps"])
    except httpx.HTTPError as error:
        raise HTTPException(status_code=502, detail=f"Could not compact: {error}")
    if not summary:
        raise HTTPException(status_code=502, detail="Could not compact: the model wrote an empty summary.")

    # What the next request will start with, so /tokens describes the compacted chat.
    turn["context"] = {
        "messages": [{"role": "system", "content": build_system_prompt()}, summary_message(summary)],
        "tools": MAIN_SCHEMAS,
    }
    try:
        tokens = count_tokens(turn["context"]["messages"], MAIN_SCHEMAS)
    except (httpx.HTTPError, KeyError):
        tokens = None  # only the token count is unknown; the compaction itself worked
    return {"summary": summary, "tokens": tokens}


@app.get("/inspect")
def inspect(session_id: str = "default") -> list[dict]:
    """Each turn of the chat with the exact JSON sent per model call and its merged reply."""
    return [
        {
            "time": turn["time"],
            "user": turn["user"],
            "steps": [
                {
                    "request": step["request"],
                    "response": combine_chunks(step["response"]),
                    "purpose": step.get("purpose", "agent"),
                    "subagent": step.get("subagent"),  # its number; None for the main agent
                }
                for step in turn["steps"]
            ],
        }
        for turn in sessions.get(session_id, [])
    ]


@app.get("/chats")
def list_chats() -> list[dict]:
    """The saved chats for the sidebar, newest first."""
    return chats.listing()


@app.get("/chats/{chat_id}")
def get_chat(chat_id: str) -> dict:
    """One saved chat, with its messages."""
    if chat_id not in chats.chats:
        raise HTTPException(status_code=404, detail="No such chat.")
    return chats.chats[chat_id]


@app.put("/chats/{chat_id}")
def save_chat(chat_id: str, chat: SavedChat) -> dict:
    """Save a chat after each reply."""
    chats.save(chat_id, chat.messages)
    return {"ok": True}


@app.put("/chats/{chat_id}/pin")
def pin_chat(chat_id: str, pin: Pin) -> dict:
    """Pin or unpin a chat."""
    if chat_id not in chats.chats:
        raise HTTPException(status_code=404, detail="No such chat.")
    chats.pin(chat_id, pin.pinned)
    return {"ok": True}


@app.delete("/chats/{chat_id}")
def delete_chat(chat_id: str) -> dict:
    """Delete a chat, with its Inspect history, background jobs and team."""
    chats.chats.pop(chat_id, None)
    sessions.pop(chat_id, None)
    jobs.jobs.pop(chat_id, None)
    team.teams.pop(chat_id, None)  # its teammates' threads just stay idle
    return {"ok": True}


@app.get("/jobs")
def list_jobs(session_id: str = "default") -> list[dict]:
    """The chat's background jobs: each sub agent's status, and the report once it's done."""
    return [
        {
            "id": job["id"],
            "status": job["status"],
            "done": job["done"],
            "report": jobs.report(job) if job["done"] else None,
        }
        for job in jobs.jobs.get(session_id, [])
    ]


@app.get("/worktrees")
def worktrees() -> dict:
    """/worktrees: every repo in the workspace and its worktrees, one per line."""
    try:
        return {"text": all_worktrees()}
    except (ValueError, OSError) as error:
        raise HTTPException(status_code=502, detail=f"Could not list worktrees: {error}")


@app.get("/tokens")
def tokens(session_id: str = "default") -> dict:
    """Where the tokens of the chat's latest model call go (see token_count.py)."""
    request, step = latest_request(sessions.get(session_id, []))
    if request is None:
        raise HTTPException(status_code=404, detail="No model calls in this chat yet.")
    reply_tokens = None
    if step is not None:
        response = combine_chunks(step["response"])
        if not response or not response.get("usage"):  # usage only comes in the last chunk
            raise HTTPException(status_code=409, detail="The latest reply hasn't finished yet.")
        reply_tokens = response["usage"]["completion_tokens"]

    try:
        parts = breakdown(request["messages"], request.get("tools", []))
    except (httpx.HTTPError, KeyError) as error:
        raise HTTPException(status_code=502, detail=f"Could not count tokens: {error}")
    if reply_tokens is not None:
        parts["Reply"] = reply_tokens

    return {
        "parts": [{"label": label, "tokens": count} for label, count in parts.items()],
        "total": sum(parts.values()),
    }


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
    """Switch Ollama to another model."""
    try:
        switch_model(choice.name)
    except httpx.HTTPError as error:
        raise HTTPException(status_code=502, detail=f"Could not switch model: {error}")
    return {"current": model.current_model}
