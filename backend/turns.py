"""Inspect history: each chat's turns (a message and its model calls); the newest are saved in PostgreSQL."""

from datetime import datetime

from psycopg.types.json import Jsonb

from backend import db

MAX_SAVED_TURNS = 50  # per chat; older turns are deleted
IMAGE_PLACEHOLDER = "(image)"

# Chat id -> the turns made since the backend started. A running turn grows here, and Inspect reads it live.
live: dict[str, list[dict]] = {}


def new_turn(session_id: str, user: str) -> dict:
    """A new turn, numbered after the chat's newest one, saved or live."""
    with db.connect() as connection:
        row = connection.execute(
            "SELECT max(turn) AS last FROM inspect_turns WHERE chat_id = %s", (session_id,)
        ).fetchone()
    last = max([row["last"] or 0] + [turn["number"] for turn in live.get(session_id, [])])
    turn = {"number": last + 1, "time": datetime.now().strftime("%H:%M:%S"), "user": user, "steps": []}
    live.setdefault(session_id, []).append(turn)
    return turn


def save(session_id: str, turn: dict) -> None:
    """Save the turn, or update it if it's saved already, then keep only the chat's newest MAX_SAVED_TURNS."""
    with db.connect() as connection:
        connection.execute(
            "INSERT INTO inspect_turns (chat_id, turn, data) VALUES (%s, %s, %s) "
            "ON CONFLICT (chat_id, turn) DO UPDATE SET data = EXCLUDED.data",
            (session_id, turn["number"], Jsonb(without_images(turn))),
        )
        connection.execute(
            "DELETE FROM inspect_turns WHERE chat_id = %s "
            "AND turn <= (SELECT max(turn) FROM inspect_turns WHERE chat_id = %s) - %s",
            (session_id, session_id, MAX_SAVED_TURNS),
        )


def save_live(session_id: str) -> None:
    """Save this chat's live turns again: a background job adds steps after its turn was saved."""
    for turn in list(live.get(session_id, [])):
        save(session_id, turn)


def without_images(value):
    """A copy with every image data URL swapped for a placeholder, so saved turns stay small."""
    if isinstance(value, str):
        return IMAGE_PLACEHOLDER if value.startswith("data:image/") else value
    if isinstance(value, list):
        return [without_images(item) for item in value]
    if isinstance(value, dict):
        return {key: without_images(item) for key, item in value.items()}
    return value


def all_turns(session_id: str) -> list[dict]:
    """The chat's turns, oldest first: the saved ones, with the live version where there is one."""
    with db.connect() as connection:
        rows = connection.execute(
            "SELECT turn, data FROM inspect_turns WHERE chat_id = %s ORDER BY turn", (session_id,)
        ).fetchall()
    # Live wins: it has the images, and steps that may not be saved yet.
    turns = {row["turn"]: row["data"] for row in rows} | {turn["number"]: turn for turn in live.get(session_id, [])}
    return [turns[number] for number in sorted(turns)]


def delete(session_id: str) -> None:
    live.pop(session_id, None)
    with db.connect() as connection:
        connection.execute("DELETE FROM inspect_turns WHERE chat_id = %s", (session_id,))
