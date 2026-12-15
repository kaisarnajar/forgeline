"""What document search did: one row per search, /ask answer and index run, for the health card and evals."""

import logging

from psycopg.types.json import Jsonb

from backend import db

log = logging.getLogger(__name__)


def record(kind: str, data: dict) -> None:
    """Save one event; monitoring must never break the reply it describes."""
    try:
        with db.connect() as connection:
            connection.execute("INSERT INTO rag_events (kind, data) VALUES (%s, %s)", (kind, Jsonb(data)))
    except Exception:
        log.exception("Could not save a %s event", kind)
