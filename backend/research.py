"""Deep research: clarify, write a brief and a JSON plan, run researchers in parallel, then write and check a cited report."""

import json
import re
import threading
import time
from collections.abc import Generator
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import httpx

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
    REPAIR_PROMPT,
    RESEARCH_PLAN_PROMPT,
    RESEARCH_PLAN_RETRY,
    RESEARCH_REPORT_PROMPT,
    RESEARCHER_TASK,
    SUFFICIENCY_PROMPT,
    TIME_UP_TEXT,
    UNSUPPORTED_TEXT,
    VERIFY_PROMPT,
)
from backend.workspace import safe_path

MAX_SUBTASKS = 4  # the sub agent limit
MAX_SEARCHES, MAX_FETCHES = 5, 7  # per researcher, as in the lecture
RECENT = 6  # messages: enough for a question and the answers to its clarifying questions
NOTES_FOLDER = "research"  # in the workspace, so the agent can read past research
MAX_CHECKS = 20  # cited sentences checked per report
CHECKS_AT_ONCE = 5
AROUND_QUOTE = 1500  # characters of the page kept on each side of a researcher's quote
MAX_EXCERPT = 8000  # characters per cited page sent to the checker
CITATION = re.compile(r"\[(\d+)\]")
RESEARCH_MINUTES = 6  # from the start; leaves time to write and check the report within the 10-minute proxy timeout
STALL_LIMIT = 2  # web calls in a row that find no new page before a researcher must stop


def run(
    messages: list[dict], steps: list[dict], stop: threading.Event, ask: Ask | None
) -> Generator[dict, None, None]:
    """A /research run, yielding the usual chat events; its notes go to workspace/research/<date>-<slug>/."""
    started, first_step = time.monotonic(), len(steps)
    cutoff = cutoff_event(stop, RESEARCH_MINUTES * 60)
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
    results = yield from research(brief, plan["subtasks"], steps, cutoff, ask)
    if stop.is_set():
        return
    findings, open_questions = collect_findings(results, folder)
    extra = None if cutoff.is_set() else next_subtask(brief, plan["sufficiency"], findings, open_questions, folder, steps)
    if extra:
        yield {"section": "Researching more"}
        results += yield from research(brief, [extra], steps, cutoff, ask)
        if stop.is_set():
            return
        findings, open_questions = collect_findings(results, folder)
    if cutoff.is_set():
        yield {"text": TIME_UP_TEXT.format(minutes=RESEARCH_MINUTES)}
    if not findings:
        (folder / "report.md").write_text(NO_FINDINGS_TEXT + "\n")
        yield {"text": NO_FINDINGS_TEXT}
        return
    sources = save_sources(findings, folder)

    yield {"section": "Report"}
    report = yield from write_report(brief, findings, sources, open_questions, steps)
    sources_list = "\n\n## Sources\n\n" + "\n".join(f"{n}. {url}" for n, url in enumerate(sources, 1))
    yield {"text": sources_list}
    (folder / "draft.md").write_text(report.strip() + sources_list + "\n")
    if not stop.is_set():
        report = yield from check_report(report, findings, sources, folder, steps, sources_list)
    summary = run_summary(steps[first_step:], started)
    yield {"text": f"\n\n{summary}"}
    (folder / "report.md").write_text(report.strip() + sources_list + f"\n\n{summary}\n")
    yield {"text": f"\n\n*Saved to `{folder.relative_to(folder.parent.parent).as_posix()}/report.md`.*"}


def cutoff_event(stop: threading.Event, seconds: int) -> threading.Event:
    """An event set when the user stops the run or its time for searching is up."""
    cutoff = threading.Event()

    def wait() -> None:
        stop.wait(seconds)
        cutoff.set()

    threading.Thread(target=wait, daemon=True).start()
    return cutoff


def research(
    brief: str, subtasks: list[dict], steps: list[dict], stop: threading.Event, ask: Ask | None
) -> Generator[dict, None, list[tuple[str, bool]]]:
    """One researcher per subtask, in parallel, each with its budget; returns their replies."""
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
    return (yield from run_cards(tasks, types, budgets, steps, stop, ask, labels, STALL_LIMIT))


def collect_findings(results: list[tuple[str, bool]], folder: Path) -> tuple[list[dict], list[str]]:
    """The usable findings and open questions from all researchers; each reply is saved to findings/<n>.json."""
    findings, open_questions = [], []
    for n, (reply, _) in enumerate(results, 1):
        kept, data = usable_findings(reply)
        findings += kept
        open_questions += [str(q) for q in data.get("open_questions") or []]
        saved = {"kept": kept, "dropped": len(data.get("findings") or []) - len(kept), "reply": data or reply}
        (folder / "findings" / f"{n}.json").write_text(json.dumps(saved, indent=2) + "\n")
    return findings, open_questions


def next_subtask(
    brief: str, sufficiency: str, findings: list[dict], open_questions: list[str], folder: Path, steps: list[dict]
) -> dict | None:
    """One more subtask if the findings don't answer the brief yet, checked like the plan; None if they're enough."""
    claims = "\n".join(f"- {f['claim']}" for f in findings) or "- none"
    questions = "\n".join(f"- {q}" for q in open_questions) or "- none"
    done = sufficiency or "The brief is answered with cited facts."
    text = f"Research brief:\n{brief}\n\nDone looks like:\n{done}\n\nFindings:\n{claims}\n\nOpen questions:\n{questions}"
    reply = parse_json(ask_model(SUFFICIENCY_PROMPT, text, steps, "sufficiency", main=True)) or {}
    plan = check_plan({"subtasks": [reply.get("subtask")]}) if reply.get("done") is False else None
    subtask = plan["subtasks"][0] if isinstance(plan, dict) else None  # a broken reply means enough
    (folder / "sufficiency.json").write_text(json.dumps({"reply": reply, "subtask": subtask}, indent=2) + "\n")
    return subtask


def write_report(
    brief: str, findings: list[dict], sources: list[str], open_questions: list[str], steps: list[dict]
) -> Generator[dict, None, str]:
    """Stream the draft report to the chat; returns its text."""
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
    return report


def check_report(
    report: str, findings: list[dict], sources: list[str], folder: Path, steps: list[dict], sources_list: str
) -> Generator[dict, None, str]:
    """Check the cited sentences, fix the unsupported ones and show the checked report if it changed; returns it."""
    yield {"section": "Checking citations"}
    verdicts = check_citations(report, findings, sources, folder, steps)
    (folder / "verify.json").write_text(json.dumps(verdicts, indent=2) + "\n")
    failures = [v for v in verdicts if v["verdict"] == "not_supported"]
    checked, fixed = repair(report, failures, len(sources), steps) if failures else (report, False)
    yield {"text": check_summary(verdicts, fixed)}
    if checked != report:
        yield {"text": "\n\n" + checked.strip() + sources_list}
    return checked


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


def check_citations(
    report: str, findings: list[dict], sources: list[str], folder: Path, steps: list[dict]
) -> list[dict]:
    """A verdict for each checked sentence: supported, not_supported or unchecked."""
    sentences = cited_sentences(report)
    pages = [(folder / "sources" / f"{n}.txt").read_text() for n in range(1, len(sources) + 1)]
    with ThreadPoolExecutor(CHECKS_AT_ONCE) as pool:
        return list(pool.map(lambda s: verify(s, evidence(s, findings, sources, pages), steps), sentences))


def cited_sentences(report: str) -> list[str]:
    """The report's sentences and table rows that cite a source, ones with numbers first, at most MAX_CHECKS."""
    sentences = []
    for line in report.splitlines():
        pieces = [line] if line.lstrip().startswith("|") else re.split(r"(?<=[.!?])\s+", line)
        sentences += [piece.strip() for piece in pieces if CITATION.search(piece)]
    sentences = list(dict.fromkeys(sentences))
    sentences.sort(key=lambda s: not re.search(r"\d", CITATION.sub("", s)))  # numbers and dates are wrong most often
    return sentences[:MAX_CHECKS]


def evidence(sentence: str, findings: list[dict], sources: list[str], pages: list[str]) -> str | None:
    """Excerpts of each page the sentence cites; None if it cites a source that doesn't exist."""
    parts = []
    for n in dict.fromkeys(int(number) for number in CITATION.findall(sentence)):
        if not 1 <= n <= len(sources):
            return None
        quotes = [f["quote"] for f in findings if f["url"] == sources[n - 1] and f["quote"]]
        parts.append(f"[{n}] {sources[n - 1]}\n{excerpt(pages[n - 1], quotes)}")
    return "\n\n".join(parts)


def excerpt(page: str, quotes: list[str]) -> str:
    """The parts of a page around the researchers' quotes, or its start if no quote is found."""
    text = " ".join(page.split())
    pieces = []
    for quote in quotes:
        at = text.find(" ".join(quote.split())[:80])  # quotes are often trimmed or reflowed
        if at != -1:
            pieces.append(text[max(0, at - AROUND_QUOTE):at + len(quote) + AROUND_QUOTE])
    return ("\n…\n".join(pieces) or text)[:MAX_EXCERPT]


def verify(sentence: str, excerpts: str | None, steps: list[dict]) -> dict:
    if excerpts is None:
        return {"sentence": sentence, "verdict": "not_supported", "reason": "It cites a source number that doesn't exist."}
    try:
        reply = ask_model(VERIFY_PROMPT, f"Sentence:\n{sentence}\n\nCited pages:\n{excerpts}", steps, "verify")
    except httpx.HTTPError:
        reply = ""
    data = parse_json(reply) or {}
    verdict = data.get("verdict")
    if verdict not in ("supported", "not_supported"):
        verdict = "unchecked"  # a broken check must never remove a true fact
    return {"sentence": sentence, "verdict": verdict, "reason": str(data.get("reason") or "")}


def repair(report: str, failures: list[dict], source_count: int, steps: list[dict]) -> tuple[str, bool]:
    """The report with its unsupported sentences fixed, or if the fix is unusable, with them listed; and if it was fixed."""
    listed = "\n".join(f'- "{f["sentence"]}" ({f["reason"]})' for f in failures)
    text = f"Report:\n{report}\n\nUnsupported sentences:\n{listed}"
    try:
        fixed = ask_model(REPAIR_PROMPT, text, steps, "repair", main=True)
    except httpx.HTTPError:
        fixed = ""
    if fixed and all(1 <= int(n) <= source_count for n in CITATION.findall(fixed)):
        return fixed, True
    return report.strip() + UNSUPPORTED_TEXT.format(sentences="\n".join(f"- {f['sentence']}" for f in failures)), False


def check_summary(verdicts: list[dict], fixed: bool) -> str:
    counts = {kind: sum(v["verdict"] == kind for v in verdicts) for kind in ("supported", "not_supported", "unchecked")}
    line = f"{counts['supported']} of {len(verdicts)} checked sentences supported by their sources"
    if counts["unchecked"]:
        line += f", {counts['unchecked']} couldn't be checked"
    if counts["not_supported"]:
        line += f"; {counts['not_supported']} {'fixed below' if fixed else 'not supported, listed below'}"
    return line + "."


def run_summary(steps: list[dict], started: float) -> str:
    """The run's searches and fetches that really ran, its tokens and how long it took, from its logged model calls."""
    names, ran, tokens = {}, set(), 0
    for step in steps:
        agent = step.get("subagent")  # call ids are only unique within one agent
        for message in step["request"].get("messages", []):  # each request repeats the agent's history
            for call in message.get("tool_calls") or []:
                names[(agent, call["id"])] = call["function"]["name"]
            if message.get("role") == "tool" and not str(message.get("content")).startswith("Not run"):
                ran.add((agent, message["tool_call_id"]))  # refused calls, like over budget, say "Not run"
        usage = [chunk["usage"] for chunk in step["response"] if chunk.get("usage")]
        tokens += usage[-1].get("total_tokens", 0) if usage else 0
    tools_run = [names.get(key) for key in ran]
    searches, fetches = tools_run.count("web_search"), tools_run.count("fetch_url")
    minutes, seconds = divmod(round(time.monotonic() - started), 60)
    return f"Research: {searches} searches, {fetches} fetches, {round(tokens / 1000)}k tokens, {minutes} min {seconds} s."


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
