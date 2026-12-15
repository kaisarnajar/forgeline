"""Plain document answers: retrieve the best chunks, then answer only from them, with citations."""

import re
import time
from collections.abc import Generator

from backend import doc_search, settings
from backend.chunking import tokens
from backend.compaction import describe_message
from backend.doc_search import ANSWER_RESERVE, SEARCH_RESULT_CAP, SHOWN_IN_INSPECT, brief, source_line
from backend.model import ask_model, compress_at, stream_model
from backend.prompts import ASK_PROMPT, REWRITE_PROMPT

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
    }
    if query != question:
        record["rewrite"] = query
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
    if chosen:
        yield {"citations": citation_info(answer, chosen)}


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
