"""What the document index holds, and how well it has been answering, from the tables and rag_events."""

import logging
import threading

from backend import db, settings
from backend.rag import index as doc_index
from backend.rag.index import index_status
from backend.workspace import WORKSPACE

log = logging.getLogger(__name__)
EVENT_WINDOW = 200  # the most recent searches, answers and index runs


def percentile(values: list[float], percent: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[round((len(ordered) - 1) * percent)]


def stats() -> dict:
    """The index card: its size, its health, and what it has been doing lately."""
    with db.connect() as connection:
        rows = connection.execute(
            "SELECT count(*) AS chunks, count(DISTINCT path) AS files, "
            "count(DISTINCT path) FILTER (WHERE source = 'attached') AS attached, "
            "count(*) FILTER (WHERE flagged) AS flagged, "
            "count(*) FILTER (WHERE embed_model IS DISTINCT FROM %s) AS stale "
            "FROM chunks WHERE workspace = %s",
            (settings.get("embedding_model"), str(WORKSPACE)),
        ).fetchone()
        not_safe = 0
        if settings.get("rag_classifier"):
            not_safe = connection.execute(
                "SELECT count(*) AS n FROM chunks WHERE workspace = %s AND safe_score IS NOT NULL AND safe_score < %s",
                (str(WORKSPACE), settings.get("rag_unsafe_below")),
            ).fetchone()["n"]
        searches = connection.execute(
            "SELECT data FROM rag_events WHERE kind = 'search' ORDER BY id DESC LIMIT %s", (EVENT_WINDOW,)
        ).fetchall()
        answers = connection.execute(
            "SELECT data FROM rag_events WHERE kind = 'ask' ORDER BY id DESC LIMIT %s", (EVENT_WINDOW,)
        ).fetchall()
        runs = connection.execute(
            "SELECT data, at FROM rag_events WHERE kind = 'index' ORDER BY id DESC LIMIT %s", (EVENT_WINDOW,)
        ).fetchall()
    search_data = [row["data"] for row in searches]
    answer_data = [row["data"] for row in answers]
    lags = [row["data"]["freshness_lag"] for row in runs if row["data"].get("freshness_lag") is not None]
    last_chunks = runs[0]["data"].get("chunks") if runs else None
    return {
        "state": index_status["state"],
        "problem": index_status["problem"],
        "last_lag": index_status["last_lag"],
        "files": rows["files"],
        "attached": rows["attached"],
        "chunks": rows["chunks"],
        "size_kb": rows["chunks"] * 4,  # a chunk is about 4 KB with its vector
        "embedding_model": settings.get("embedding_model"),
        "last_run": runs[0]["at"] if runs else None,  # the last time a change was indexed
        "last_scan": index_status["last_scan"],
        "flagged": rows["flagged"],
        "not_safe": not_safe,
        "stale": rows["stale"],
        "p99_ms": percentile([row["ms"] for row in search_data if row.get("ms") is not None], 0.99),
        "p50_top": percentile([row["top"] for row in search_data if row.get("top") is not None], 0.5),
        "refusals": (sum(1 for row in answer_data if row.get("refused")) / len(answer_data)) if answer_data else None,
        "citations": (
            sum(1 for row in answer_data if row.get("citations", 0) > 0) / len(answer_data) if answer_data else None
        ),
        "p95_lag": percentile(lags, 0.95),
        "shrank": last_chunks is not None and rows["chunks"] < last_chunks * 0.8,
    }


def indexed_files() -> list[dict]:
    """Every file the index holds, with its chunk count and when it was last indexed."""
    with db.connect() as connection:
        rows = connection.execute(
            "SELECT path, kind, count(*) AS chunks, count(*) FILTER (WHERE flagged) AS flagged, "
            "max(indexed_at) AS indexed_at FROM chunks WHERE workspace = %s GROUP BY path, kind ORDER BY path",
            (str(WORKSPACE),),
        ).fetchall()
    return [{**row, "indexed_at": row["indexed_at"].isoformat()} for row in rows]


def chunks_of(path: str) -> list[dict]:
    """A file's chunks as the index stores them: exactly what a search can return."""
    with db.connect() as connection:
        rows = connection.execute(
            """SELECT page, start_line, end_line, section, symbol, text, flagged, safe_score FROM chunks
               WHERE workspace = %s AND path = %s ORDER BY page NULLS FIRST, start_line""",
            (str(WORKSPACE), path),
        ).fetchall()
    checked = settings.get("rag_classifier")
    for row in rows:
        score = row["safe_score"]
        row["left_out"] = bool(checked and score is not None and score < settings.get("rag_unsafe_below"))
    return rows


def reindex() -> dict:
    """Start a full index run in the background; the card polls /index for its progress."""
    if index_status["state"] in ("indexing", "waiting"):
        return {"started": False}
    threading.Thread(target=doc_index.index_all, daemon=True).start()
    return {"started": True}
