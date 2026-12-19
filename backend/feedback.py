"""Thumbs up or down on a reply: a rating, and for a 👎 the chunks the reply was built from."""

import json

from backend import db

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
    """Store a rating, replacing the turn's earlier one; 0 only removes it. A 👎 also keeps the chunks."""
    if data["rating"] not in (1, -1, 0):
        raise ValueError("rating must be 1, -1 or 0")
    chunks = chunks_of(data["chat_id"], data.get("turn")) if data["rating"] == -1 else []
    with db.connect() as connection:
        if data.get("turn") is not None:
            connection.execute(
                "DELETE FROM feedback WHERE chat_id = %s AND turn = %s", (data["chat_id"], data["turn"])
            )
        if data["rating"] == 0:
            return {"id": None}
        row = connection.execute(
            "INSERT INTO feedback (chat_id, turn, rating, question, answer, chunks) "
            "VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
            (data["chat_id"], data.get("turn"), data["rating"],
             data["question"][:MAX_TEXT], data["answer"][:MAX_TEXT], json.dumps(chunks)),
        ).fetchone()
    return {"id": row["id"]}


def listing() -> list[dict]:
    """The 👎 ratings, newest first, with the question, answer and chunks that went wrong."""
    with db.connect() as connection:
        rows = connection.execute(
            "SELECT id, chat_id, turn, question, answer, chunks, at "
            "FROM feedback WHERE rating = -1 ORDER BY id DESC LIMIT 100"
        ).fetchall()
    return [dict(row) for row in rows]