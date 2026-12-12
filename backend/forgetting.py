"""Forgetting: old memories are removed in the background, so stale ones don't crowd out the rest."""

import threading
import time

import psycopg

from backend import settings
from backend.memories import current_scopes, expire

DAY = 24 * 60 * 60


def forget() -> None:
    days = settings.get("memory_episodic_days")
    if not days:
        return
    try:
        expire(current_scopes(), days)
    except psycopg.Error:
        pass  # tried again tomorrow; forgetting must never stop the backend


def forget_daily() -> None:
    """Forget now, then once a day, in a background thread."""
    def run() -> None:
        while True:
            forget()
            time.sleep(DAY)

    threading.Thread(target=run, daemon=True).start()
