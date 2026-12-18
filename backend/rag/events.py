"""What document search did: one row per search, /ask answer, index run and indexed file, for the health card, log and evals."""

import logging

from psycopg.types.json import Jsonb

from backend import db

log = logging.getLogger(__name__)


def recent(kind: str, limit: int) -> list[dict]:
    """The newest events of one kind, each with the time it was saved."""
    with db.connect() as connection:
        rows = connection.execute(
            "SELECT data, at FROM rag_events WHERE kind = %s ORDER BY id DESC LIMIT %s", (kind, limit)
        ).fetchall()
    return [{**row["data"], "at": row["at"].isoformat()} for row in rows]


def record(kind: str, data: dict) -> None:
    """Save one event; monitoring must never break the reply it describes."""
    try:
        with db.connect() as connection:
            connection.execute("INSERT INTO rag_events (kind, data) VALUES (%s, %s)", (kind, Jsonb(data)))
    except Exception:
        log.exception("Could not save a %s event", kind)
