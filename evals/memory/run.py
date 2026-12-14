"""Run the memory evaluation and compare with the last run: python evals/memory/run.py --layer 1 [--only 1,3]."""

import json
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # run as a script, so `backend` must be found

from backend import db, memories, recall, settings

FOLDER = Path(__file__).parent
RESULTS = FOLDER / "results"
RETRIEVAL_SCOPE = "eval:retrieval"  # its own scope, so the user's memories are never read or changed
USAGE = "Usage: python evals/memory/run.py --layer 1 [--only 1,3]"


def main() -> None:
    layer, only = parsed_args(sys.argv[1:])
    if layer != 1:
        sys.exit(USAGE)
    golden = json.loads((FOLDER / "retrieval.json").read_text())
    clear_scope(RETRIEVAL_SCOPE)  # a crashed run may have left some behind
    try:
        seed(golden["memories"])
        results = [evaluate(case) for case in golden["cases"] if not only or case["id"] in only]
    finally:
        clear_scope(RETRIEVAL_SCOPE)
    previous = last_results()
    RESULTS.mkdir(exist_ok=True)
    saved = RESULTS / f"retrieval-{datetime.now():%Y-%m-%d-%H%M%S}.json"
    saved.write_text(json.dumps(results, indent=2) + "\n")
    print_table(results, previous)
    print(f"\nSaved to {saved}")


def parsed_args(args: list[str]) -> tuple[int, set[int]]:
    """The layer after --layer, and the case ids after --only (empty means all)."""
    layer, only = 0, set()
    try:
        while args:
            flag, value, args = args[0], args[1], args[2:]
            if flag == "--layer":
                layer = int(value)
            elif flag == "--only":
                only = {int(n) for n in value.split(",")}
            else:
                sys.exit(USAGE)
    except (IndexError, ValueError):
        sys.exit(USAGE)
    return layer, only


def clear_scope(scope: str) -> None:
    """Delete the eval scope's memories and their log entries, and nothing else."""
    with db.connect() as connection:
        connection.execute("DELETE FROM memories WHERE scope = %s", (scope,))
        connection.execute("DELETE FROM memory_events WHERE scope = %s", (scope,))


def seed(seeds: list[dict]) -> None:
    """Save the seed memories the real way, then age them, since recency counts in the ranking."""
    print(f"Adding {len(seeds)} memories...", flush=True)
    for memory in seeds:
        memory_id = memories.add(RETRIEVAL_SCOPE, memory["category"], memory["text"], memory["importance"], "user")
        with db.connect() as connection:
            connection.execute(
                "UPDATE memories SET last_accessed = now() - make_interval(hours => %s) WHERE id = %s AND scope = %s",
                (memory["age_hours"], memory_id, RETRIEVAL_SCOPE),
            )


def evaluate(case: dict) -> dict:
    """Recall for the case's question, and where the expected memory landed."""
    started = time.monotonic()
    recalled, _ = recall.recall(case["question"], [RETRIEVAL_SCOPE])
    ms = round((time.monotonic() - started) * 1000)
    texts = [memory["text"] for memory in recalled]
    rank = texts.index(case["expect"]) + 1 if case["expect"] in texts else None
    return {"id": case["id"], "kind": case["kind"], "question": case["question"], "hit": rank is not None,
            "rank": rank, "ms": ms, "got": texts}


def last_results() -> dict[int, dict]:
    """The newest earlier results, by case id; empty if there are none."""
    files = sorted(RESULTS.glob("retrieval-*.json"))
    return {result["id"]: result for result in json.loads(files[-1].read_text())} if files else {}


def print_table(results: list[dict], previous: dict[int, dict]) -> None:
    top_k = settings.get("memory_top_k")
    print(f"\n{'#':<4}{'kind':<14}{'hit':<6}{'rank':<6}{'ms':<7}question")
    for result in results:
        hit = "yes" if result["hit"] else "NO"
        print(f"{result['id']:<4}{result['kind']:<14}{hit:<6}{result['rank'] or '-':<6}{result['ms']:<7}{result['question']}")
        if not result["hit"]:
            print(f"{'':<4}got instead: {' | '.join(result['got'])}")
    print(f"\nrecall@{top_k}: {summary(results)}", end="")
    earlier = [previous[result["id"]] for result in results if result["id"] in previous]
    print(f"      last run: {summary(earlier)}" if earlier else "      (no earlier run)")


def summary(results: list[dict]) -> str:
    hits = sum(result["hit"] for result in results)
    average = round(sum(result["ms"] for result in results) / len(results))
    return f"{hits}/{len(results)} ({round(100 * hits / len(results))}%), avg {average} ms"


if __name__ == "__main__":
    main()
