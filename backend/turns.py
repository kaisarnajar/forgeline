"""Inspect history: each chat's turns (a message and its model calls), saved in PostgreSQL."""

import time
from datetime import datetime, timezone

from psycopg.types.json import Jsonb

from backend import db

IMAGE_PLACEHOLDER = "(image)"

# Chat id -> the turns made since the backend started. A running turn grows here, and Inspect reads it live.
live: dict[str, list[dict]] = {}


class Steps(list):
    """A turn's model calls. Adding one saves the turn, so a crash mid-reply loses at most the call in progress."""

    def __init__(self, on_change, searches: list[dict]):
        super().__init__()
        self.on_change = on_change
        self.searches = searches  # document searches go here, so code reading model calls never meets one

    def append(self, step: dict) -> None:
        self.add(step)
        self.on_change()  # the calls before this one have finished

    def extend(self, steps) -> None:  # a sub agent's calls, added when it finishes
        for step in steps:
            self.add(step)
        self.on_change()

    def add(self, step: dict) -> None:
        """Add one model call or document search, stamped with when it happened."""
        if "search" in step:
            step["search"].setdefault("at", time.time())
            self.searches.append(step["search"])
        else:
            step.setdefault("at", time.time())
            super().append(step)


def new_turn(session_id: str, user: str) -> dict:
    """A new turn, numbered after the chat's newest one, saved or live."""
    with db.connect() as connection:
        row = connection.execute(
            "SELECT max(turn) AS last FROM inspect_turns WHERE chat_id = %s", (session_id,)
        ).fetchone()
    last = max([row["last"] or 0] + [turn["number"] for turn in live.get(session_id, [])])
    now = datetime.now()
    turn = {"number": last + 1, "time": now.strftime("%H:%M:%S"), "started_at": now.astimezone(timezone.utc).isoformat(), "user": user}
    turn["searches"] = []
    turn["hooks"] = []  # what each hook said or blocked, as the chat showed it
    turn["steps"] = Steps(lambda: save(session_id, turn), turn["searches"])
    live.setdefault(session_id, []).append(turn)
    return turn


def save(session_id: str, turn: dict) -> None:
    """Save the turn, or update it if it's saved already."""
    with db.connect() as connection:
        connection.execute(
            "INSERT INTO inspect_turns (chat_id, turn, data) VALUES (%s, %s, %s) "
            "ON CONFLICT (chat_id, turn) DO UPDATE SET data = EXCLUDED.data",
            (session_id, turn["number"], Jsonb(without_images(turn))),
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
