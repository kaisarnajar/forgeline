"""The PostgreSQL database: a short connection per operation, and the tables created at startup."""

from pathlib import Path

import psycopg
from psycopg.rows import dict_row

from backend import settings

SCHEMA_FILE = Path(__file__).with_name("schema.sql")


def connect() -> psycopg.Connection:
    """A new connection whose rows come back as dicts; use it in a with block, which commits and closes it."""
    return psycopg.connect(settings.get("database_url"), connect_timeout=5, row_factory=dict_row)


def create_tables() -> None:
    """Create the tables that are missing; RuntimeError, saying how to start the database, if it can't be reached."""
    try:
        with connect() as connection:
            connection.execute(SCHEMA_FILE.read_text())
    except psycopg.OperationalError as error:
        reason = str(error).strip().splitlines()[0]
        raise RuntimeError(f"Can't reach the database ({reason}). Start it with: docker compose up -d") from None
