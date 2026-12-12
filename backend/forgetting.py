"""Forgetting: old memories are removed in the background, so stale ones don't crowd out the rest."""

import threading
import time
from datetime import datetime, timezone

import psycopg

from backend import settings
from backend.memories import current_scopes, expire, over_limit, remove
from backend.recall import DECAY, scaled

DAY = 24 * 60 * 60


def forget() -> None:
    days = settings.get("memory_episodic_days")
    try:
        if days:
            expire(current_scopes(), days)
        for scope in current_scopes():
            trim(scope)
    except psycopg.Error:
        pass  # tried again tomorrow; forgetting must never stop the backend


def trim(scope: str) -> list[str]:
    """Forget the lowest-scoring memories past memory_limit; returns their texts."""
    limit = settings.get("memory_limit")
    stored = over_limit(scope, limit) if limit else []
    if not stored:
        return []
    scores = keep_scores(stored)
    lowest = sorted(range(len(stored)), key=lambda index: scores[index])[: len(stored) - limit]
    return remove(scope, [stored[index]["id"] for index in lowest], "forgetting")


def keep_scores(stored: list[dict]) -> list[float]:
    """Recency plus importance, and 1 more for standing instructions, so a low importance rating can't drop one."""
    now = datetime.now(timezone.utc)
    recency = scaled([DECAY ** ((now - memory["used"]).total_seconds() / 3600) for memory in stored])
    scores = []
    for memory, recent in zip(stored, recency):
        floor = 1 if memory["category"] == "procedural" else 0
        scores.append(recent + memory["importance"] + floor)
    return scores


def forget_daily() -> None:
    """Forget now, then once a day, in a background thread."""
    def run() -> None:
        while True:
            forget()
            time.sleep(DAY)

    threading.Thread(target=run, daemon=True).start()
