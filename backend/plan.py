import json
import re
import threading
from collections.abc import Generator

from backend import settings
from backend.agent import agent_loop
from backend.approvals import Ask
from backend.model import stream_model
from backend.prompts import (
    EARLIER_RESULTS_TEXT,
    NO_PLAN_RULE,
    PLAN_PROMPT,
    REPORT_PROMPT,
    SHORTEN_RESULTS_PROMPT,
    STEP_RULES,
)

MAX_TASKS = 6
PLAN_LINE = re.compile(r"\s*\d+[.)]\s+(.+)")  # "1. Do this" or "1) Do this"


def plan_and_execute(
    messages: list[dict],
    steps: list[dict],
    forced: bool,
    session_id: str,
    stop: threading.Event,
    ask: Ask | None = None,
) -> Generator[dict, None, None]:
    """Plan the request and run each step, or just answer it if the planner says no plan."""
    tasks = make_plan(messages, steps, forced)
    if not tasks:
        yield from agent_loop(messages, steps, session_id=session_id, stop=stop, ask=ask)
        return
    yield {"plan": tasks}

    plan = "\n".join(f"{n}. {task}" for n, task in enumerate(tasks, start=1))
    request, history = messages[-1]["content"], messages[:-1]
    done: list[str] = []  # written by us, not the model: what each step did and which tools it used
    carried = ""  # earlier steps' tool calls and results, so later steps don't redo them

    # Earlier steps go in as "Done so far", not replies: the model copied those instead of acting.
    for i, task in enumerate(tasks):
        if stop.is_set():
            return
        progress = "\n".join(done) or "Nothing yet."
        if len(carried) // 4 > settings.get("compress_at") // 2:  # about 4 characters per token; half the room at most
            carried = shorten_results(carried, steps)
        earlier = EARLIER_RESULTS_TEXT.format(results=carried.strip()) if carried else ""
        instructions = (
            f"{request}\n\nWe're doing this in steps:\n{plan}\n\nDone so far:\n{progress}\n\n{earlier}"
            f"Do only step {i + 1} now: {task}\n{STEP_RULES}"
        )
        conversation = history + [{"role": "user", "content": instructions}]
        start = len(conversation)

        yield {"section": f"Step {i + 1} of {len(tasks)}: {task}"}
        yield {"task": {"index": i, "status": "running"}}
        # Sub agents wait here (background=False), since later steps need their results.
        result, finished = yield from agent_loop(
            conversation, steps, session_id=session_id, background=False, stop=stop, ask=ask
        )
        yield {"task": {"index": i, "status": "done" if finished else "failed"}}

        new = conversation[start:]  # what this step added: its tool calls and their results
        carried += tool_results(new)
        used = [describe_call(call) for m in new for call in m.get("tool_calls", [])]
        status = "" if finished else "(failed, not finished) "
        done.append(f"{i + 1}. {status}{result or 'Not finished.'} (tools used: {', '.join(used) or 'none'})")

    if stop.is_set():
        return
    progress = "\n".join(done)
    if len(carried) // 4 > settings.get("compress_at") // 2:
        carried = shorten_results(carried, steps)
    earlier = EARLIER_RESULTS_TEXT.format(results=carried.strip()) if carried else ""
    report = f"{request}\n\nWe did this in steps. What each step did:\n{progress}\n\n{earlier}{REPORT_PROMPT}"
    yield {"section": "Summary"}
    yield from agent_loop(history + [{"role": "user", "content": report}], steps, stop=stop, ask=ask)


def make_plan(messages: list[dict], steps: list[dict], forced: bool) -> list[str]:
    """Ask the model to split the request into steps; [] if it needs no plan."""
    prompt = PLAN_PROMPT if forced else PLAN_PROMPT + NO_PLAN_RULE
    request = [{"role": "system", "content": prompt}, *messages[1:]]
    reply = "".join(piece for kind, piece in stream_model(request, steps, [], "plan") if kind == "text")
    # Keep only the numbered lines; "NO PLAN" (or anything else) gives [].
    tasks = [match.group(1).strip() for line in reply.splitlines() if (match := PLAN_LINE.match(line))]
    return tasks[:MAX_TASKS]


def tool_results(messages: list[dict]) -> str:
    """Each tool call in these messages with its result, as text for a later step."""
    results = {m["tool_call_id"]: m["content"] for m in messages if m["role"] == "tool"}
    return "".join(
        f"\n\n{describe_call(call)}:\n{results.get(call['id'], '(no result)')}"
        for m in messages
        for call in m.get("tool_calls") or []
    )


def shorten_results(results: str, steps: list[dict]) -> str:
    """Summarize carried tool results that grew too big; keeps them as they are if that fails."""
    request = [{"role": "system", "content": SHORTEN_RESULTS_PROMPT}, {"role": "user", "content": results}]
    reply = "".join(piece for kind, piece in stream_model(request, steps, [], "summary") if kind == "text")
    return reply.strip() or results


def describe_call(call: dict) -> str:
    """A tool call in a few words, like "write_file calc/convert.py" (never a file's content)."""
    name = call["function"]["name"]
    try:
        args = json.loads(call["function"]["arguments"] or "{}")
    except json.JSONDecodeError:
        return name
    shown = next((args[key] for key in ("path", "pattern", "command", "skill") if key in args), "")
    return f"{name} {shown}".strip()
