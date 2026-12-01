"""Forgeline backend: forwards chat requests to the model.

Also shows every model call's request and response at /inspect,
and lists and switches Ollama models at /models and /model.
"""

import json
from datetime import datetime
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from backend import model
from backend.model import combine_chunks, list_models, stream_model, switch_model
from backend.tools import cut_off, safe_path, setup_tools

app = FastAPI(title="Forgeline")

# The tools the model can use in the agent loop.
tools = setup_tools()

# Most model calls in one agent loop, so a model that keeps calling tools
# can't loop forever. Editing usually takes a few steps (find, read, edit, answer).
MAX_STEPS = 10

# Sent to the model before every conversation. Read on each request, so
# edits to the file apply to the next message without a restart.
SYSTEM_PROMPT_FILE = Path(__file__).parent / "system_prompt.md"

# The user's instructions for their project, like CLAUDE.md for Claude Code.
# If the workspace has this file, it's added to the system prompt on every
# request, so edits apply to the next message.
AGENT_FILE = "agent.md"  # relative to the workspace

# What happened in each chat session, for /inspect: one "turn" per user
# message, oldest first, each with the model calls (steps) of its agent loop.
# The frontend makes a new session id on every page load (and on Clear),
# so each fresh chat starts with an empty list.
# Kept in memory only, so it resets when the backend restarts.
sessions: dict[str, list[dict]] = {}


class Message(BaseModel):
    role: str  # "system", "user" or "assistant"
    content: str


class ChatRequest(BaseModel):
    messages: list[Message]
    session_id: str = "default"  # which chat this message belongs to


def build_system_prompt() -> str:
    """The system prompt, followed by the workspace's agent.md if it has one."""
    prompt = SYSTEM_PROMPT_FILE.read_text().strip()
    try:
        # safe_path: a symlink pointing outside the workspace is refused, like in the tools.
        instructions = safe_path(AGENT_FILE).read_text(encoding="utf-8").strip()
    except (ValueError, OSError):
        return prompt  # no agent.md, or it's outside the workspace or not a text file
    if not instructions:
        return prompt
    # cut_off keeps a huge agent.md from filling the context.
    return (
        f"{prompt}\n\n"
        "Project instructions:\n"
        "The user wrote these in agent.md in the workspace. Follow them; "
        "they take priority over the general guidance above.\n\n"
        f"{cut_off(instructions)}"
    )


@app.post("/chat")
def chat(request: ChatRequest) -> StreamingResponse:
    """Run the agent loop and stream it as Server-Sent Events.

    The agent loop: ask the model; if it asks to use tools, run them, add
    the results to the conversation, and ask again, until it answers
    without tools (or MAX_STEPS is reached).

    Each event is one of {"reasoning": "..."} (the next piece of a thinking
    model's reasoning), {"text": "..."} (the next piece of the answer),
    {"tool": {"name": ..., "arguments": ...}} (the model used a tool),
    {"usage": {"prompt_tokens": ..., "completion_tokens": ..., "total_tokens": ...}}
    (token counts after each model call), or {"error": "..."} (something failed). The stream ends when the reply
    is complete.
    """
    system_prompt = {"role": "system", "content": build_system_prompt()}
    messages = [system_prompt] + [m.model_dump() for m in request.messages]
    turn = {
        "time": datetime.now().strftime("%H:%M:%S"),
        "user": request.messages[-1].content,
        "steps": [],  # stream_model adds one entry per model call
    }
    sessions.setdefault(request.session_id, []).append(turn)

    def event(data: dict) -> str:
        return f"data: {json.dumps(data)}\n\n"

    def events():
        try:
            for _ in range(MAX_STEPS):
                text, tool_calls = "", []
                for kind, piece in stream_model(messages, turn["steps"], tools.schemas):
                    if kind == "tool_calls":
                        tool_calls = piece
                    else:  # "reasoning", "text" or "usage": pass it straight to the browser
                        text += piece if kind == "text" else ""
                        yield event({kind: piece})

                if not tool_calls:
                    return  # the model answered; the loop is done

                # Remember what the model asked for, then run each tool and add its result.
                messages.append({"role": "assistant", "content": text, "tool_calls": tool_calls})
                for call in tool_calls:
                    name, arguments = call["function"]["name"], call["function"]["arguments"]
                    yield event({"tool": {"name": name, "arguments": arguments}})
                    result = tools.run(name, arguments)
                    messages.append({"role": "tool", "tool_call_id": call["id"], "content": result})

            yield event({"error": f"Stopped after {MAX_STEPS} steps without a final answer."})
        except httpx.HTTPError as error:
            yield event({"error": f"Model request failed: {error}"})

    # "no-transform" stops proxies (like the Next.js dev server) from
    # gzipping the stream, which would hold every chunk until the end.
    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache, no-transform"},
    )


@app.get("/inspect")
def inspect(session_id: str = "default") -> list[dict]:
    """Every user message in this chat session, oldest first, with each model
    call its agent loop made: the exact JSON sent to the model, and what it
    returned (its streamed chunks merged into one)."""
    return [
        {
            "time": turn["time"],
            "user": turn["user"],
            "steps": [
                {"request": step["request"], "response": combine_chunks(step["response"])}
                for step in turn["steps"]
            ],
        }
        for turn in sessions.get(session_id, [])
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
