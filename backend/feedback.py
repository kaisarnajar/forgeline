"""Thumbs up or down on a reply, and turning a 👎 into an eval case."""

import json
from pathlib import Path

from backend import db

GOLDEN_FILE = Path(__file__).parent.parent / "evals" / "rag" / "golden.json"
KINDS = ("retrieval", "grounding", "synthesis")  # a retrieval miss, weak grounding, or a synthesis error
MAX_TEXT = 20000


def chunks_of(chat_id: str, turn: int | None) -> list[dict]:
    """The chunks the reply's document searches found, as descriptions the feedback list can show."""
    if turn is None:
        return []
    with db.connect() as connection:
        row = connection.execute(
            "SELECT data FROM inspect_turns WHERE chat_id = %s AND turn = %s", (chat_id, turn)
        ).fetchone()
    if not row:
        return []
    found = []
    for search in row["data"].get("searches", []):
        found += [
            {"path": chunk.get("path", ""), "start_line": chunk.get("start_line"),
             "score": chunk.get("score"), "text": chunk.get("text", "")[:2000]}
            for chunk in search.get("chunks", [])
        ]
    return found


def save(data: dict) -> dict:
    """Store a rating; for a 👎, also the chunks the reply was built from."""
    if data["rating"] not in (1, -1):
        raise ValueError("rating must be 1 or -1")
    if data.get("kind") and data["kind"] not in KINDS:
        raise ValueError("unknown failure kind")
    chunks = chunks_of(data["chat_id"], data.get("turn")) if data["rating"] == -1 else []
    with db.connect() as connection:
        row = connection.execute(
            "INSERT INTO feedback (chat_id, turn, rating, kind, question, answer, chunks, reason) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
            (data["chat_id"], data.get("turn"), data["rating"], data.get("kind") or None,
             data["question"][:MAX_TEXT], data["answer"][:MAX_TEXT], json.dumps(chunks), data.get("reason", "")[:2000]),
        ).fetchone()
    return {"id": row["id"]}


def listing() -> list[dict]:
    """The 👎 ratings, newest first, with the question, answer and chunks that went wrong."""
    with db.connect() as connection:
        rows = connection.execute(
            "SELECT id, chat_id, turn, kind, question, answer, chunks, reason, eval_added, at "
            "FROM feedback WHERE rating = -1 ORDER BY id DESC LIMIT 100"
        ).fetchall()
    return [dict(row) for row in rows]


def add_to_eval(feedback_id: int) -> dict:
    """Append the 👎 to the golden set, as a class of questions rather than one hard-coded fix."""
    with db.connect() as connection:
        row = connection.execute(
            "SELECT question, kind, reason, chunks FROM feedback WHERE id = %s", (feedback_id,)
        ).fetchone()
        if row is None:
            raise LookupError("no such feedback")
        cases = read_golden()
        cases.append({
            "question": row["question"],
            "kind": row["kind"] or "",
            "notes": row["reason"],
            "sources": [],
            "from_feedback": feedback_id,
        })
        write_golden(cases)
        connection.execute("UPDATE feedback SET eval_added = true WHERE id = %s", (feedback_id,))
    return {"cases": len(cases)}


def read_golden() -> list[dict]:
    try:
        cases = json.loads(GOLDEN_FILE.read_text())
    except (OSError, json.JSONDecodeError):
        return []
    return cases if isinstance(cases, list) else []


def write_golden(cases: list[dict]) -> None:
    GOLDEN_FILE.parent.mkdir(parents=True, exist_ok=True)
    GOLDEN_FILE.write_text(json.dumps(cases, indent=2) + "\n")
