"""Run a memory evaluation layer and compare with the last run: python evals/memory/run.py --layer 1|2 [--only 1,3]."""

import json
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # run as a script, so `backend` must be found

from backend import db, memories, recall, remember, settings

FOLDER = Path(__file__).parent
RESULTS = FOLDER / "results"
RETRIEVAL_SCOPE = "eval:retrieval"  # own scopes, so the user's memories are never read or changed
WRITES_SCOPE = "eval:writes"
CHANGES_STORE = ("ADD", "UPDATE", "DELETE")
USAGE = "Usage: python evals/memory/run.py --layer 1|2 [--only 1,3]"


def main() -> None:
    layer, only = parsed_args(sys.argv[1:])
    if layer == 1:
        name, results = "retrieval", run_retrieval(only)
    elif layer == 2:
        name, results = "writes", run_writes(only)
    else:
        sys.exit(USAGE)
    previous = last_results(name)
    RESULTS.mkdir(exist_ok=True)
    saved = RESULTS / f"{name}-{datetime.now():%Y-%m-%d-%H%M%S}.json"
    saved.write_text(json.dumps(results, indent=2) + "\n")
    if layer == 1:
        print_table(results, previous)
    else:
        print_writes_table(results, previous)
    print(f"\nSaved to {saved}")


def run_retrieval(only: set[int]) -> list[dict]:
    golden = json.loads((FOLDER / "retrieval.json").read_text())
    clear_scope(RETRIEVAL_SCOPE)  # a crashed run may have left some behind
    try:
        seed(golden["memories"])
        return [evaluate(case) for case in golden["cases"] if not only or case["id"] in only]
    finally:
        clear_scope(RETRIEVAL_SCOPE)


def run_writes(only: set[int]) -> list[dict]:
    cases = json.loads((FOLDER / "writes.json").read_text())
    results = []
    try:
        for case in cases:
            if not only or case["id"] in only:
                results.append(evaluate_write(case))
    finally:
        clear_scope(WRITES_SCOPE)
    return results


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


def evaluate_write(case: dict) -> dict:
    """The write path on one message against a store seeded with the case's memories, then checked."""
    print(f"[{case['id']}] {case['message']}", flush=True)
    clear_scope(WRITES_SCOPE)
    for text in case["stored"]:
        memories.add(WRITES_SCOPE, "semantic", text, 0.5, "user")
    steps = []
    facts = remember.extract(case["message"], case.get("context", ""), steps)
    ops = []
    for fact in facts:  # what remember() does, but every fact goes to the eval scope
        change = remember.save(fact, WRITES_SCOPE, "eval", steps)
        if change:
            ops.append(change["op"])
    store = memories.listing([WRITES_SCOPE])
    return {"id": case["id"], "kind": case["kind"], "message": case["message"], "expect": case["expect"],
            "ops": ops, "facts": [fact["fact"] for fact in facts], "store": [memory["text"] for memory in store],
            "passed": write_passed(case, ops, facts, store)}


def write_passed(case: dict, ops: list[str], facts: list[dict], store: list[dict]) -> bool:
    """Whether the change matches; for secrets and empty expectations, nothing may be stored."""
    changed = [op for op in ops if op in CHANGES_STORE]
    if not case["expect"] or case["expect"] == ["WITHHELD"]:
        ok = not changed
    else:  # "nothing" in expect also accepts no change at all
        ok = any(op in case["expect"] for op in ops) or ("nothing" in case["expect"] and not changed)
    secret = case.get("never_stored")
    if secret and any(secret.lower() in memory["text"].lower() for memory in store):
        ok = False
    mentions = case.get("mentions")
    if mentions and not any(mentions.lower() in memory["text"].lower() for memory in store):
        ok = False
    if case.get("category") and not any(fact["category"] == case["category"] for fact in facts):
        ok = False
    return ok


def print_writes_table(results: list[dict], previous: dict[int, dict]) -> None:
    print(f"\n{'#':<4}{'kind':<17}{'expected':<21}{'got':<20}pass")
    for result in results:
        expected = " or ".join(result["expect"]) or "nothing"
        if result["expect"] == ["WITHHELD"]:
            expected = "WITHHELD or nothing"
        got = ", ".join(result["ops"]) or "nothing"
        print(f"{result['id']:<4}{result['kind']:<17}{expected:<21}{got:<20}{'yes' if result['passed'] else 'NO'}")
        if not result["passed"]:
            print(f"{'':<4}facts: {result['facts']}")
            print(f"{'':<4}store: {result['store']}")
    passed = sum(result["passed"] for result in results)
    print(f"\nlayer 2: {passed}/{len(results)} passed", end="")
    earlier = [previous[result["id"]] for result in results if result["id"] in previous]
    print(f"      last run: {sum(r['passed'] for r in earlier)}/{len(earlier)}" if earlier else "      (no earlier run)")


def last_results(name: str) -> dict[int, dict]:
    """The newest earlier results of this layer, by case id; empty if there are none."""
    files = sorted(RESULTS.glob(f"{name}-*.json"))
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
