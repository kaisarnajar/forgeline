"""Run the research evaluation set and compare with the last run: python evals/research/run.py [--only 1,3]."""

import json
import re
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # run as a script, so `backend` must be found

from backend import research
from backend.model import ask_model

FOLDER = Path(__file__).parent
RESULTS = FOLDER / "results"
SCORES = ("accuracy", "completeness", "sources")
JUDGE_PROMPT = """\
You grade a research report written by an AI research agent. You get the question, the facts a \
correct answer contains, and the report.

Score each from 1 (bad) to 5 (excellent):
- accuracy: the report states the expected facts correctly and says nothing that contradicts them.
- completeness: it answers every part of the question.
- sources: its sources are primary or official (project sites, docs, release notes), not blogs or forums.

Reply with only JSON: {"accuracy": 1-5, "completeness": 1-5, "sources": 1-5, "reason": "one short sentence"}"""


def main() -> None:
    only = chosen_ids(sys.argv[1:])
    questions = json.loads((FOLDER / "questions.json").read_text())
    results = [evaluate(q) for q in questions if not only or q["id"] in only]
    previous = last_results()
    RESULTS.mkdir(exist_ok=True)
    saved = RESULTS / f"{datetime.now():%Y-%m-%d-%H%M%S}.json"
    saved.write_text(json.dumps(results, indent=2) + "\n")
    print_table(results, previous)
    print(f"\nSaved to {saved}")


def chosen_ids(args: list[str]) -> set[int]:
    """The question ids after --only, like --only 1,3; empty means all."""
    if len(args) == 2 and args[0] == "--only":
        return {int(n) for n in args[1].split(",")}
    if args:
        sys.exit("Usage: python evals/research/run.py [--only 1,3]")
    return set()


def evaluate(question: dict) -> dict:
    """One research run on the question, with scores measured in code and from the judge."""
    print(f"[{question['id']}] {question['question']}", flush=True)
    messages = [{"role": "system", "content": ""}, {"role": "user", "content": question["question"]}]
    events = list(research.run(messages, [], threading.Event(), None))
    text = "".join(str(event.get("text", "")) for event in events)
    saved = re.search(r"Saved to `([^`]+)/report\.md`", text)
    result = {"id": question["id"], "kind": question["kind"], "notes": saved.group(1) if saved else None}
    if question.get("expect") == "clarify":
        result["clarified"] = saved is None and "Before I start researching" in text
        return result
    if saved is None:
        result["error"] = "No report: " + text.strip()[:200]
        return result
    folder = research.safe_path(saved.group(1))
    report = (folder / "report.md").read_text()
    verdicts = json.loads((folder / "verify.json").read_text()) if (folder / "verify.json").exists() else []
    result["cited"] = f"{sum(v['verdict'] == 'supported' for v in verdicts)}/{len(verdicts)}"
    result["source_count"] = len(list((folder / "sources").glob("*.txt")))
    result["summary"] = report.strip().splitlines()[-1].removeprefix("Research: ")
    result["judge"] = judge(question, report)
    return result


def judge(question: dict, report: str) -> dict | None:
    """The judge's scores for one report; None if its reply isn't usable."""
    facts = "\n".join(f"- {fact}" for fact in question["facts"])
    text = f"Question:\n{question['question']}\n\nFacts a correct answer contains:\n{facts}\n\nReport:\n{report}"
    data = research.parse_json(ask_model(JUDGE_PROMPT, text, [], "judge", main=True)) or {}
    scores = {key: data.get(key) for key in SCORES}
    if not all(isinstance(score, int) and 1 <= score <= 5 for score in scores.values()):
        return None
    return {**scores, "reason": str(data.get("reason") or "")}


def last_results() -> dict[int, dict]:
    """The newest earlier results, by question id; empty if there are none."""
    files = sorted(RESULTS.glob("*.json"))
    return {result["id"]: result for result in json.loads(files[-1].read_text())} if files else {}


def print_table(results: list[dict], previous: dict[int, dict]) -> None:
    print(f"\n{'#':<3}{'kind':<13}{'accuracy':<10}{'complete':<10}{'sources':<9}{'cited':<12}run")
    for result in results:
        before = previous.get(result["id"], {})
        if "clarified" in result:
            print(f"{result['id']:<3}{result['kind']:<13}asked clarifying questions: {'yes' if result['clarified'] else 'NO'}")
            continue
        if "error" in result:
            print(f"{result['id']:<3}{result['kind']:<13}{result['error']}")
            continue
        scores = [with_last(result, before, key) for key in SCORES]
        cited = with_last(result, before, "cited")
        print(f"{result['id']:<3}{result['kind']:<13}{scores[0]:<10}{scores[1]:<10}{scores[2]:<9}{cited:<12}{result['source_count']} sources, {result['summary']}")
        reason = result["judge"]["reason"] if result["judge"] else "The judge's reply wasn't usable, so there are no scores."
        print(f"{'':<16}{reason}")


def with_last(result: dict, before: dict, key: str) -> str:
    """A score, with the last run's in brackets when there was one, like 4 (5)."""
    now = score(result, key)
    return f"{now} ({score(before, key)})" if before else now


def score(result: dict, key: str) -> str:
    if key == "cited":
        return str(result.get("cited", "-"))
    return str((result.get("judge") or {}).get(key, "-"))


if __name__ == "__main__":
    main()
