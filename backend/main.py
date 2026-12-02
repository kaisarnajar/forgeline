"""Forgeline backend: forwards chat requests to the model.

Also shows every model call's request and response at /inspect, where the
chat's tokens go at /tokens, and lists and switches Ollama models at /models
and /model.
"""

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

# Context compression (auto-compact): checked before every message goes to the
# model. If the request would be bigger than this many tokens, the earlier
# messages are summarized first, and the browser sends the summary instead of
# them from then on. Kept below the model's context size (8K with Ollama, see
# the README) so there's room left for the reply.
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

# Longest tool result put into the conversation sent for summarizing. Tool
# results (like a whole file) are the biggest part of the context, and the
# summary only needs the gist.
MAX_SUMMARY_TOOL_CHARS = 500

# What happened in each chat session, for /inspect: one "turn" per user
# message, oldest first, each with the model calls (steps) of its agent loop.
# The frontend makes a new session id on every page load (and on Clear),
# so each fresh chat starts with an empty list.
# Kept in memory only, so it resets when the backend restarts.
sessions: dict[str, list[dict]] = {}


class Message(BaseModel):
    role: str  # "system" (an earlier summary), "user" or "assistant"
    content: str


class ChatRequest(BaseModel):
    messages: list[Message]
    session_id: str = "default"  # which chat this message belongs to


def build_system_prompt() -> str:
    """The system prompt, then the workspace's skills (names and descriptions
    only), then its agent.md if it has one."""
    prompt = SYSTEM_PROMPT_FILE.read_text().strip()
    skills = skills_prompt()
    if skills:
        prompt = f"{prompt}\n\n{skills}"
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


def summarize(conversation: list[dict], steps: list[dict]) -> str:
    """Ask the model for a short summary of the conversation (context compression).

    The call is recorded in `steps` like the agent loop's own calls, marked
    as a summary, so it shows in Inspect.
    """
    transcript = "\n\n".join(describe_message(m) for m in conversation)
    request = [
        {"role": "system", "content": SUMMARY_PROMPT},
        {"role": "user", "content": f"The conversation:\n\n{transcript}"},
    ]
    try:
        # No tools: the model should only write the summary.
        summary = "".join(piece for kind, piece in stream_model(request, steps, []) if kind == "text")
    finally:
        steps[-1]["purpose"] = "summary"  # also when it failed, so Inspect labels it right
    return summary.strip()


def auto_compact(messages: list[dict], steps: list[dict]) -> str:
    """Context compression, checked before a new message goes to the model.

    `messages` is the request about to be sent: the system prompt, the earlier
    messages and the new user message last. If it's bigger than COMPRESS_AT
    tokens, the earlier messages are summarized and replaced, in place, by one
    summary message (worded like toHistory in page.tsx, which sends it from
    then on). Returns the summary, or "" if nothing was compressed: the chat
    was small enough, or the model couldn't be asked (the full chat is then sent).
    """
    if len(messages) <= 2:  # just the system prompt and the new message: nothing earlier
        return ""
    try:
        if count_tokens(messages, tools.schemas) <= COMPRESS_AT:
            return ""
        summary = summarize(messages[1:-1], steps)  # leave out the system prompt and the new message
    except (httpx.HTTPError, KeyError):
        return ""
    if summary:
        messages[1:-1] = [summary_message(summary)]
    return summary


def summary_message(summary: str) -> dict:
    """The message that stands in for the earlier messages once they're summarized.
    Worded like toHistory in page.tsx, which sends it from then on."""
    return {"role": "system", "content": f"Summary of the conversation so far: {summary}"}


def describe_message(message: dict) -> str:
    """One message of the conversation as plain text, for the summary request."""
    role, content = message["role"], message["content"]
    if role == "system":  # an earlier summary, sent by the browser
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
    """Run the agent loop and stream it as Server-Sent Events.

    The agent loop: ask the model; if it asks to use tools, run them, add
    the results to the conversation, and ask again, until it answers
    without tools (or MAX_STEPS is reached).

    Each event is one of {"reasoning": "..."} (the next piece of a thinking
    model's reasoning), {"text": "..."} (the next piece of the answer),
    {"tool": {"name": ..., "arguments": ...}} (the model used a tool),
    {"usage": {"prompt_tokens": ..., "completion_tokens": ..., "total_tokens": ...}}
    (token counts after each model call), {"summary": "..."} (sent first, before
    the model is asked, if the chat passed COMPRESS_AT tokens and the earlier
    messages were summarized; send this instead of them from now on), or
    {"error": "..."} (something failed). The stream ends when the reply is complete.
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
            # Auto-compact first: if the chat has grown too big, summarize the
            # earlier messages before the model sees the new one.
            summary = auto_compact(messages, turn["steps"])
            if summary:
                yield event({"summary": summary})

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


@app.post("/compact")
def compact(request: ChatRequest) -> dict:
    """/compact: summarize the whole chat now, whatever its size (auto-compact
    only does this above COMPRESS_AT). The browser sends the summary instead of
    the earlier messages from then on.

    Shows in Inspect as a "/compact" turn with its summary call. Returns the
    summary and how many tokens the chat takes up after compacting (system
    prompt, tools and summary), or None for the tokens if they couldn't be counted.
    """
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

    # What the next request will start with, kept so /tokens describes the compacted chat.
    turn["context"] = {
        "messages": [{"role": "system", "content": build_system_prompt()}, summary_message(summary)],
        "tools": tools.schemas,
    }
    try:
        tokens = count_tokens(turn["context"]["messages"], tools.schemas)
    except (httpx.HTTPError, KeyError):
        tokens = None  # only the token count is affected
    return {"summary": summary, "tokens": tokens}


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
                {
                    "request": step["request"],
                    "response": combine_chunks(step["response"]),
                    "purpose": step.get("purpose", "agent"),  # "agent" or "summary"
                }
                for step in turn["steps"]
            ],
        }
        for turn in sessions.get(session_id, [])
    ]


def token_category(message: dict) -> str:
    """Which part of the chat a message belongs to, for the token breakdown."""
    if message["role"] == "system":  # after the first message: an earlier summary
        return "Summary of earlier messages"
    if message["role"] == "tool":
        return "Tool results"
    if message.get("tool_calls"):
        return "Tool calls"
    return "Your messages" if message["role"] == "user" else "Model's answers"


@app.get("/tokens")
def token_breakdown(session_id: str = "default") -> dict:
    """Where the tokens of this chat's latest model call go: the system prompt,
    the tool definitions, each kind of message, and the reply. After /compact,
    it's the compacted chat instead: system prompt, tools and summary.

    The model only reports totals, so each part is measured: the messages are
    counted one more at a time (without tools), and each gets the tokens it added.
    The tool definitions are the difference between the whole request with and
    without them; measuring them that way works wherever the model's chat template
    puts them (Devstral's puts them just before the last user message). That's one
    small model call per message, but Ollama reuses the work for the part it has
    already seen, so it's quick. The parts add up to the total.
    """
    # The latest agent call, or the compacted chat if /compact ran after it.
    request, step = None, None  # step stays None for the compacted chat: no reply in it
    for turn in sessions.get(session_id, []):
        for turn_step in turn["steps"]:
            if turn_step.get("purpose", "agent") == "agent":
                request, step = turn_step["request"], turn_step
        if "context" in turn:  # /compact: no model call to describe yet, just the smaller chat
            request, step = turn["context"], None
    if request is None:
        raise HTTPException(status_code=404, detail="No model calls in this chat yet.")
    reply_tokens = None
    if step is not None:  # an agent call: its reply counts too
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
        parts["Tool definitions"] = 0  # filled in below; set here so it's listed second
        for i in range(1, len(messages)):
            current = count_tokens(messages[: i + 1], [])
            label = token_category(messages[i])
            parts[label] = parts.get(label, 0) + current - previous
            previous = current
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
