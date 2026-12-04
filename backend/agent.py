"""The agent loop (call the model, run the tools it asks for, repeat) and sub agents."""

import json
import threading
from collections.abc import Generator
from concurrent.futures import Future, ThreadPoolExecutor, as_completed
from functools import partial

import httpx

from backend import jobs, team
from backend.model import stream_model
from backend.prompts import (
    EXPLORE_RULE,
    HARD_NAG_TEXT,
    JOB_STARTED_TEXT,
    SOFT_NAG_TEXT,
    SUBAGENT_RULES,
    TEAMMATE_RULES,
    build_system_prompt,
)
from backend.stop import NEVER
from backend.tools import (
    CHECK_BACKGROUND_SCHEMA,
    EXPLORE_TOOLS,
    SUBAGENTS_SCHEMA,
    TEAM_SCHEMA,
    UNLOAD_SKILL_SCHEMA,
    setup_tools,
)

tools = setup_tools()
# The main agent also gets run_subagents, team and check_background; sub agents and teammates
# only get the normal tools, so they can't nest or talk to each other.
# Every agent's tools: the registry's, plus unload_skill (the loop runs it: it edits the messages).
AGENT_SCHEMAS = tools.schemas + [UNLOAD_SKILL_SCHEMA]
MAIN_SCHEMAS = AGENT_SCHEMAS + [SUBAGENTS_SCHEMA, TEAM_SCHEMA, CHECK_BACKGROUND_SCHEMA]
# Tools the agent loop runs itself, after the reply ends (they need the chat's session or messages).
LEAD_TOOLS = {"run_subagents", "team", "check_background", "unload_skill"}

# Nags for a loop stuck in tool calls: a soft reminder, then a hard stop. After the hard one the
# model gets no tools, so it must answer, and the loop always ends.
SOFT_NAG = 8  # tool calls
HARD_NAG = 16

MAX_SUBAGENTS = 4


def agent_loop(
    messages: list[dict],
    steps: list[dict],
    schemas: list[dict] = MAIN_SCHEMAS,
    session_id: str | None = None,
    background: bool = True,
    stop: threading.Event = NEVER,
) -> Generator[dict, None, tuple[str, bool]]:
    """Call the model and run the tools it asks for until it answers.

    Yields events for the browser as it goes. Returns (answer, finished): finished is False
    if the answer is empty or the model was stopped by the hard nag. The session_id (the
    chat's) gives the main agent its team; with it, run_subagents also starts a background job
    instead of waiting for the sub agents, unless background is False (inside a plan).
    Once `stop` is set (the user pressed Stop), it ends the model's reply and starts no more tools.
    """
    calls, nagged = 0, False  # tool calls so far, and whether the soft nag was sent
    allowed = {s["function"]["name"] for s in schemas}

    def run_tool(name: str, arguments: str) -> str:
        # Only the tools this agent was given, e.g. no write_file for an explore sub agent.
        return tools.run(name, arguments) if name in allowed else f"Error: you don't have a tool called {name}."

    while not stop.is_set():
        stopped = calls >= HARD_NAG  # after the hard nag: no tools, so the model must answer
        text = ""
        # Each tool call as it streams in, with its result-to-be. Normal tools start at once on
        # one worker (so they still run one at a time, in order); the lead's tools wait for the
        # reply to end, and so does every call after them, to keep the order.
        pending: list[tuple[dict, Future | None]] = []
        with ThreadPoolExecutor(1) as worker:
            stream = stream_model(messages, steps, [] if stopped else schemas)
            for kind, piece in stream:
                if stop.is_set():
                    stream.close()  # closes the connection, so the model stops writing too
                    for _, started in pending:
                        if started:
                            started.cancel()  # tools still waiting their turn; a running one finishes
                    return text, False
                if kind == "tool_call":
                    name, arguments = piece["function"]["name"], piece["function"]["arguments"]
                    early = not stopped and name not in LEAD_TOOLS and all(f for _, f in pending)
                    if early:
                        yield {"tool": {"name": name, "arguments": arguments}}
                    pending.append((piece, worker.submit(run_tool, name, arguments) if early else None))
                else:
                    text += piece if kind == "text" else ""
                    yield {kind: piece}

            if not pending or stopped:
                return text, bool(text) and not stopped

            messages.append({"role": "assistant", "content": text, "tool_calls": [c for c, _ in pending]})
            for call, started in pending:
                if stop.is_set():
                    return text, False
                name, arguments = call["function"]["name"], call["function"]["arguments"]
                if started:
                    result = started.result()
                else:
                    yield {"tool": {"name": name, "arguments": arguments}}
                    if name == "run_subagents" and SUBAGENTS_SCHEMA in schemas and session_id and background:
                        result = yield from start_subagents(arguments, steps, session_id, stop)
                    elif name == "run_subagents" and SUBAGENTS_SCHEMA in schemas:
                        result = yield from run_subagents(arguments, steps, stop)
                    elif name == "team" and session_id:
                        result = yield from team_tool(arguments, steps, session_id, stop)
                    elif name == "check_background" and session_id:
                        result = jobs.status(session_id)
                    elif name == "unload_skill" and name in allowed:
                        result = unload_skill(messages, arguments)
                    else:
                        result = run_tool(name, arguments)
                messages.append({"role": "tool", "tool_call_id": call["id"], "content": result})
                calls += 1

        if calls >= HARD_NAG or (calls >= SOFT_NAG and not nagged):
            level = "hard" if calls >= HARD_NAG else "soft"
            nagged = True
            yield {"nag": {"level": level, "calls": calls}}
            reminder = HARD_NAG_TEXT if level == "hard" else SOFT_NAG_TEXT
            messages.append({"role": "user", "content": reminder.format(calls=calls)})
    return "", False  # stopped before the model was called again


def unload_skill(messages: list[dict], arguments: str) -> str:
    """The unload_skill tool: replace what load_skill returned for that skill with a short note."""
    try:
        skill = str(json.loads(arguments or "{}")["skill"])
    except (json.JSONDecodeError, KeyError, TypeError):
        return "Error: give the skill to unload, e.g. {\"skill\": \"code-review\"}."
    note = f"(The {skill} skill was unloaded. Load it again if you need it.)"
    unloaded = 0
    for i, message in enumerate(messages):
        # An assistant message's tool calls are followed by their results, in the same order.
        for j, call in enumerate(message.get("tool_calls") or []):
            result = messages[i + 1 + j] if i + 1 + j < len(messages) else {}
            if call["function"]["name"] == "load_skill" and result.get("role") == "tool":
                try:
                    loaded = json.loads(call["function"]["arguments"] or "{}").get("skill")
                except json.JSONDecodeError:
                    continue
                if loaded == skill and result["content"] != note and not result["content"].startswith("Error"):
                    result["content"] = note
                    unloaded += 1
    if not unloaded:
        return f"Error: the {skill} skill isn't loaded."
    return f"Unloaded the {skill} skill."


def run_to_end(loop: Generator):
    """Run a generator to the end, ignoring what it yields; returns what it returns."""
    while True:
        try:
            next(loop)
        except StopIteration as end:
            return end.value


def parse_tasks(arguments: str) -> tuple[list[str], bool] | str:
    """run_subagents' tasks and whether they're explore (read-only), or an error for the model."""
    try:
        args = json.loads(arguments)
        tasks = [str(task) for task in args["tasks"]][:MAX_SUBAGENTS]
    except (json.JSONDecodeError, KeyError, TypeError) as error:
        return f"Error: bad arguments for run_subagents: {error}"
    return (tasks, args.get("agent_type") == "explore") if tasks else "Error: give at least one task."


def start_subagents(
    arguments: str, steps: list[dict], session_id: str, stop: threading.Event
) -> Generator[dict, None, str]:
    """The run_subagents tool in the background: start a job and return at once.

    The browser follows the job at /jobs and sends its report back when it's done.
    """
    parsed = parse_tasks(arguments)
    if isinstance(parsed, str):
        return parsed
    tasks, explore = parsed
    job = jobs.start(session_id, tasks, lambda task, number: run_subagent(task, number, steps, explore, stop))
    yield {"agents": tasks, "job": job["id"]}
    return JOB_STARTED_TEXT.format(job=job["id"], count=len(tasks))


def run_subagents(arguments: str, steps: list[dict], stop: threading.Event) -> Generator[dict, None, str]:
    """The run_subagents tool, waiting: run each task in parallel in its own sub agent.

    Used inside a plan, where the next step needs the results. Yields events for the
    browser's Sub agents card; returns all their answers as one text.
    """
    parsed = parse_tasks(arguments)
    if isinstance(parsed, str):
        return parsed
    tasks, explore = parsed

    yield {"agents": tasks}
    results = [""] * len(tasks)
    with ThreadPoolExecutor(len(tasks)) as pool:
        jobs = {pool.submit(run_subagent, task, i + 1, steps, explore, stop): i for i, task in enumerate(tasks)}
        for i in jobs.values():
            yield {"agent": {"index": i, "status": "running"}}
        for job in as_completed(jobs):  # in the order they finish
            i = jobs[job]
            results[i], finished = job.result()
            yield {"agent": {"index": i, "status": "done" if finished else "failed"}}

    return "\n\n".join(
        f"Sub agent {i + 1} ({task}):\n{result or 'Not finished.'}"
        for i, (task, result) in enumerate(zip(tasks, results))
    )


def run_subagent(
    task: str, number: int, steps: list[dict], explore: bool = False, stop: threading.Event = NEVER
) -> tuple[str, bool]:
    """One sub agent: a fresh conversation with just its task. Returns (answer, finished).

    An explore sub agent only gets the read-only tools.
    """
    schemas = [s for s in AGENT_SCHEMAS if s["function"]["name"] in EXPLORE_TOOLS] if explore else AGENT_SCHEMAS
    rules = f"{SUBAGENT_RULES} {EXPLORE_RULE}" if explore else SUBAGENT_RULES
    messages = [
        {"role": "system", "content": build_system_prompt()},
        {"role": "user", "content": f"{task}\n\n{rules}"},
    ]
    # Its own list, since sub agents run in parallel; added to the turn's steps when it ends.
    own: list[dict] = []
    try:
        return run_to_end(agent_loop(messages, own, schemas, stop=stop))
    except httpx.HTTPError:
        return "", False
    finally:
        for step in own:
            step["subagent"] = number
        steps.extend(own)


def team_tool(arguments: str, steps: list[dict], session_id: str, stop: threading.Event) -> Generator[dict, None, str]:
    """The lead's team tool (see team.py): hire a teammate, run a list of tasks, or get the status.

    run yields each report for the chat as it comes in, then returns them all to the lead.
    """
    try:
        args = json.loads(arguments or "{}")
        tasks = args.get("tasks") or []
        tasks = [str(task) for task in ([tasks] if isinstance(tasks, str) else tasks)]
    except (json.JSONDecodeError, AttributeError, TypeError) as error:
        return f"Error: bad arguments for team: {error}"
    crew = team.teams.setdefault(session_id, team.Team())
    action = args.get("action")
    if action == "hire":
        member, role = str(args.get("teammate", "")).strip(), str(args.get("role", "")).strip()
        rules = TEAMMATE_RULES.format(name=member, role=role)
        return crew.hire(member, role, [{"role": "system", "content": f"{build_system_prompt()}\n\n{rules}"}])
    if action == "status":
        return crew.status()
    if action != "run":
        return "Error: action must be hire, run or status."
    problem = crew.cannot_run(tasks)
    if problem:
        return problem

    reports = []
    for report in crew.run(tasks, steps, partial(run_teammate, stop=stop)):
        yield {"report": team.report_line(report)}
        result = "done" if report["ok"] else "not finished"
        reports.append(f"[{report['name']}] {report['task']}\n{result}: {report['text']}")
    missing = len(tasks) - len(reports)
    if missing:
        reports.append(f"{missing} tasks were not reported in time.")
    return "\n\n".join(reports)


def run_teammate(messages: list[dict], steps: list[dict], name: str, stop: threading.Event = NEVER) -> tuple[str, bool]:
    """One task for a teammate, on its own thread: its agent loop, run quietly (its
    events go nowhere; only the report reaches the lead). Returns (answer, finished)."""
    own: list[dict] = []  # its calls, added to the turn that assigned the work when it ends
    try:
        return run_to_end(agent_loop(messages, own, AGENT_SCHEMAS, stop=stop))
    except httpx.HTTPError:
        return "", False
    finally:
        for step in own:
            step["subagent"] = name  # Inspect labels the calls with its name
        steps.extend(own)
