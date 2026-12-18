"""Search over the document index: the chunks nearest a question, and the chunks that share its words."""

import json
import re
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from itertools import product

import httpx

from backend import db, settings
from backend.rag import events as rag_events
from backend.rag.chunking import tokens
from backend.embeddings import embed
from backend.memories import as_vector
from backend.model import ask_model, compress_at, parse_json
from backend.prompts import HYDE_PROMPT, RERANK_PROMPT
from backend.web import INJECTION, frame
from backend.workspace import WORKSPACE

COLUMNS = (
    "id, path, source, start_line, end_line, page, symbol, section, kind, text, flagged, safe_score, "
    "file_mtime, file_hash"
)
RRF_K = 60  # damps the top ranks, so a chunk both searches like beats one only a single search loves
SEARCH_RESULT_CAP = 3000  # tokens; about rag_top_k chunks with their source lines
ANSWER_RESERVE = 500  # tokens kept free for the reply
SHOWN_IN_INSPECT = 10  # of each ranked list
RERANK_CANDIDATES = 20  # the fused top the side model scores
RERANK_CHARS = 800  # per chunk: the side model's window is small
QUERY_CACHE_SIZE = 256  # vectors of repeated questions; the model is part of the key

# (embedding model, text) -> its query vector. Searches run in parallel, hence the lock.
query_vectors: OrderedDict[tuple[str, str], list[float]] = OrderedDict()
query_lock = threading.Lock()
WORD = re.compile(r"\w+(?:-\w+)*")  # keeps codes like E-4012 whole; a leading "-" would mean NOT to Postgres


def search_docs_call(arguments: str, messages: list[dict], tools: list[dict], steps: list[dict]) -> str:
    """The search_docs tool as the agent loop runs it, with the room the conversation leaves."""
    try:
        args = json.loads(arguments or "{}")
        query = str(args["query"]).strip()
        path, file_pattern = str(args.get("path") or ""), str(args.get("file_pattern") or "")
    except (json.JSONDecodeError, KeyError, TypeError, AttributeError):
        query = ""
    if not query:
        return 'Error: give a query, e.g. {"query": "leave carry-over rules"}.'
    return search_docs(query, path, file_pattern, context_room(messages, tools), steps)


def context_room(messages: list[dict], tools: list[dict]) -> int:
    """Tokens a search result may take: the window minus the prompt so far and the reply, at most the cap."""
    used = tokens(json.dumps(messages, default=str)) + tokens(json.dumps(tools))
    return min(SEARCH_RESULT_CAP, compress_at() - used - ANSWER_RESERVE)


def search_docs(
    query: str, path: str = "", file_pattern: str = "", room: int = SEARCH_RESULT_CAP, steps: list[dict] | None = None
) -> str:
    """The best chunks for the query, best first, as many as fit the room (at least one), framed as data."""
    if not settings.get("rag"):
        return "Document search is off in Settings."
    started = time.monotonic()
    record = {"query": query, "path": path, "file_pattern": file_pattern, "room": room, "at": time.time()}
    fused = hybrid(query, path, file_pattern, record, steps)
    found = fused[:settings.get("rag_top_k")]
    results, used = [], 0
    for n, chunk in enumerate(found, start=1):
        result = f"[{n}] {source_line(chunk)}\n{chunk['text']}"
        if results and used + tokens(result) > room:
            break
        results.append(result)
        used += tokens(result)
    record.update(
        fused=[brief(chunk, "score") for chunk in fused[:SHOWN_IN_INSPECT]],
        chunks=[brief(chunk, "score") for chunk in found[:len(results)]],
        found=len(found), tokens=used, total_ms=milliseconds(started),
    )
    top = record["rerank"][0]["rerank"] if record.get("rerank") else (
        record["fused"][0]["score"] if record["fused"] else None
    )
    rag_events.record("search", {
        "ms": record["total_ms"], "top": top, "results": len(results), "found": len(found),
        "cache_hit": bool(record.get("embed_cache")),
    })
    if steps is not None:
        steps.append({"search": record})
    if not found:
        return f"No indexed chunks match {query!r}."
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


def hybrid(
    question: str, path: str | None = None, file_pattern: str = "",
    record: dict | None = None, steps: list[dict] | None = None,
) -> list[dict]:
    """Meaning search and word search run together, merged into one list, best first; record gets the details."""
    record = {} if record is None else record
    with ThreadPoolExecutor(max_workers=2) as pool:
        nearest = pool.submit(dense_for, question, path, file_pattern, record, steps)
        matching = pool.submit(keyword_for, question, path, file_pattern, record)
        dense_rows, keyword_rows = nearest.result(), matching.result()
    dense_rows = screened(dense_rows, record)
    keyword_rows = screened(keyword_rows, record)
    minimum = settings.get("rag_min_similarity") / 100
    strong = [row for row in dense_rows if row["similarity"] >= minimum]
    record.update(
        dense=[brief(row, "similarity") for row in dense_rows[:SHOWN_IN_INSPECT]],
        keyword=[brief(row, "rank") for row in keyword_rows[:SHOWN_IN_INSPECT]],
        too_weak=len(dense_rows) - len(strong),
    )
    fused = fuse({"dense": strong, "keyword": keyword_rows})
    if settings.get("rag_rerank"):
        return rerank(question, fused, record, steps)
    return fused


def rerank(question: str, chunks: list[dict], record: dict, steps: list[dict] | None) -> list[dict]:
    """The fused top 20 in the side model's 0–3 order; a bad reply keeps the RRF order."""
    candidates = chunks[:RERANK_CANDIDATES]
    if len(candidates) < 2:
        return chunks
    started = time.monotonic()
    listed = "\n\n".join(
        f"[{n}] {source_line(chunk)}\n{chunk['text'][:RERANK_CHARS]}" for n, chunk in enumerate(candidates, 1)
    )
    reply = ask_model(
        RERANK_PROMPT, f"Question: {question}\n\n{listed}", steps if steps is not None else [], "rerank", temperature=0
    )
    scores = scores_from(reply, len(candidates))
    record["rerank_ms"] = milliseconds(started)
    if scores is None:
        record["rerank_failed"] = True
        return chunks
    ranked = [
        chunk | {"rerank": score}
        for chunk, score in sorted(zip(candidates, scores), key=lambda pair: pair[1], reverse=True)
    ]
    record["rerank"] = [brief(chunk, "rerank") for chunk in ranked[:SHOWN_IN_INSPECT]]
    return ranked + chunks[RERANK_CANDIDATES:]


def scores_from(reply: str, count: int) -> list[int] | None:
    """The count scores (0–3) in a reranker reply, or None if it isn't what was asked for."""
    data = parse_json(reply)
    scores = data.get("scores") if isinstance(data, dict) else None
    if not isinstance(scores, list) or len(scores) != count:
        return None
    if any(isinstance(score, bool) or not isinstance(score, (int, float)) or not 0 <= score <= 3 for score in scores):
        return None
    return [int(score) for score in scores]


def screened(rows: list[dict], record: dict) -> list[dict]:
    """Drop chunks the classifier scored unsafe, and quarantine text that reads as an attack now."""
    kept = []
    for row in rows:
        score = row["safe_score"]
        if settings.get("rag_classifier") and score is not None and score < settings.get("rag_unsafe_below"):
            continue
        found = INJECTION.search(row["text"])
        if found:
            phrase = " ".join(found.group().split())
            note = (
                f"Quarantined: {source_line(row)} contains text that tries to give an AI agent instructions "
                f'("{phrase}"), so its content was withheld.'
            )
            row = row | {"text": note, "quarantined": True}
            record.setdefault("quarantined", []).append(source_line(row))
        kept.append(row)
    return kept


def dense_for(
    question: str, path: str | None, file_pattern: str = "", record: dict | None = None,
    steps: list[dict] | None = None,
) -> list[dict]:
    """Embed the question and search by meaning; one function, so both steps run in the same thread."""
    record = {} if record is None else record
    started = time.monotonic()
    draft = hyde(question, record, steps) if settings.get("rag_hyde") else ""
    text = draft or question
    if settings.get("rag_query_cache"):
        vector = query_vector(text, record)
    else:
        vector = embed([text], "query")[0]
    record["embed_ms"] = milliseconds(started)
    started = time.monotonic()
    rows = dense(vector, path, file_pattern)
    record["dense_ms"] = milliseconds(started)
    return rows


def query_vector(text: str, record: dict) -> list[float]:
    """The text's query vector, from the cache when the same model embedded that exact text before."""
    key = (settings.get("embedding_model"), text)
    with query_lock:
        if key in query_vectors:
            query_vectors.move_to_end(key)  # recently used, so it's kept longest
            record["embed_cache"] = True
            return query_vectors[key]
    vector = embed([text], "query")[0]
    with query_lock:
        query_vectors[key] = vector
        query_vectors.move_to_end(key)
        while len(query_vectors) > QUERY_CACHE_SIZE:
            query_vectors.popitem(last=False)
    return vector


def hyde(question: str, record: dict, steps: list[dict] | None) -> str:
    """A short hypothetical answer to embed instead of the question; empty if it can't be written."""
    started = time.monotonic()
    try:
        draft = ask_model(HYDE_PROMPT, question, steps if steps is not None else [], "hyde", temperature=0).strip()
    except httpx.HTTPError:
        record["hyde_failed"] = True
        return ""
    record["hyde_ms"] = milliseconds(started)
    record["hyde"] = draft
    return draft


def keyword_for(question: str, path: str | None, file_pattern: str, record: dict) -> list[dict]:
    started = time.monotonic()
    rows = keyword(question, path, file_pattern)
    record["keyword_ms"] = milliseconds(started)
    return rows


def brief(chunk: dict, score: str) -> dict:
    """A chunk as Inspect lists it: where it's from and one score, plus its ranks once fused."""
    shown = {"source": source_line(chunk), score: round(chunk[score], 4)}
    if "ranks" in chunk:
        shown["ranks"] = chunk["ranks"]
    return shown


def milliseconds(started: float) -> int:
    return round((time.monotonic() - started) * 1000)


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
