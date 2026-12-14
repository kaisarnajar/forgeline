"""Search over the document index: the chunks nearest a question, and the chunks that share its words."""

import json
import re
from concurrent.futures import ThreadPoolExecutor
from itertools import product

from backend import db, settings
from backend.chunking import tokens
from backend.embeddings import embed
from backend.memories import as_vector
from backend.model import compress_at
from backend.web import frame
from backend.workspace import WORKSPACE

COLUMNS = "id, path, source, start_line, end_line, page, symbol, section, kind, text, flagged, safe_score"
RRF_K = 60  # damps the top ranks, so a chunk both searches like beats one only a single search loves
SEARCH_RESULT_CAP = 3000  # tokens; about rag_top_k chunks with their source lines
ANSWER_RESERVE = 500  # tokens kept free for the reply
WORD = re.compile(r"\w+(?:-\w+)*")  # keeps codes like E-4012 whole; a leading "-" would mean NOT to Postgres


def search_docs_call(arguments: str, messages: list[dict], tools: list[dict]) -> str:
    """The search_docs tool as the agent loop runs it, with the room the conversation leaves."""
    try:
        args = json.loads(arguments or "{}")
        query = str(args["query"]).strip()
        path, file_pattern = str(args.get("path") or ""), str(args.get("file_pattern") or "")
    except (json.JSONDecodeError, KeyError, TypeError, AttributeError):
        query = ""
    if not query:
        return 'Error: give a query, e.g. {"query": "leave carry-over rules"}.'
    return search_docs(query, path, file_pattern, context_room(messages, tools))


def context_room(messages: list[dict], tools: list[dict]) -> int:
    """Tokens a search result may take: the window minus the prompt so far and the reply, at most the cap."""
    used = tokens(json.dumps(messages, default=str)) + tokens(json.dumps(tools))
    return min(SEARCH_RESULT_CAP, compress_at() - used - ANSWER_RESERVE)


def search_docs(query: str, path: str = "", file_pattern: str = "", room: int = SEARCH_RESULT_CAP) -> str:
    """The best chunks for the query, best first, as many as fit the room (at least one), framed as data."""
    if not settings.get("rag"):
        return "Document search is off in Settings."
    found = hybrid(query, path, file_pattern)[:settings.get("rag_top_k")]
    if not found:
        return f"No indexed chunks match {query!r}."
    results, used = [], 0
    for n, chunk in enumerate(found, start=1):
        result = f"[{n}] {source_line(chunk)}\n{chunk['text']}"
        if results and used + tokens(result) > room:
            break
        results.append(result)
        used += tokens(result)
    note = ""
    if len(results) < len(found):
        note = f"({len(results)} of {len(found)} results; the rest didn't fit the context.)\n"
    return note + frame("document", "the workspace's indexed files", "\n\n".join(results))


def source_line(chunk: dict) -> str:
    """Where a chunk is from: path:12-40 for text and code, path p.4 for pages, then its symbol or section."""
    if chunk["page"]:
        where = f"{chunk['path']} p.{chunk['page']}"
    else:
        where = f"{chunk['path']}:{chunk['start_line']}-{chunk['end_line']}"
    name = chunk["symbol"] or chunk["section"]
    return f"{where} {name}" if name else where


def hybrid(question: str, path: str | None = None, file_pattern: str = "") -> list[dict]:
    """Meaning search and word search run together, merged into one list, best first."""
    with ThreadPoolExecutor(max_workers=2) as pool:
        nearest = pool.submit(dense_for, question, path, file_pattern)
        matching = pool.submit(keyword, question, path, file_pattern)
        dense_rows, keyword_rows = nearest.result(), matching.result()
    minimum = settings.get("rag_min_similarity") / 100
    dense_rows = [row for row in dense_rows if row["similarity"] >= minimum]
    return fuse({"dense": dense_rows, "keyword": keyword_rows})


def dense_for(question: str, path: str | None, file_pattern: str = "") -> list[dict]:
    """Embed the question and search by meaning; one function, so both steps run in the same thread."""
    return dense(embed([question], "query")[0], path, file_pattern)


def fuse(lists: dict[str, list[dict]]) -> list[dict]:
    """Reciprocal Rank Fusion: each chunk scores the sum of 1 / (60 + rank) over the lists it is in."""
    fused: dict[int, dict] = {}
    for name, rows in lists.items():
        for rank, row in enumerate(rows, start=1):
            chunk = fused.setdefault(row["id"], row | {"score": 0.0, "ranks": {}})
            chunk["score"] += 1 / (RRF_K + rank)
            chunk["ranks"][name] = rank
    return sorted(fused.values(), key=lambda chunk: chunk["score"], reverse=True)


def dense(vector: list[float], path: str | None = None, file_pattern: str = "", limit: int = 50) -> list[dict]:
    """The chunks nearest the query vector, best first, each with its similarity (1 is the same meaning)."""
    query = as_vector(vector)
    conditions, params = filters(path, file_pattern)
    with db.connect() as connection:
        # Without this the index walk stops after about 40 chunks, so a narrow filter could return only a few.
        connection.execute("SET LOCAL hnsw.iterative_scan = strict_order")
        return connection.execute(
            f"""SELECT {COLUMNS}, 1 - (embedding <=> %s::vector) AS similarity FROM chunks
                WHERE {conditions}
                ORDER BY embedding <=> %s::vector LIMIT %s""",
            [query, *params, query, limit],
        ).fetchall()


def keyword(question: str, path: str | None = None, file_pattern: str = "", limit: int = 50) -> list[dict]:
    """The chunks sharing the question's words, best first; catches exact codes and names that dense search misses."""
    words = [word for word in WORD.findall(question) if word.lower() != "or"]
    if not words:
        return []
    # Any word may match, so a chunk needn't hold the whole question; holding more of it ranks higher.
    query = " or ".join(words)
    conditions, params = filters(path, file_pattern)
    with db.connect() as connection:
        return connection.execute(
            f"""SELECT {COLUMNS}, ts_rank(keywords, websearch_to_tsquery('english', %s)) AS rank FROM chunks
                WHERE {conditions} AND keywords @@ websearch_to_tsquery('english', %s)
                ORDER BY rank DESC LIMIT %s""",
            [query, *params, query, limit],
        ).fetchall()


def filters(path: str | None, file_pattern: str = "") -> tuple[str, list]:
    """The WHERE conditions both searches share: workspace, current model, path and pattern, safe chunks only."""
    conditions = ["workspace = %s", "embed_model = %s"]
    params: list = [str(WORKSPACE), settings.get("embedding_model")]
    if path:
        folder = path.strip("/")
        conditions.append("(path = %s OR starts_with(path, %s))")
        params += [folder, folder + "/"]
    if file_pattern:
        conditions.append("path LIKE ANY(%s)")
        params.append(like_patterns(file_pattern))
    if settings.get("rag_classifier"):
        conditions.append("(safe_score IS NULL OR safe_score >= %s)")
        params.append(settings.get("rag_unsafe_below"))
    return " AND ".join(conditions), params


def like_patterns(glob: str) -> list[str]:
    """A glob as SQL LIKE patterns, one per way of reading each "**/" (there or left out), as search_files does."""
    first, *rest = glob.split("**/")
    patterns = []
    for kept in product(["**/", ""], repeat=len(rest)):
        pattern = first + "".join(k + piece for k, piece in zip(kept, rest))
        escaped = pattern.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        patterns.append(escaped.replace("*", "%").replace("?", "_"))
    return patterns
