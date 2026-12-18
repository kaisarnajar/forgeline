"""Plain document answers: retrieve the best chunks, then answer only from them, with citations."""

import re
import threading
import time
from collections import OrderedDict
from collections.abc import Generator
from itertools import count

from backend import db, settings
from backend.rag import events as rag_events
from backend.rag import search as doc_search
from backend.rag.chunking import tokens
from backend.compaction import describe_message
from backend.rag.search import ANSWER_RESERVE, SEARCH_RESULT_CAP, SHOWN_IN_INSPECT, brief, source_line
from backend.embeddings import embed
from backend.model import ask_model, compress_at, stream_model
from backend.prompts import ASK_PROMPT, REWRITE_PROMPT
from backend.workspace import WORKSPACE

CACHE_SECONDS = 300  # an answer is reused only for 5 minutes
CACHE_SIMILARITY = 0.90
CACHE_SIZE = 50
REFUSAL_TEXT = "I do not know based on the indexed files."

# id -> a past /ask answer. Only this pipeline is cached; normal chat with tools is not.
answers: OrderedDict[int, dict] = OrderedDict()
answers_lock = threading.Lock()
answer_ids = count(1)


def question_vector(question: str, record: dict) -> list[float]:
    if settings.get("rag_query_cache"):
        return doc_search.query_vector(question, record)
    return embed([question], "query")[0]


def cached_answer(question: str, vector: list[float]) -> dict | None:
    """A recent answer to a near-identical question whose cited files haven't changed."""
    now = time.monotonic()
    best, best_score = None, CACHE_SIMILARITY
    with answers_lock:
        entries = list(answers.values())
    for entry in entries:
        if now - entry["created"] > CACHE_SECONDS:
            forget(entry["id"])
            continue
        if entry["workspace"] != str(WORKSPACE) or entry["model"] != settings.get("embedding_model"):
            continue
        if numbers(entry["question"]) != numbers(question):
            continue
        score = similarity(entry["vector"], vector)
        if score >= best_score and files_unchanged(entry["files"]):
            best, best_score = entry, score
        elif score >= best_score:
            forget(entry["id"])  # a cited file changed
    if best:
        with answers_lock:
            answers.move_to_end(best["id"])
        return best
    return None


def remember_answer(question: str, vector: list[float], answer: str, citations: dict, chunks: list[dict]) -> None:
    entry = {
        "id": next(answer_ids),
        "question": question,
        "vector": vector,
        "workspace": str(WORKSPACE),
        "model": settings.get("embedding_model"),
        "answer": answer,
        "citations": citations,
        "files": {chunk["path"]: chunk["file_hash"] for chunk in chunks},
        "created": time.monotonic(),
    }
    with answers_lock:
        answers[entry["id"]] = entry
        while len(answers) > CACHE_SIZE:
            answers.popitem(last=False)


def forget(answer_id: int) -> None:
    with answers_lock:
        answers.pop(answer_id, None)


def numbers(text: str) -> list[str]:
    """The numbers and codes in a question, so 2025 and 2026 never share an answer."""
    return sorted(set(re.findall(r"[\w-]*\d[\w-]*", text.lower())))


def similarity(a: list[float], b: list[float]) -> float:
    top = sum(x * y for x, y in zip(a, b))
    bottom = (sum(x * x for x in a) * sum(y * y for y in b)) ** 0.5
    return top / bottom if bottom else 0.0


def files_unchanged(files: dict[str, str]) -> bool:
    """Whether every cited file is still indexed with the same content hash."""
    if not files:
        return True
    with db.connect() as connection:
        rows = connection.execute(
            "SELECT path, file_hash FROM chunks WHERE workspace = %s AND path = ANY(%s)",
            (str(WORKSPACE), list(files)),
        ).fetchall()
    stored = {row["path"]: row["file_hash"] for row in rows}
    return all(stored.get(path) == file_hash for path, file_hash in files.items())



PLACE = re.compile(r"[\w./-]+\.[A-Za-z0-9]+(?::\d+(?:-\d+)?| p\.\d+)", re.IGNORECASE)
LOCATION = re.compile(
    r"^(?P<path>[\w./-]+?\.[A-Za-z0-9]+)(?::(?P<start>\d+)(?:-(?P<end>\d+))?| p\.(?P<page>\d+))$",
    re.IGNORECASE,
)


def run(question: str, steps: list[dict], history: list[dict] | None = None) -> Generator[dict, None, None]:
    """Answer a question from the indexed files; no tools, only the numbered sources."""
    if not settings.get("rag"):
        yield {"text": "Document search is off in Settings."}
        return
    started = time.monotonic()
    query = rewrite(question, history, steps) if history else question
    record = {
        "query": question, "path": "", "file_pattern": "",
        "room": min(SEARCH_RESULT_CAP, compress_at() - ANSWER_RESERVE),
        "at": time.time(),
    }
    if query != question:
        record["rewrite"] = query
    vector = None
    if settings.get("rag_semantic_cache"):
        vector = question_vector(query, record)
        cached = cached_answer(query, vector)
        if cached:
            record.update(
                path="", file_pattern="", dense=[], keyword=[], fused=[], chunks=[], found=0,
                too_weak=0, tokens=0, embed_ms=0, dense_ms=0, keyword_ms=0, total_ms=0,
                cached_question=cached["question"],
            )
            steps.append({"search": record})
            rag_events.record("ask", {
                "refused": cached["answer"].strip() == REFUSAL_TEXT,
                "citations": len(cached["citations"]["sources"]),
                "broken": len(cached["citations"]["bad"]),
                "cached": True,
            })
            yield {"cache": {"question": cached["question"]}}
            yield {"text": cached["answer"]}
            yield {"citations": cached["citations"]}
            return
    found = doc_search.hybrid(query, record=record, steps=steps)
    chosen, used = [], 0
    for chunk in found[: settings.get("rag_top_k")]:
        size = tokens(source_line(chunk) + chunk["text"])
        if chosen and used + size > record["room"]:
            break
        chosen.append(chunk)
        used += size
    sources = "\n\n".join(
        f"[{n}] {source_line(chunk)} (modified {chunk['file_mtime']:%Y-%m-%d})\n{chunk['text']}"
        for n, chunk in enumerate(chosen, 1)
    )
    record.update(
        fused=[brief(chunk, "score") for chunk in found[:SHOWN_IN_INSPECT]],
        chunks=[brief(chunk, "score") for chunk in chosen],
        found=len(found), tokens=used, total_ms=doc_search.milliseconds(started),
    )
    steps.append({"search": record})
    request = [
        {"role": "system", "content": ASK_PROMPT},
        {"role": "user", "content": f"Sources:\n\n{sources or '(none)'}\n\nQuestion: {question}"},
    ]
    answer = ""
    for kind, piece in stream_model(request, steps, [], "ask"):
        if kind == "text":
            answer += piece
        if kind in ("text", "reasoning", "usage"):
            yield {kind: piece}
    citations = citation_info(answer, chosen)
    if chosen:
        yield {"citations": citations}
        if settings.get("rag_semantic_cache"):
            remember_answer(query, vector, answer, citations, chosen)
    rag_events.record("ask", {
        "refused": answer.strip() == REFUSAL_TEXT,
        "citations": len(citations["sources"]),
        "broken": len(citations["bad"]),
        "cached": False,
    })


def citation_info(answer: str, chunks: list[dict]) -> dict:
    """The sources a reader may click, and the citations that don't match one of them."""
    return {
        "sources": [
            {"n": n, "source": source_line(chunk), "text": chunk["text"]} for n, chunk in enumerate(chunks, 1)
        ],
        "bad": bad_citations(answer, chunks),
    }


def bad_citations(answer: str, chunks: list[dict]) -> list[str]:
    """[n] for sources that weren't sent, and path:line or file p.N places that aren't one of them."""
    bad = [f"[{n}]" for n in dict.fromkeys(re.findall(r"\[(\d+)\]", answer)) if not 1 <= int(n) <= len(chunks)]
    bad += [place for place in dict.fromkeys(PLACE.findall(answer)) if not is_source(place, chunks)]
    return bad


def is_source(place: str, chunks: list[dict]) -> bool:
    """Whether a "path:10-20" or "file.pdf p.4" place is inside one of the sent chunks."""
    match = LOCATION.match(place)
    if not match:
        return False
    path = match["path"]
    for chunk in chunks:
        same_file = path == chunk["path"] or chunk["path"].endswith("/" + path)
        if not same_file:
            continue
        if match["page"]:
            if chunk["page"] == int(match["page"]):
                return True
        else:
            start = int(match["start"])
            if chunk["start_line"] and start >= chunk["start_line"] and int(match["end"] or start) <= chunk["end_line"]:
                return True
    return False


def rewrite(question: str, history: list[dict], steps: list[dict]) -> str:
    """A follow-up as a standalone query from the last 6 messages; an empty reply keeps it as is."""
    context = "\n\n".join(describe_message(message) for message in history[-6:])
    text = f"Conversation:\n\n{context}\n\nFollow-up: {question}"
    query = ask_model(REWRITE_PROMPT, text, steps, "rewrite", temperature=0)
    return query.strip() or question
