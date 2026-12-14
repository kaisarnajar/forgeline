import json
import re
import threading
from collections.abc import Generator
from concurrent.futures import Future, ThreadPoolExecutor, as_completed
from functools import partial

import httpx

from backend import agent_types, hooks, jobs, mcp_client, recall, settings, team, tool_search
from backend.tool_search import TOOL_SEARCH_SCHEMA
from backend.approvals import NEEDS_APPROVAL, Ask
from backend.doc_search import search_docs_call
from backend.model import stream_model
from backend.prompts import (
    BUDGET_TEXT,
    DENIED_TOOL_TEXT,
    EXPLORE_RULE,
    HARD_NAG_TEXT,
    JOB_STARTED_TEXT,
    SKIPPED_TOOL_TEXT,
    SOFT_NAG_TEXT,
    STALL_TEXT,
    SUBAGENT_RULES,
    TEAMMATE_RULES,
)
from backend.stop import NEVER
from backend.system_prompt import build_system_prompt
from backend.tools import (
    CHECK_BACKGROUND_SCHEMA,
    EXPLORE_TOOLS,
    SEARCH_MEMORY_SCHEMA,
    SUBAGENTS_SCHEMA,
    TEAM_SCHEMA,
    UNLOAD_SKILL_SCHEMA,
    setup_tools,
)

tools = setup_tools()
# Refilled in place on Reconnect, since other modules import them. AGENT_SCHEMAS lack the lead's tools.
AGENT_SCHEMAS: list[dict] = []
MAIN_SCHEMAS: list[dict] = []


def build_schemas() -> None:
    """The tool lists, from the registered tools: MCP tools are deferred unless "defer": false."""
    tool_search.deferred.clear()
    tool_search.deferred.update(
        {s["function"]["name"]: s for s in tools.schemas if s["function"]["name"] in mcp_client.deferred_names()}
    )
    search = [TOOL_SEARCH_SCHEMA] if tool_search.deferred else []
    always = [s for s in tools.schemas if s["function"]["name"] not in tool_search.deferred]
    AGENT_SCHEMAS[:] = always + [UNLOAD_SKILL_SCHEMA] + search
    MAIN_SCHEMAS[:] = AGENT_SCHEMAS + [SUBAGENTS_SCHEMA, TEAM_SCHEMA, CHECK_BACKGROUND_SCHEMA]


def reload_mcp() -> None:
    """Reconnect: drop every MCP server and its tools, then connect again from mcp.json."""
    mcp_client.reset()
    old = {name for name in tools.handlers if name.startswith("mcp__")}
    tools.schemas[:] = [s for s in tools.schemas if s["function"]["name"] not in old]
    for name in old:
        del tools.handlers[name]
        NEEDS_APPROVAL.discard(name)
        EXPLORE_TOOLS.discard(name)
    mcp_client.connect(tools, NEEDS_APPROVAL, EXPLORE_TOOLS)
    build_schemas()


# Before the schema lists, so MCP tools reach the lead, sub agents and teammates alike.
mcp_client.connect(tools, NEEDS_APPROVAL, EXPLORE_TOOLS)
build_schemas()
# Run by the loop itself after the reply ends: they need the chat's session or messages.
LEAD_TOOLS = {"run_subagents", "team", "check_background", "unload_skill", "tool_search"}

MAX_SUBAGENTS = 4
WEB_TOOLS = {"web_search", "fetch_url"}
URL_PATTERN = re.compile(r"https?://[^\s<>\"']+")


def agent_loop(
    messages: list[dict],
    steps: list[dict],
    schemas: list[dict] = MAIN_SCHEMAS,
    session_id: str | None = None,
    background: bool = True,
    stop: threading.Event = NEVER,
    ask: Ask | None = None,
    who: str = "",
    deferred: dict[str, dict] | None = None,
    model: str = "",
    budget: dict[str, int] | None = None,
    stall_limit: int = 0,  # refuse web calls after this many in a row found no new page; 0 = never
    memory: bool = False,  # give it search_memory
) -> Generator[dict, None, tuple[str, bool]]:
    """Call the model and run its tools until it answers; returns (answer, finished)."""
    if memory:
        schemas = schemas + [SEARCH_MEMORY_SCHEMA]
    calls, nagged = 0, False
    budget, used = budget or {}, {}  # tool -> calls allowed / calls run
    listed, fetched, fruitless = set(), set(), 0  # URLs seen in search results / fetched; web calls in a row with nothing new
    # Read per reply, so a settings change applies to the next one.
    soft_nag, hard_nag = settings.get("soft_nag"), settings.get("hard_nag")
    deferred = tool_search.deferred if deferred is None else deferred  # what tool_search may load
    if TOOL_SEARCH_SCHEMA not in schemas:
        deferred = {}  # nothing to load them with
    loaded: dict[str, dict] = {}  # deferred tools loaded so far; sent from the next request on
    allowed = {s["function"]["name"] for s in schemas} | set(deferred)

    def run_tool(name: str, arguments: str) -> str:
        nonlocal fruitless
        if name not in allowed:
            return f"Error: you don't have a tool called {name}."
        if stall_limit and name in WEB_TOOLS and fruitless >= stall_limit:
            return STALL_TEXT.format(limit=stall_limit)
        if name in budget:  # early and late tools both come here, one at a time, so a plain count works
            if used.get(name, 0) >= budget[name]:
                return BUDGET_TEXT.format(limit=budget[name], name=name)
            used[name] = used.get(name, 0) + 1
        if name in deferred:
            loaded.setdefault(name, deferred[name])  # called without searching: load it anyway
        if name == "search_memory":
            result = recall.search_memory(arguments)
        elif name == "search_docs":  # here, as only the loop knows how full the conversation is
            result = search_docs_call(arguments, messages, schemas + list(loaded.values()), steps)
        else:
            result = tools.run(name, arguments)
        if stall_limit and name in WEB_TOOLS:
            fruitless = 0 if found_new_page(name, arguments, result) else fruitless + 1
        return result

    def found_new_page(name: str, arguments: str, result: str) -> bool:
        """A fetch of a URL not fetched before, or a search with a result URL not seen before."""
        if name == "fetch_url":
            try:
                url = str(json.loads(arguments or "{}").get("url", ""))
            except (json.JSONDecodeError, AttributeError):
                return False
            new = url not in fetched
            fetched.add(url)
            return new
        urls = set(URL_PATTERN.findall(result))
        new = bool(urls - listed - fetched)
        listed.update(urls)
        return new

    def search_tools(arguments: str) -> str:
        """The tool_search tool: load the matching deferred tools."""
        try:
            query = str(json.loads(arguments or "{}")["query"])
        except (json.JSONDecodeError, KeyError, TypeError):
            return 'Error: give a query, e.g. {"query": "directory tree"}.'
        found = tool_search.search(query, deferred)
        loaded.update({name: deferred[name] for name in found})
        return tool_search.result_text(query, found, deferred)

    def needs_approval(name: str) -> bool:
        return ask is not None and name in NEEDS_APPROVAL and name in allowed

    def run_early(name: str, arguments: str) -> tuple[str, list[dict]]:
        """A tool started while the reply streams (no approval needed), with its hooks."""
        blocked, notes = hooks.pre_tool_use(name, arguments, session_id, who)
        if blocked:
            return blocked, notes
        result, more = hooks.post_tool_use(name, arguments, run_tool(name, arguments), session_id, who)
        return result, notes + more

    def run_late(name: str, arguments: str) -> Generator[dict, None, str]:
        """A tool run after the reply: PreToolUse hooks, the approval card, the tool, PostToolUse hooks."""
        blocked, notes = hooks.pre_tool_use(name, arguments, session_id, who)
        yield from ({"hook": n} for n in notes)
        if blocked:
            return blocked
        if name == "run_subagents" and SUBAGENTS_SCHEMA in schemas and session_id and background:
            result = yield from start_subagents(arguments, steps, session_id, stop, ask)
        elif name == "run_subagents" and SUBAGENTS_SCHEMA in schemas:
            result = yield from run_subagents(arguments, steps, stop, ask)
        elif name == "team" and session_id:
            result = yield from team_tool(arguments, steps, session_id, stop, ask)
        elif name == "check_background" and session_id:
            result = jobs.status(session_id)
        elif name == "unload_skill" and name in allowed:
            result = unload_skill(messages, arguments)
        elif name == "tool_search" and name in allowed:
            result = search_tools(arguments)
        elif needs_approval(name) and not ask(who, name, arguments):
            return DENIED_TOOL_TEXT  # it didn't run, so no PostToolUse
        else:
            result = run_tool(name, arguments)
        result, notes = hooks.post_tool_use(name, arguments, result, session_id, who)
        yield from ({"hook": n} for n in notes)
        return result

    while not stop.is_set():
        stopped = calls >= hard_nag  # then the model gets no tools, so it must answer and the loop ends
        room = hard_nag - calls  # one reply can ask for many tools; only this many run
        text = ""
        # Normal tools start at once on one worker (in order); lead tools and all after them wait.
        pending: list[tuple[dict, Future | None]] = []
        with ThreadPoolExecutor(1) as worker:
            tool_list = [] if stopped else schemas + list(loaded.values())
            stream = stream_model(messages, steps, tool_list, model=model, stop=stop)
            for kind, piece in stream:
                if stop.is_set():
                    stream.close()  # closes the connection, so the model stops writing too
                    for _, started in pending:
                        if started:
                            started.cancel()  # only queued tools; a running one finishes
                    return text, False
                if kind == "tool_call":
                    name, arguments = piece["function"]["name"], piece["function"]["arguments"]
                    early = (
                        not stopped
                        and len(pending) < room
                        and name not in LEAD_TOOLS
                        and not needs_approval(name)
                        and all(f for _, f in pending)
                    )
                    if early:
                        yield {"tool": {"name": name, "arguments": arguments}}
                    pending.append((piece, worker.submit(run_early, name, arguments) if early else None))
                else:
                    text += piece if kind == "text" else ""
                    yield {kind: piece}

            if not pending or stopped:
                return text, bool(text) and not stopped

            messages.append({"role": "assistant", "content": text, "tool_calls": [c for c, _ in pending]})
            for i, (call, started) in enumerate(pending):
                if stop.is_set():
                    return text, False
                name, arguments = call["function"]["name"], call["function"]["arguments"]
                if i >= room:
                    # Every call needs a result, or the API refuses the next request.
                    skipped = SKIPPED_TOOL_TEXT.format(limit=hard_nag)
                    messages.append({"role": "tool", "tool_call_id": call["id"], "content": skipped})
                    continue
                if started:
                    result, notes = started.result()
                    yield from ({"hook": n} for n in notes)
                else:
                    yield {"tool": {"name": name, "arguments": arguments}}
                    result = yield from run_late(name, arguments)
                messages.append({"role": "tool", "tool_call_id": call["id"], "content": result})
                calls += 1

        if calls >= hard_nag or (calls >= soft_nag and not nagged):
            level = "hard" if calls >= hard_nag else "soft"
            nagged = True
            yield {"nag": {"level": level, "calls": calls}}
            reminder = HARD_NAG_TEXT if level == "hard" else SOFT_NAG_TEXT
            messages.append({"role": "user", "content": reminder.format(calls=calls)})
    return "", False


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


def parse_tasks(arguments: str) -> tuple[list[str], list[str], list[dict[str, int]]] | str:
    """run_subagents' tasks, each one's agent type and its tool-call budget; or an error for the model."""
    tasks, types, budgets = [], [], []
    try:
        for task in json.loads(arguments)["tasks"][:MAX_SUBAGENTS]:
            if isinstance(task, dict):
                tasks.append(str(task["task"]))
                types.append(str(task.get("agent_type") or "general"))
                budgets.append({str(tool): int(limit) for tool, limit in (task.get("budget") or {}).items()})
            else:  # small models often send plain strings: general
                tasks.append(str(task))
                types.append("general")
                budgets.append({})
    except (json.JSONDecodeError, KeyError, TypeError, ValueError, AttributeError) as error:
        return f"Error: bad arguments for run_subagents: {error}"
    if not tasks:
        return "Error: give at least one task."
    for agent_type in types:
        if error := agent_types.unknown(agent_type):
            return error
    return tasks, types, budgets


def card_labels(tasks: list[str], types: list[str]) -> list[str]:
    """The tasks as the Sub agents card shows them, with the type unless it's general."""
    return [task if kind == "general" else f"[{kind}] {task}" for task, kind in zip(tasks, types)]


def start_subagents(
    arguments: str, steps: list[dict], session_id: str, stop: threading.Event, ask: Ask | None
) -> Generator[dict, None, str]:
    """Start a background job and return at once; the browser polls /jobs for its report."""
    parsed = parse_tasks(arguments)
    if isinstance(parsed, str):
        return parsed
    tasks, types, budgets = parsed

    def work(task: str, number: int) -> tuple[str, bool]:
        return run_subagent(task, number, steps, types[number - 1], stop, ask, budgets[number - 1])

    job = jobs.start(session_id, tasks, work)
    yield {"agents": card_labels(tasks, types), "job": job["id"]}
    return JOB_STARTED_TEXT.format(job=job["id"], count=len(tasks))


def run_subagents(
    arguments: str, steps: list[dict], stop: threading.Event, ask: Ask | None
) -> Generator[dict, None, str]:
    """Run the sub agents in parallel and wait (inside a plan, where the next step needs them)."""
    parsed = parse_tasks(arguments)
    if isinstance(parsed, str):
        return parsed
    tasks, types, budgets = parsed
    results = yield from run_cards(tasks, types, budgets, steps, stop, ask)
    return "\n\n".join(
        f"Sub agent {i + 1} ({task}):\n{result or 'Not finished.'}"
        for i, (task, (result, _)) in enumerate(zip(tasks, results))
    )


def run_cards(
    tasks: list[str], types: list[str], budgets: list[dict[str, int]], steps: list[dict],
    stop: threading.Event, ask: Ask | None, labels: list[str] | None = None, stall_limit: int = 0,
) -> Generator[dict, None, list[tuple[str, bool]]]:
    """Run sub agents in parallel and wait, updating the Sub agents card; returns each one's (answer, finished)."""
    yield {"agents": labels or card_labels(tasks, types)}
    results = [("", False)] * len(tasks)
    with ThreadPoolExecutor(len(tasks)) as pool:
        jobs = {pool.submit(run_subagent, task, i + 1, steps, types[i], stop, ask, budgets[i], stall_limit): i
            for i, task in enumerate(tasks)}
        for i in jobs.values():
            yield {"agent": {"index": i, "status": "running"}}
        for job in as_completed(jobs):
            i = jobs[job]
            results[i] = job.result()
            yield {"agent": {"index": i, "status": "done" if results[i][1] else "failed"}}
    return results


def agent_setup(agent_type: str) -> tuple[list[dict], dict[str, dict], str, str]:
    """A sub agent's or teammate's tools, deferred tools, extra rules and model, by its type."""
    if agent_type == "explore":  # read-only tools only, and only read-only deferred tools to search for
        deferred = {name: s for name, s in tool_search.deferred.items() if name in EXPLORE_TOOLS}
        keep = EXPLORE_TOOLS | ({"tool_search"} if deferred else set())
        return [s for s in AGENT_SCHEMAS if s["function"]["name"] in keep], deferred, EXPLORE_RULE, ""
    custom = agent_types.find().get(agent_type)
    if custom is None:  # general, or a type whose file was removed meanwhile
        return AGENT_SCHEMAS, tool_search.deferred, "", ""
    if custom["tools"] is None:
        return AGENT_SCHEMAS, tool_search.deferred, custom["instructions"], custom["model"]
    # Listed tools are sent from the start, MCP ones too, so it needn't search for them.
    available = {s["function"]["name"]: s for s in AGENT_SCHEMAS + list(tool_search.deferred.values())}
    schemas = [available[name] for name in custom["tools"] if name in available]
    return schemas, {}, custom["instructions"], custom["model"]


def run_subagent(
    task: str,
    number: int,
    steps: list[dict],
    agent_type: str = "general",
    stop: threading.Event = NEVER,
    ask: Ask | None = None,
    budget: dict[str, int] | None = None,
    stall_limit: int = 0,
) -> tuple[str, bool]:
    schemas, deferred, rules, model = agent_setup(agent_type)
    messages = [
        {"role": "system", "content": build_system_prompt()},
        {"role": "user", "content": f"{task}\n\n{SUBAGENT_RULES} {rules}".strip()},
    ]
    limits = agent_types.budget_for(agent_type, budget)
    return run_quietly(
        messages, steps, schemas, number, f"Sub agent {number}", stop, ask, deferred, model, limits, stall_limit
    )


def run_quietly(
    messages: list[dict], steps: list[dict], schemas: list[dict], label: int | str, who: str,
    stop: threading.Event, ask: Ask | None, deferred: dict[str, dict] | None = None, model: str = "",
    budget: dict[str, int] | None = None, stall_limit: int = 0,
) -> tuple[str, bool]:
    """A sub agent's or teammate's loop, run to the end without its events; Inspect labels its calls."""
    own: list[dict] = []  # its own list, since they run in parallel
    loop = agent_loop(
        messages, own, schemas, stop=stop, ask=ask, who=who, deferred=deferred, model=model, budget=budget,
        stall_limit=stall_limit,
    )
    try:
        return run_to_end(loop)
    except httpx.HTTPError as error:  # e.g. a type's model that isn't available
        return f"Model request failed: {error}", False
    finally:
        for step in own:
            step["subagent"] = label
        steps.extend(own)


def team_tool(
    arguments: str, steps: list[dict], session_id: str, stop: threading.Event, ask: Ask | None
) -> Generator[dict, None, str]:
    try:
        args = json.loads(arguments or "{}")
        tasks = args.get("tasks") or []
        tasks = [str(task) for task in ([tasks] if isinstance(tasks, str) else tasks)]
    except (json.JSONDecodeError, AttributeError, TypeError) as error:
        return f"Error: bad arguments for team: {error}"
    crew = team.get(session_id)
    action = args.get("action")
    if action == "hire":
        member, role = str(args.get("teammate", "")).strip(), str(args.get("role", "")).strip()
        agent_type = str(args.get("agent_type") or "general")
        if error := agent_types.unknown(agent_type):
            return error
        rules = f"{TEAMMATE_RULES.format(name=member, role=role)} {agent_setup(agent_type)[2]}".strip()
        system = {"role": "system", "content": f"{build_system_prompt()}\n\n{rules}"}
        return crew.hire(member, role, [system], agent_type)
    if action == "status":
        return crew.status()
    if action != "run":
        return "Error: action must be hire, run or status."
    problem = crew.cannot_run(tasks)
    if problem:
        return problem

    reports = []
    for report in crew.run(tasks, steps, partial(run_teammate, stop=stop, ask=ask)):
        yield {"report": team.report_line(report)}
        result = "done" if report["ok"] else "not finished"
        reports.append(f"[{report['name']}] {report['task']}\n{result}: {report['text']}")
    missing = len(tasks) - len(reports)
    if missing:
        reports.append(f"{missing} tasks were not reported in time.")
    return "\n\n".join(reports)


def run_teammate(
    messages: list[dict], steps: list[dict], name: str, agent_type: str,
    stop: threading.Event = NEVER, ask: Ask | None = None,
) -> tuple[str, bool]:
    """One teammate task, run quietly: only its report reaches the lead."""
    schemas, deferred, _, model = agent_setup(agent_type)  # its rules went into its history at hire
    limits = agent_types.budget_for(agent_type)  # per task, from its type
    return run_quietly(messages, steps, schemas, name, name, stop, ask, deferred, model, limits)
