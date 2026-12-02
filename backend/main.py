"""Forgeline backend: the agent loop at /chat, plus /compact, /inspect, /tokens, /models and /model."""

import json
import os
from datetime import datetime
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from backend import model
from backend.model import combine_chunks, count_tokens, list_models, stream_model, switch_model
from backend.tools import cut_off, safe_path, setup_tools, skills_prompt

app = FastAPI(title="Forgeline")

tools = setup_tools()

# Most model calls per agent loop, so a model that keeps calling tools can't loop forever.
MAX_STEPS = 10

# Read on every request, so edits apply to the next message without a restart.
SYSTEM_PROMPT_FILE = Path(__file__).parent / "system_prompt.md"
AGENT_FILE = "agent.md"  # the user's project instructions, relative to the workspace

# Summarize earlier messages above this many tokens; below the 8K context to leave room for the reply.
COMPRESS_AT = int(os.getenv("FORGELINE_COMPRESS_AT", "6000"))

SUMMARY_PROMPT = """\
You compress a conversation between a user and Forgeline, an AI coding agent, \
so the conversation can continue with less context.

Write the summary in exactly this format:

Facts from the user:
- one line per fact the user gave: about themselves, their project or their \
preferences (names, languages, tools, file paths, decisions, instructions)

Done so far:
- one short line per thing that was asked and done

Still open:
- what is unfinished, or "nothing"

Rules:
- If the conversation starts with an earlier summary, copy every line of its \
"Facts from the user" into yours, then add any new facts. Never drop a fact.
- Keep the user's exact words for names and values.
- Under 200 words. Plain text, no other headings. Start directly with \
"Facts from the user:"."""

MAX_SUMMARY_TOOL_CHARS = 500  # tool results are the bulk of the context; the summary needs the gist

# For /inspect: per session id, one turn per user message with its model calls. In memory only.
sessions: dict[str, list[dict]] = {}


class Message(BaseModel):
    role: str  # "system" (an earlier summary), "user" or "assistant"
    content: str


class ChatRequest(BaseModel):
    messages: list[Message]
    session_id: str = "default"


def build_system_prompt() -> str:
    """The system prompt, then the skills list, then agent.md if the workspace has one."""
    prompt = SYSTEM_PROMPT_FILE.read_text().strip()
    skills = skills_prompt()
    if skills:
        prompt = f"{prompt}\n\n{skills}"
    try:
        # safe_path refuses a symlink pointing outside the workspace, like in the tools.
        instructions = safe_path(AGENT_FILE).read_text(encoding="utf-8").strip()
    except (ValueError, OSError):
        return prompt
    if not instructions:
        return prompt
    return (
        f"{prompt}\n\n"
        "Project instructions:\n"
        "The user wrote these in agent.md in the workspace. Follow them; "
        "they take priority over the general guidance above.\n\n"
        f"{cut_off(instructions)}"
    )


def summarize(conversation: list[dict], steps: list[dict]) -> str:
    """Ask the model for a short summary; the call is recorded in `steps` for Inspect."""
    transcript = "\n\n".join(describe_message(m) for m in conversation)
    request = [
        {"role": "system", "content": SUMMARY_PROMPT},
        {"role": "user", "content": f"The conversation:\n\n{transcript}"},
    ]
    try:
        summary = "".join(piece for kind, piece in stream_model(request, steps, []) if kind == "text")
    finally:
        steps[-1]["purpose"] = "summary"  # in finally, so Inspect labels failed calls right too
    return summary.strip()


def auto_compact(messages: list[dict], steps: list[dict]) -> str:
    """If over COMPRESS_AT tokens, replace the earlier messages in place with a summary.

    Returns the summary, or "" if nothing was compressed (small chat or model unreachable).
    """
    if len(messages) <= 2:  # just the system prompt and the new message
        return ""
    try:
        if count_tokens(messages, tools.schemas) <= COMPRESS_AT:
            return ""
        summary = summarize(messages[1:-1], steps)
    except (httpx.HTTPError, KeyError):
        return ""
    if summary:
        messages[1:-1] = [summary_message(summary)]
    return summary


def summary_message(summary: str) -> dict:
    # Wording must match toHistory in frontend/app/page.tsx, which sends it from then on.
    return {"role": "system", "content": f"Summary of the conversation so far: {summary}"}


def describe_message(message: dict) -> str:
    """One message as plain text, for the summary request."""
    role, content = message["role"], message["content"]
    if role == "system":
        return f"Earlier summary: {content}"
    if role == "tool":
        if len(content) > MAX_SUMMARY_TOOL_CHARS:
            content = content[:MAX_SUMMARY_TOOL_CHARS] + " ... (cut off)"
        return f"Tool result: {content}"
    lines = [f"{role.capitalize()}: {content}"] if content else []
    for call in message.get("tool_calls", []):
        lines.append(f"Assistant used {call['function']['name']} {call['function']['arguments']}")
    return "\n".join(lines)


@app.post("/chat")
def chat(request: ChatRequest) -> StreamingResponse:
    """Run the agent loop, streaming summary/reasoning/text/tool/usage/error events as SSE."""
    system_prompt = {"role": "system", "content": build_system_prompt()}
    messages = [system_prompt] + [m.model_dump() for m in request.messages]
    turn = {
        "time": datetime.now().strftime("%H:%M:%S"),
        "user": request.messages[-1].content,
        "steps": [],
    }
    sessions.setdefault(request.session_id, []).append(turn)

    def event(data: dict) -> str:
        return f"data: {json.dumps(data)}\n\n"

    def events():
        try:
            summary = auto_compact(messages, turn["steps"])
            if summary:
                yield event({"summary": summary})

            for _ in range(MAX_STEPS):
                text, tool_calls = "", []
                for kind, piece in stream_model(messages, turn["steps"], tools.schemas):
                    if kind == "tool_calls":
                        tool_calls = piece
                    else:
                        text += piece if kind == "text" else ""
                        yield event({kind: piece})

                if not tool_calls:
                    return

                messages.append({"role": "assistant", "content": text, "tool_calls": tool_calls})
                for call in tool_calls:
                    name, arguments = call["function"]["name"], call["function"]["arguments"]
                    yield event({"tool": {"name": name, "arguments": arguments}})
                    result = tools.run(name, arguments)
                    messages.append({"role": "tool", "tool_call_id": call["id"], "content": result})

            yield event({"error": f"Stopped after {MAX_STEPS} steps without a final answer."})
        except httpx.HTTPError as error:
            yield event({"error": f"Model request failed: {error}"})

    # "no-transform" stops the Next.js proxy from gzipping, which buffers the stream until the end.
    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache, no-transform"},
    )


@app.post("/compact")
def compact(request: ChatRequest) -> dict:
    """Summarize the whole chat now; returns the summary and the new token count (or None)."""
    conversation = [m.model_dump() for m in request.messages]
    if not conversation:
        raise HTTPException(status_code=400, detail="Nothing to compact yet: send a message first.")
    turn = {"time": datetime.now().strftime("%H:%M:%S"), "user": "/compact", "steps": []}
    sessions.setdefault(request.session_id, []).append(turn)

    try:
        summary = summarize(conversation, turn["steps"])
    except httpx.HTTPError as error:
        raise HTTPException(status_code=502, detail=f"Could not compact: {error}")
    if not summary:
        raise HTTPException(status_code=502, detail="Could not compact: the model wrote an empty summary.")

    # What the next request will start with, so /tokens describes the compacted chat.
    turn["context"] = {
        "messages": [{"role": "system", "content": build_system_prompt()}, summary_message(summary)],
        "tools": tools.schemas,
    }
    try:
        tokens = count_tokens(turn["context"]["messages"], tools.schemas)
    except (httpx.HTTPError, KeyError):
        tokens = None
    return {"summary": summary, "tokens": tokens}


@app.get("/inspect")
def inspect(session_id: str = "default") -> list[dict]:
    """Each turn of the session with the exact JSON sent per model call and its merged reply."""
    return [
        {
            "time": turn["time"],
            "user": turn["user"],
            "steps": [
                {
                    "request": step["request"],
                    "response": combine_chunks(step["response"]),
                    "purpose": step.get("purpose", "agent"),
                }
                for step in turn["steps"]
            ],
        }
        for turn in sessions.get(session_id, [])
    ]


def token_category(message: dict) -> str:
    if message["role"] == "system":  # after the first message: an earlier summary
        return "Summary of earlier messages"
    if message["role"] == "tool":
        return "Tool results"
    if message.get("tool_calls"):
        return "Tool calls"
    return "Your messages" if message["role"] == "user" else "Model's answers"


@app.get("/tokens")
def token_breakdown(session_id: str = "default") -> dict:
    """Token breakdown of the latest agent call (or the compacted chat, after /compact).

    Messages are counted one more at a time; the parts add up to the total.
    """
    request, step = None, None  # step stays None for the compacted chat: it has no reply
    for turn in sessions.get(session_id, []):
        for turn_step in turn["steps"]:
            if turn_step.get("purpose", "agent") == "agent":
                request, step = turn_step["request"], turn_step
        if "context" in turn:
            request, step = turn["context"], None
    if request is None:
        raise HTTPException(status_code=404, detail="No model calls in this chat yet.")
    reply_tokens = None
    if step is not None:
        response = combine_chunks(step["response"])
        if not response or not response.get("usage"):
            raise HTTPException(status_code=409, detail="The latest reply hasn't finished yet.")
        reply_tokens = response["usage"]["completion_tokens"]

    messages = request["messages"]
    schemas = request.get("tools", [])
    parts: dict[str, int] = {}
    try:
        previous = count_tokens(messages[:1], [])
        parts["System prompt"] = previous
        parts["Tool definitions"] = 0  # set here so it's listed second
        for i in range(1, len(messages)):
            current = count_tokens(messages[: i + 1], [])
            label = token_category(messages[i])
            parts[label] = parts.get(label, 0) + current - previous
            previous = current
        # A with/without difference, since Devstral's template puts tools by the last user message.
        parts["Tool definitions"] = count_tokens(messages, schemas) - previous
    except (httpx.HTTPError, KeyError) as error:
        raise HTTPException(status_code=502, detail=f"Could not count tokens: {error}")
    if reply_tokens is not None:
        parts["Reply"] = reply_tokens

    return {
        "parts": [{"label": label, "tokens": tokens} for label, tokens in parts.items()],
        "total": sum(parts.values()),
    }


class ModelChoice(BaseModel):
    name: str


@app.get("/models")
def models() -> dict:
    try:
        available = list_models()
    except httpx.HTTPError as error:
        raise HTTPException(status_code=502, detail=f"Could not list models: {error}")
    return {"current": model.current_model, "models": available}


@app.post("/model")
def set_model(choice: ModelChoice) -> dict:
    try:
        switch_model(choice.name)
    except httpx.HTTPError as error:
        raise HTTPException(status_code=502, detail=f"Could not switch model: {error}")
    return {"current": model.current_model}
