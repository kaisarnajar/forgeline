"""Search over the document index: the chunks nearest a question."""

from backend import db, settings
from backend.memories import as_vector
from backend.workspace import WORKSPACE

COLUMNS = "path, source, start_line, end_line, page, symbol, section, kind, text, flagged, safe_score"


def dense(vector: list[float], path: str | None = None, limit: int = 50) -> list[dict]:
    """The chunks nearest the query vector, best first, each with its similarity (1 is the same meaning)."""
    query = as_vector(vector)
    conditions = ["workspace = %s", "embed_model = %s"]
    params: list = [str(WORKSPACE), settings.get("embedding_model")]
    if path:
        folder = path.strip("/")
        conditions.append("(path = %s OR starts_with(path, %s))")
        params += [folder, folder + "/"]
    if settings.get("rag_classifier"):
        conditions.append("(safe_score IS NULL OR safe_score >= %s)")
        params.append(settings.get("rag_unsafe_below"))
    with db.connect() as connection:
        # Without this the index walk stops after about 40 chunks, so a narrow filter could return only a few.
        connection.execute("SET LOCAL hnsw.iterative_scan = strict_order")
        return connection.execute(
            f"""SELECT {COLUMNS}, 1 - (embedding <=> %s::vector) AS similarity FROM chunks
                WHERE {" AND ".join(conditions)}
                ORDER BY embedding <=> %s::vector LIMIT %s""",
            [query, *params, query, limit],
        ).fetchall()
