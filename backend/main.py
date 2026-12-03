"""Forgeline backend: the agent loop (and plan and execute) at /chat, plus /compact, /inspect,
/tokens, /models and /model."""

import json
import os
import re
from collections.abc import Generator
from concurrent.futures import ThreadPoolExecutor, as_completed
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

# Nags for an agent loop stuck in tool calls: a soft reminder, then a hard stop. After the hard
# one the model gets no tools, so it must answer, and the loop always ends.
SOFT_NAG = 8  # tool calls
HARD_NAG = 16
SOFT_NAG_TEXT = (
    "Reminder: you have used {calls} tool calls so far. Check whether you already have what you "
    "need. If you do, answer now; if not, carry on, but only with calls that are really needed."
)
HARD_NAG_TEXT = (
    "Stop: you have used {calls} tool calls, which is too many. Don't call any more tools. Reply "
    "now with a short summary: what you did, what is still missing, and why the task can't be "
    "finished this way."
)

# Sub agents: only the main agent gets this tool; each sub agent runs with the normal tools.
MAX_SUBAGENTS = 4
SUBAGENTS_SCHEMA = {
    "type": "function",
    "function": {
        "name": "run_subagents",
        "description": (
            "Run 2 to 4 independent tasks in parallel, each by a sub agent with its own tools "
            "and a fresh context. Use it only when the tasks don't depend on each other, like "
            "creating separate files. Each task must be self-contained, since a sub agent sees "
            "nothing else. You get back each sub agent's final answer."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "tasks": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "One complete task description per sub agent",
                },
            },
            "required": ["tasks"],
        },
    },
}
MAIN_SCHEMAS = tools.schemas + [SUBAGENTS_SCHEMA]
SUBAGENT_RULES = (
    "You are a sub agent: do only this task, using your tools. Don't say something is done "
    "unless a tool did it. Your final reply goes to the main agent, so say in one or two "
    "sentences what you did or found."
)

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

# Plan and execute (/plan): the planner's instructions, and the request for the final report.
MAX_TASKS = 6
PLAN_PROMPT = """\
You plan work for Forgeline, an AI coding agent that can read, write, edit, list and \
search files in a workspace and run safe commands.

Split the user's latest request into 2 to 6 small, concrete steps that can be done one \
after another. Each step should be one clear action, like "Create calc.py with an add \
function".

Reply with only a numbered list, one step per line, and nothing else:
1. ...
2. ..."""
# Without /plan the planner also decides: small requests get "NO PLAN" and a normal answer.
NO_PLAN_RULE = """

But if the request is small (a question, a chat, or something a few tool calls can do), \
or is a few independent tasks that sub agents can do in parallel, don't plan it: reply \
with only NO PLAN."""
PLAN_LINE = re.compile(r"\s*\d+[.)]\s+(.+)")  # "1. Do this" or "1) Do this"
STEP_RULES = (
    "Use your tools to actually do it, for example write_file to create a file. "
    "Don't say something is done unless a tool did it. "
    "When it's done, say in one or two sentences what you did."
)
REPORT_PROMPT = (
    "All steps have run. Briefly tell me what was done, as a short list. Base it only on what "
    "the steps actually did with their tools, and say plainly if anything failed or is missing."
)

# For /inspect: per session id, one turn per user message with its model calls. In memory only.
sessions: dict[str, list[dict]] = {}


class Message(BaseModel):
    role: str  # "system" (an earlier summary), "user" or "assistant"
    content: str


class ChatRequest(BaseModel):
    messages: list[Message]
    session_id: str = "default"
    plan: bool = False  # /plan: always plan, instead of letting the planner decide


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
        if count_tokens(messages, MAIN_SCHEMAS) <= COMPRESS_AT:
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


def event(data: dict) -> str:
    return f"data: {json.dumps(data)}\n\n"


def agent_loop(
    messages: list[dict], steps: list[dict], schemas: list[dict] | None = None
) -> Generator[dict, None, str]:
    """Call the model, run the tools it asks for, repeat until it answers; returns the answer."""
    schemas = MAIN_SCHEMAS if schemas is None else schemas
    calls, nagged = 0, False  # tool calls so far, and whether the soft nag was sent
    while True:
        stopped = calls >= HARD_NAG  # after the hard nag: no tools, so the model must answer
        text, tool_calls = "", []
        for kind, piece in stream_model(messages, steps, [] if stopped else schemas):
            if kind == "tool_calls":
                tool_calls = piece
            else:
                text += piece if kind == "text" else ""
                yield {kind: piece}

        if not tool_calls or stopped:
            return text

        messages.append({"role": "assistant", "content": text, "tool_calls": tool_calls})
        for call in tool_calls:
            name, arguments = call["function"]["name"], call["function"]["arguments"]
            yield {"tool": {"name": name, "arguments": arguments}}
            if name == "run_subagents" and SUBAGENTS_SCHEMA in schemas:
                result = yield from run_subagents(arguments, steps)
            else:
                result = tools.run(name, arguments)
            messages.append({"role": "tool", "tool_call_id": call["id"], "content": result})
            calls += 1

        if calls >= HARD_NAG or (calls >= SOFT_NAG and not nagged):
            level = "hard" if calls >= HARD_NAG else "soft"
            nagged = True
            yield {"nag": {"level": level, "calls": calls}}
            reminder = HARD_NAG_TEXT if level == "hard" else SOFT_NAG_TEXT
            messages.append({"role": "user", "content": reminder.format(calls=calls)})


def run_subagent(task: str, number: int, steps: list[dict]) -> tuple[str, bool]:
    """One sub agent: a fresh conversation with just its task; returns its answer and if it finished."""
    messages = [
        {"role": "system", "content": build_system_prompt()},
        {"role": "user", "content": f"{task}\n\n{SUBAGENT_RULES}"},
    ]
    own: list[dict] = []  # its model calls, added to Inspect when it finishes
    loop = agent_loop(messages, own, tools.schemas)  # no run_subagents: sub agents can't nest
    gave_up = False
    try:
        while True:
            gave_up = gave_up or next(loop).get("nag", {}).get("level") == "hard"
    except StopIteration as done:
        return done.value, bool(done.value) and not gave_up
    except httpx.HTTPError:
        return "", False
    finally:
        for step in own:
            step["subagent"] = number
        steps.extend(own)


def run_subagents(arguments: str, steps: list[dict]) -> Generator[dict, None, str]:
    """Run the tasks in parallel, each in its own sub agent; returns their final answers."""
    try:
        tasks = [str(task) for task in json.loads(arguments)["tasks"]][:MAX_SUBAGENTS]
    except (json.JSONDecodeError, KeyError, TypeError) as error:
        return f"Error: bad arguments for run_subagents: {error}"
    if not tasks:
        return "Error: give at least one task."

    yield {"agents": tasks}
    results = [""] * len(tasks)
    with ThreadPoolExecutor(len(tasks)) as pool:
        futures = {pool.submit(run_subagent, task, i + 1, steps): i for i, task in enumerate(tasks)}
        for i in futures.values():
            yield {"agent": {"index": i, "status": "running"}}
        for future in as_completed(futures):
            i = futures[future]
            results[i], finished = future.result()
            yield {"agent": {"index": i, "status": "done" if finished else "failed"}}

    return "\n\n".join(
        f"Sub agent {i + 1} ({task}):\n{result or 'Not finished.'}"
        for i, (task, result) in enumerate(zip(tasks, results))
    )


def make_plan(messages: list[dict], steps: list[dict], forced: bool) -> list[str]:
    """Ask the model to split the request into steps (none if it needs no plan); shown in Inspect."""
    prompt = PLAN_PROMPT if forced else PLAN_PROMPT + NO_PLAN_RULE
    request = [{"role": "system", "content": prompt}, *messages[1:]]  # no tools: just the plan
    try:
        text = "".join(piece for kind, piece in stream_model(request, steps, []) if kind == "text")
    finally:
        steps[-1]["purpose"] = "plan"
    return [match.group(1).strip() for line in text.splitlines() if (match := PLAN_LINE.match(line))][:MAX_TASKS]


def describe_call(call: dict) -> str:
    """A tool call in a few words, like "write_file calc/convert.py" (never a file's content)."""
    name = call["function"]["name"]
    try:
        args = json.loads(call["function"]["arguments"] or "{}")
    except json.JSONDecodeError:
        return name
    shown = next((args[key] for key in ("path", "pattern", "command", "skill") if key in args), "")
    return f"{name} {shown}".strip()


def run_task(messages: list[dict], steps: list[dict]) -> Generator[dict, None, tuple[str, bool]]:
    """agent_loop, plus whether it finished: after a hard nag the task counts as failed."""
    loop = agent_loop(messages, steps)
    gave_up = False
    while True:
        try:
            data = next(loop)
        except StopIteration as done:
            return done.value, bool(done.value) and not gave_up
        gave_up = gave_up or data.get("nag", {}).get("level") == "hard"
        yield data


def plan_and_execute(messages: list[dict], steps: list[dict], forced: bool) -> Generator[dict, None, None]:
    """Plan the request, run each task with the agent loop, then report what was done."""
    tasks = make_plan(messages, steps, forced)
    if not tasks:  # no plan needed (or none usable): answer normally instead
        yield from agent_loop(messages, steps)
        return
    yield {"plan": tasks}

    plan = "\n".join(f"{n}. {task}" for n, task in enumerate(tasks, start=1))
    request, history = messages[-1]["content"], messages[:-1]
    done: list[str] = []  # written by us, not the model: what each step did and which tools it used

    # Each step gets a fresh conversation: earlier steps go in as "Done so far", not as assistant
    # replies, because the model copied those ("I created X") instead of calling tools.
    for i, task in enumerate(tasks):
        progress = "\n".join(done) or "Nothing yet."
        instructions = (
            f"{request}\n\nWe're doing this in steps:\n{plan}\n\nDone so far:\n{progress}\n\n"
            f"Do only step {i + 1} now: {task}\n{STEP_RULES}"
        )
        conversation = history + [{"role": "user", "content": instructions}]

        yield {"section": f"Step {i + 1} of {len(tasks)}: {task}"}
        yield {"task": {"index": i, "status": "running"}}
        result, finished = yield from run_task(conversation, steps)
        yield {"task": {"index": i, "status": "done" if finished else "failed"}}

        used = [describe_call(call) for m in conversation for call in m.get("tool_calls", [])]
        status = "" if finished else "(failed, not finished) "
        done.append(f"{i + 1}. {status}{result or 'Not finished.'} (tools used: {', '.join(used) or 'none'})")

    progress = "\n".join(done)
    report = f"{request}\n\nWe did this in steps. What each step did:\n{progress}\n\n{REPORT_PROMPT}"
    yield {"section": "Summary"}
    yield from agent_loop(history + [{"role": "user", "content": report}], steps)


@app.post("/chat")
def chat(request: ChatRequest) -> StreamingResponse:
    """Run the agent loop (or plan and execute), streaming its events as SSE.

    Events: summary, reasoning, text, tool, usage, error; when planned also plan, section, task.
    """
    system_prompt = {"role": "system", "content": build_system_prompt()}
    messages = [system_prompt] + [m.model_dump() for m in request.messages]
    turn = {
        "time": datetime.now().strftime("%H:%M:%S"),
        "user": request.messages[-1].content,
        "steps": [],
    }
    sessions.setdefault(request.session_id, []).append(turn)

    def events():
        try:
            summary = auto_compact(messages, turn["steps"])
            if summary:
                yield event({"summary": summary})
            for data in plan_and_execute(messages, turn["steps"], request.plan):
                yield event(data)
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
        "tools": MAIN_SCHEMAS,
    }
    try:
        tokens = count_tokens(turn["context"]["messages"], MAIN_SCHEMAS)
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
                    "subagent": step.get("subagent"),  # its number; None for the main agent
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
            if turn_step.get("purpose", "agent") == "agent" and "subagent" not in turn_step:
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
