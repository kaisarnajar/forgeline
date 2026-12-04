"""Plan and execute: split a request into steps, run them one after another, then report."""

import json
import re
import threading
from collections.abc import Generator

from backend.agent import agent_loop
from backend.model import stream_model
from backend.prompts import NO_PLAN_RULE, PLAN_PROMPT, REPORT_PROMPT, STEP_RULES

MAX_TASKS = 6
PLAN_LINE = re.compile(r"\s*\d+[.)]\s+(.+)")  # "1. Do this" or "1) Do this"


def plan_and_execute(
    messages: list[dict], steps: list[dict], forced: bool, session_id: str, stop: threading.Event
) -> Generator[dict, None, None]:
    """Answer the request: plan it and run each step, or, if no plan is needed, just answer it.

    Without /plan (forced=False) the planner decides: small requests get no plan. Sub agents
    run in the background when there's no plan; inside a plan the steps wait for them.
    """
    tasks = make_plan(messages, steps, forced)
    if not tasks:
        yield from agent_loop(messages, steps, session_id=session_id, stop=stop)
        return
    yield {"plan": tasks}

    plan = "\n".join(f"{n}. {task}" for n, task in enumerate(tasks, start=1))
    request, history = messages[-1]["content"], messages[:-1]
    done: list[str] = []  # written by us, not the model: what each step did and which tools it used

    # Each step gets a fresh conversation: earlier steps go in as "Done so far", not as assistant
    # replies, because the model copied those ("I created X") instead of calling tools.
    for i, task in enumerate(tasks):
        if stop.is_set():
            return
        progress = "\n".join(done) or "Nothing yet."
        instructions = (
            f"{request}\n\nWe're doing this in steps:\n{plan}\n\nDone so far:\n{progress}\n\n"
            f"Do only step {i + 1} now: {task}\n{STEP_RULES}"
        )
        conversation = history + [{"role": "user", "content": instructions}]

        yield {"section": f"Step {i + 1} of {len(tasks)}: {task}"}
        yield {"task": {"index": i, "status": "running"}}
        # The chat's team carries over between steps; sub agents wait, since later steps need them.
        result, finished = yield from agent_loop(
            conversation, steps, session_id=session_id, background=False, stop=stop
        )
        yield {"task": {"index": i, "status": "done" if finished else "failed"}}

        used = [describe_call(call) for m in conversation for call in m.get("tool_calls", [])]
        status = "" if finished else "(failed, not finished) "
        done.append(f"{i + 1}. {status}{result or 'Not finished.'} (tools used: {', '.join(used) or 'none'})")

    if stop.is_set():
        return
    progress = "\n".join(done)
    report = f"{request}\n\nWe did this in steps. What each step did:\n{progress}\n\n{REPORT_PROMPT}"
    yield {"section": "Summary"}
    yield from agent_loop(history + [{"role": "user", "content": report}], steps, stop=stop)


def make_plan(messages: list[dict], steps: list[dict], forced: bool) -> list[str]:
    """Ask the model to split the request into steps; [] if it needs no plan."""
    prompt = PLAN_PROMPT if forced else PLAN_PROMPT + NO_PLAN_RULE
    request = [{"role": "system", "content": prompt}, *messages[1:]]  # no tools: just the plan
    reply = "".join(piece for kind, piece in stream_model(request, steps, [], "plan") if kind == "text")
    # Keep only the numbered lines; "NO PLAN" (or anything else) gives [].
    tasks = [match.group(1).strip() for line in reply.splitlines() if (match := PLAN_LINE.match(line))]
    return tasks[:MAX_TASKS]


def describe_call(call: dict) -> str:
    """A tool call in a few words, like "write_file calc/convert.py" (never a file's content)."""
    name = call["function"]["name"]
    try:
        args = json.loads(call["function"]["arguments"] or "{}")
    except json.JSONDecodeError:
        return name
    shown = next((args[key] for key in ("path", "pattern", "command", "skill") if key in args), "")
    return f"{name} {shown}".strip()
