"""Memory upkeep in the background: re-embedding after a model change, and forgetting stale memories."""

import threading
import time
from datetime import datetime, timezone

import httpx
import psycopg

from backend import settings
from backend.embeddings import embed
from backend.memories import current_scopes, expire, over_limit, remove, set_vector, stale
from backend.recall import DECAY, scaled

DAY = 24 * 60 * 60
BATCH = 32  # memories embedded per call


def reembed() -> None:
    """Give memories from another embedding model a vector from the current one, so search finds them again."""
    model = settings.get("embedding_model")
    try:
        while rows := stale(model, BATCH):
            vectors = embed([row["text"] for row in rows], "document")
            for row, vector in zip(rows, vectors):
                set_vector(row["id"], vector, model)
    except (httpx.HTTPError, psycopg.Error):
        pass  # tried again at the next start-up or settings change


def reembed_later() -> None:
    threading.Thread(target=reembed, daemon=True).start()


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
    """Re-embed and forget now, then forget once a day, in a background thread."""
    def run() -> None:
        reembed()
        while True:
            forget()
            time.sleep(DAY)

    threading.Thread(target=run, daemon=True).start()
