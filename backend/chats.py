"""Saved chats for the sidebar, in the database's chats table."""

import httpx
from psycopg.types.json import Jsonb

from backend import db
from backend.model import ask_model
from backend.prompts import TITLE_PROMPT

TITLE_CHARS = 40
MAX_CHARS = 1500  # of the first message, to keep the title call cheap


def save(chat_id: str, messages: list[dict]) -> None:
    # A message a hook blocked never goes to a model, the title model included.
    first = next((m["text"] for m in messages if m.get("role") == "user" and not m.get("blocked")), "")
    with db.connect() as connection:
        old = connection.execute("SELECT title, first FROM chats WHERE id = %s", (chat_id,)).fetchone()
    # Outside the connection: the title call takes seconds. One title call per chat.
    title = old["title"] if old and old["first"] == first else make_title(first)
    with db.connect() as connection:
        connection.execute(
            """INSERT INTO chats (id, title, first, updated, messages) VALUES (%s, %s, %s, now(), %s)
               ON CONFLICT (id) DO UPDATE SET title = EXCLUDED.title, first = EXCLUDED.first,
                   updated = EXCLUDED.updated, messages = EXCLUDED.messages""",
            (chat_id, title, first, Jsonb(messages)),
        )


def make_title(first: str) -> str:
    """A short title from the first message by the side model; the message itself, cut short, if that fails."""
    if not first:
        return "New chat"
    try:
        title = ask_model(TITLE_PROMPT, first[:MAX_CHARS], [], "title").strip().strip('"').rstrip(".")
    except httpx.HTTPError:
        title = ""
    if not title or "\n" in title:
        title = first
    return title if len(title) <= TITLE_CHARS else title[:TITLE_CHARS].rstrip() + "…"


def get(chat_id: str) -> dict | None:
    with db.connect() as connection:
        return connection.execute(
            "SELECT id, title, first, pinned, updated, messages FROM chats WHERE id = %s", (chat_id,)
        ).fetchone()


def pin(chat_id: str, pinned: bool) -> None:
    with db.connect() as connection:
        connection.execute("UPDATE chats SET pinned = %s WHERE id = %s", (pinned, chat_id))


def delete(chat_id: str) -> None:
    with db.connect() as connection:
        connection.execute("DELETE FROM chats WHERE id = %s", (chat_id,))


def listing() -> list[dict]:
    """Newest first; without the messages, so the sidebar stays quick."""
    with db.connect() as connection:
        return connection.execute("SELECT id, title, pinned, updated FROM chats ORDER BY updated DESC").fetchall()
