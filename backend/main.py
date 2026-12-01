"""Forgeline backend: forwards chat requests to the model.

Also shows every model call's request and response at /inspect, where the
chat's tokens go at /tokens, and lists and switches Ollama models at /models
and /model.
"""

import json
import os
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from backend import model
from backend.model import combine_chunks, count_tokens, list_models, stream_model, switch_model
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

# Context compression: when a reply's model call used more tokens than this,
# the conversation is summarized, and the browser sends the summary instead of
# the earlier messages from then on. Kept below the model's context size (8K
# with Ollama, see the README) so there's room left to write the summary.
COMPRESS_AT = int(os.getenv("FORGELINE_COMPRESS_AT", "6000"))

SUMMARY_PROMPT = """\
You compress a conversation between a user and Forgeline, an AI coding agent, \
so the conversation can continue with less context.

Write one short summary, under 200 words, that keeps what's needed to continue:
- what the user wants and any instructions they gave
- important facts: names, file paths, decisions, code details
- what has been done so far, and what is still open

Plain text only. Start directly with the summary."""

# Longest tool result put into the conversation sent for summarizing. Tool
# results (like a whole file) are the biggest part of the context, and the
# summary only needs the gist.
MAX_SUMMARY_TOOL_CHARS = 500

# Micro compact: during one message's agent loop, only the newest tool results
# are kept in full. Older ones are replaced by a short summary written by the
# model, since a few whole files would otherwise fill the context.
KEEP_TOOL_RESULTS = 3
# Tool results shorter than this (like errors or "Edited file") are kept as
# they are: a summary wouldn't be much shorter.
MIN_COMPACT_CHARS = 300

TOOL_SUMMARY_PROMPT = """\
You shorten the result of a tool that an AI coding agent ran, so the agent \
can keep working with less context.

Summarize the result in 1-2 sentences. Keep what the agent may still need: \
file names, line numbers, names of functions and variables, key values and \
errors. Plain text only. Start directly with the summary."""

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
    # No tools: the model should only write the summary.
    summary = "".join(piece for kind, piece in stream_model(request, steps, []) if kind == "text")
    steps[-1]["purpose"] = "summary"
    return summary.strip()


def micro_compact(messages: list[dict], compacted: set[str], steps: list[dict]) -> Iterator[str]:
    """Replace every tool result older than the newest KEEP_TOOL_RESULTS with a
    short summary from the model, and yield the name of each tool compacted.

    `compacted` holds the tool call ids already handled, so each result is
    summarized at most once. Messages are replaced, not changed in place,
    because Inspect keeps the earlier requests, which share these dicts.
    """
    positions = [i for i, m in enumerate(messages) if m["role"] == "tool"]
    for i in positions[:-KEEP_TOOL_RESULTS]:
        message = messages[i]
        if message["tool_call_id"] in compacted:
            continue
        compacted.add(message["tool_call_id"])
        if len(message["content"]) < MIN_COMPACT_CHARS:
            continue
        call = find_tool_call(messages, message["tool_call_id"])
        summary = summarize_tool_result(call, message["content"], steps)
        if summary:
            content = f"(Older tool result, summarized to save space) {summary}"
            messages[i] = {**message, "content": content}
            yield call["name"]


def find_tool_call(messages: list[dict], call_id: str) -> dict:
    """The name and arguments of the tool call with this id."""
    for message in messages:
        for call in message.get("tool_calls", []):
            if call["id"] == call_id:
                return call["function"]
    return {"name": "unknown tool", "arguments": ""}


def summarize_tool_result(call: dict, result: str, steps: list[dict]) -> str:
    """A 1-2 sentence summary of one tool result, or "" if the model couldn't be
    asked (the full result is then kept). Recorded in `steps` for Inspect."""
    request = [
        {"role": "system", "content": TOOL_SUMMARY_PROMPT},
        {"role": "user", "content": f"Tool: {call['name']} {call['arguments']}\n\nResult:\n{result}"},
    ]
    try:
        summary = "".join(piece for kind, piece in stream_model(request, steps, []) if kind == "text")
    except httpx.HTTPError:
        return ""
    finally:
        steps[-1]["purpose"] = "tool_summary"
    return summary.strip()


def compressed_size(system_prompt: dict, summary: str) -> int | None:
    """How many tokens the chat takes up after compression: the system prompt,
    the tools and the summary, sent the way the browser will send it next time
    (see toHistory in page.tsx). None if the model couldn't be asked."""
    summary_message = {"role": "system", "content": f"Summary of the conversation so far: {summary}"}
    try:
        return count_tokens([system_prompt, summary_message], tools.schemas)
    except (httpx.HTTPError, KeyError):
        return None  # only the header's number is affected; the chat goes on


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
    (token counts after each model call), {"compacted": "read_file"} (an older
    tool result was replaced by a summary), {"summary": "..."} (the chat passed
    COMPRESS_AT tokens and was summarized; send this instead of the earlier
    messages from now on), or {"error": "..."} (something failed). The stream ends when the reply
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

    compacted: set[str] = set()  # tool call ids whose results micro compact has handled

    def events():
        try:
            for _ in range(MAX_STEPS):
                text, tool_calls, usage = "", [], None
                for kind, piece in stream_model(messages, turn["steps"], tools.schemas):
                    if kind == "tool_calls":
                        tool_calls = piece
                    else:  # "reasoning", "text" or "usage": pass it straight to the browser
                        text += piece if kind == "text" else ""
                        usage = piece if kind == "usage" else usage
                        yield event({kind: piece})

                if not tool_calls:
                    # The model answered; the loop is done. If the chat has grown
                    # too big, summarize it so the next message sends less.
                    if usage and usage["total_tokens"] > COMPRESS_AT:
                        messages.append({"role": "assistant", "content": text})
                        summary = summarize(messages[1:], turn["steps"])  # without the system prompt
                        if summary:
                            yield event({"summary": summary})
                            # The chat is smaller now; send its new size for the header.
                            tokens = compressed_size(messages[0], summary)
                            if tokens:
                                yield event({"usage": {
                                    "prompt_tokens": tokens, "completion_tokens": 0, "total_tokens": tokens,
                                }})
                    return

                # Micro compact: summarize tool results older than the newest few.
                # Done now, before this round's tools run, so every result being
                # summarized is one the model has already seen in full.
                for name in micro_compact(messages, compacted, turn["steps"]):
                    yield event({"compacted": name})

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
                {
                    "request": step["request"],
                    "response": combine_chunks(step["response"]),
                    "purpose": step.get("purpose", "agent"),  # "agent", "summary" or "tool_summary"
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
    the tool definitions, each kind of message, and the reply.

    The model only reports totals, so each part is measured: the messages are
    counted one more at a time (without tools), and each gets the tokens it added.
    The tool definitions are the difference between the whole request with and
    without them; measuring them that way works wherever the model's chat template
    puts them (Devstral's puts them just before the last user message). That's one
    small model call per message, but Ollama reuses the work for the part it has
    already seen, so it's quick. The parts add up to the total.
    """
    steps = [
        step
        for turn in sessions.get(session_id, [])
        for step in turn["steps"]
        if step.get("purpose", "agent") == "agent"
    ]
    if not steps:
        raise HTTPException(status_code=404, detail="No model calls in this chat yet.")
    response = combine_chunks(steps[-1]["response"])
    if not response or not response.get("usage"):
        raise HTTPException(status_code=409, detail="The latest reply hasn't finished yet.")

    messages = steps[-1]["request"]["messages"]
    schemas = steps[-1]["request"].get("tools", [])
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
    parts["Reply"] = response["usage"]["completion_tokens"]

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
