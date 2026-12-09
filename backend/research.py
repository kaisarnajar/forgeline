"""Deep research: clarify, write a brief and a JSON plan, run researchers in parallel, then write a cited report."""

import json
import re
import threading
from collections.abc import Generator
from datetime import datetime
from pathlib import Path

from backend import web
from backend.agent import card_labels, run_cards
from backend.approvals import Ask
from backend.compaction import describe_message
from backend.model import ask_model, stream_model
from backend.prompts import (
    BRIEF_PROMPT,
    CLARIFY_PROMPT,
    CLARIFY_TEXT,
    NO_FINDINGS_TEXT,
    RESEARCH_PLAN_PROMPT,
    RESEARCH_PLAN_RETRY,
    RESEARCH_REPORT_PROMPT,
    RESEARCHER_TASK,
)
from backend.workspace import safe_path

MAX_SUBTASKS = 4  # the sub agent limit
MAX_SEARCHES, MAX_FETCHES = 5, 7  # per researcher, as in the lecture
RECENT = 6  # messages: enough for a question and the answers to its clarifying questions
NOTES_FOLDER = "research"  # in the workspace, so the agent can read past research


def run(
    messages: list[dict], steps: list[dict], stop: threading.Event, ask: Ask | None
) -> Generator[dict, None, None]:
    """A /research run, yielding the usual chat events; its notes go to workspace/research/<date>-<slug>/."""
    conversation = "\n\n".join(describe_message(m) for m in messages[1:][-RECENT:])
    questions = clarify(conversation, steps)
    if questions:
        yield {"text": CLARIFY_TEXT.format(questions="\n".join(f"- {q}" for q in questions))}
        return

    yield {"section": "Planning the research"}
    brief = ask_model(BRIEF_PROMPT, conversation, steps, "brief", main=True)
    plan = make_plan(brief, steps)
    try:
        folder = notes_folder(messages[-1]["content"])
    except ValueError as error:  # research/ is a symlink pointing outside the workspace
        yield {"error": f"Can't save the research notes: {error}"}
        return
    (folder / "brief.md").write_text(brief + "\n")
    (folder / "plan.json").write_text(json.dumps(plan, indent=2) + "\n")
    if stop.is_set():
        return

    yield {"section": "Researching"}
    subtasks = plan["subtasks"]
    tasks = [
        RESEARCHER_TASK.format(
            brief=brief, objective=s["objective"], queries="; ".join(s["queries"]) or "your choice",
            deliverable=s["deliverable"],
        )
        for s in subtasks
    ]
    budgets = [{"web_search": s["budget"]["searches"], "fetch_url": s["budget"]["fetches"]} for s in subtasks]
    types = ["researcher"] * len(tasks)
    labels = card_labels([s["objective"] for s in subtasks], types)
    results = yield from run_cards(tasks, types, budgets, steps, stop, ask, labels)
    if stop.is_set():
        return

    findings, open_questions = [], []
    for n, (reply, _) in enumerate(results, 1):
        kept, data = usable_findings(reply)
        findings += kept
        open_questions += [str(q) for q in data.get("open_questions") or []]
        saved = {"kept": kept, "dropped": len(data.get("findings") or []) - len(kept), "reply": data or reply}
        (folder / "findings" / f"{n}.json").write_text(json.dumps(saved, indent=2) + "\n")
    if not findings:
        (folder / "report.md").write_text(NO_FINDINGS_TEXT + "\n")
        yield {"text": NO_FINDINGS_TEXT}
        return
    sources = save_sources(findings, folder)

    yield {"section": "Report"}
    report = ""
    request = [
        {"role": "system", "content": RESEARCH_REPORT_PROMPT},
        {"role": "user", "content": report_input(brief, findings, sources, open_questions)},
    ]
    for kind, piece in stream_model(request, steps, [], "report"):
        if kind == "text":
            report += piece
        if kind in ("text", "reasoning", "usage"):
            yield {kind: piece}
    sources_list = "\n\n## Sources\n\n" + "\n".join(f"{n}. {url}" for n, url in enumerate(sources, 1))
    yield {"text": sources_list}
    (folder / "report.md").write_text(report.strip() + sources_list + "\n")
    yield {"text": f"\n\n*Saved to `{folder.relative_to(folder.parent.parent).as_posix()}/report.md`.*"}


def clarify(conversation: str, steps: list[dict]) -> list[str]:
    """The questions to ask first if the request is too vague to research; [] if it's clear."""
    reply = parse_json(ask_model(CLARIFY_PROMPT, conversation, steps, "clarify")) or {}
    questions = reply.get("questions") if reply.get("clear") is False else None
    return [str(q) for q in questions][:3] if isinstance(questions, list) else []  # no usable answer: go ahead


def make_plan(brief: str, steps: list[dict]) -> dict:
    """A checked plan: one retry if it's broken, then the whole brief as one subtask."""
    reply = ask_model(RESEARCH_PLAN_PROMPT, brief, steps, "research_plan", main=True)
    plan = check_plan(parse_json(reply))
    if isinstance(plan, str):
        retry = RESEARCH_PLAN_RETRY.format(brief=brief, problem=plan)
        plan = check_plan(parse_json(ask_model(RESEARCH_PLAN_PROMPT, retry, steps, "research_plan", main=True)))
    if isinstance(plan, str):
        whole = {
            "objective": "Answer the whole research brief", "queries": [],
            "deliverable": "Cited facts that answer the brief",
            "budget": {"searches": MAX_SEARCHES, "fetches": MAX_FETCHES},
        }
        return {"subtasks": [whole], "sufficiency": "The brief is answered with cited facts."}
    return plan


def check_plan(data) -> dict | str:
    """The plan with every field present and budgets capped, or what's wrong with it."""
    if not isinstance(data, dict) or not isinstance(data.get("subtasks"), list):
        return "it must be a JSON object with a subtasks list"
    if not 1 <= len(data["subtasks"]) <= MAX_SUBTASKS:
        return f"it must have 1 to {MAX_SUBTASKS} subtasks"
    subtasks = []
    for item in data["subtasks"]:
        if not isinstance(item, dict) or not all(str(item.get(k) or "").strip() for k in ("objective", "deliverable")):
            return "every subtask needs an objective and a deliverable"
        if not isinstance(item.get("queries"), list) or not item["queries"]:
            return "every subtask needs 1 to 3 starting queries"
        budget = item.get("budget") if isinstance(item.get("budget"), dict) else {}
        subtasks.append({
            "objective": str(item["objective"]).strip(),
            "queries": [str(q) for q in item["queries"]][:3],
            "deliverable": str(item["deliverable"]).strip(),
            "budget": {
                "searches": cap(budget.get("searches"), MAX_SEARCHES),
                "fetches": cap(budget.get("fetches"), MAX_FETCHES),
            },
        })
    return {"subtasks": subtasks, "sufficiency": str(data.get("sufficiency") or "")}


def cap(value, most: int) -> int:
    """A budget number from the model, at most `most`; the full `most` if it's missing or not a number."""
    return min(value, most) if isinstance(value, int) and value > 0 else most


def parse_json(text: str) -> dict | None:
    """The JSON object in a model's reply (it may wrap it in a code fence or a sentence), or None."""
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end < start:
        return None
    try:
        data = json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def usable_findings(reply: str) -> tuple[list[dict], dict]:
    """A researcher's findings whose page it really fetched (it's in the page cache), and its parsed reply."""
    data = parse_json(reply) or {}
    kept = []
    for item in data.get("findings") or []:
        if not isinstance(item, dict) or not item.get("claim") or not item.get("url"):
            continue
        if web.cached_page(str(item["url"])) is None:
            continue  # fetch before you cite: a page it never read can't be a source
        kept.append({"claim": str(item["claim"]), "quote": str(item.get("quote") or ""), "url": str(item["url"])})
    return kept, data


def save_sources(findings: list[dict], folder: Path) -> list[str]:
    """Number each cited page once and save its text to sources/<n>.txt; returns the URLs in order."""
    sources = list(dict.fromkeys(f["url"] for f in findings))
    for n, url in enumerate(sources, 1):
        page = web.cached_page(url) or {"text": "", "fetched": 0}
        fetched = datetime.fromtimestamp(page["fetched"]).isoformat(timespec="seconds")
        (folder / "sources" / f"{n}.txt").write_text(f"{url}\nFetched {fetched}\n\n{page['text']}\n")
    return sources


def report_input(brief: str, findings: list[dict], sources: list[str], open_questions: list[str]) -> str:
    numbers = {url: n for n, url in enumerate(sources, 1)}
    facts = "\n".join(f'- {f["claim"]} (quote: "{f["quote"]}") [{numbers[f["url"]]}]' for f in findings)
    listed = "\n".join(f"[{n}] {url}" for n, url in enumerate(sources, 1))
    questions = "\n".join(f"- {q}" for q in open_questions) or "- none"
    return f"Research brief:\n{brief}\n\nSources:\n{listed}\n\nFindings:\n{facts}\n\nOpen questions:\n{questions}"


def notes_folder(question: str) -> Path:
    """A new workspace/research/<date>-<slug>/ folder; research/ keeps itself out of git."""
    root = safe_path(NOTES_FOLDER)
    root.mkdir(exist_ok=True)
    if not (root / ".gitignore").exists():
        (root / ".gitignore").write_text("*\n")
    slug = "-".join(re.findall(r"[a-z0-9]+", question.lower())[:6])[:50] or "research"
    base = f"{datetime.now():%Y-%m-%d}-{slug}"
    folder, n = root / base, 2
    while folder.exists():
        folder, n = root / f"{base}-{n}", n + 1
    (folder / "findings").mkdir(parents=True)
    (folder / "sources").mkdir()
    return folder
