"""Plain document answers: retrieve the best chunks, then answer only from them, with citations."""

import time
from collections.abc import Generator

from backend import doc_search, settings
from backend.chunking import tokens
from backend.compaction import describe_message
from backend.doc_search import ANSWER_RESERVE, SEARCH_RESULT_CAP, SHOWN_IN_INSPECT, brief, source_line
from backend.model import ask_model, compress_at, stream_model
from backend.prompts import ASK_PROMPT, REWRITE_PROMPT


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
    for kind, piece in stream_model(request, steps, [], "ask"):
        if kind in ("text", "reasoning", "usage"):
            yield {kind: piece}


def rewrite(question: str, history: list[dict], steps: list[dict]) -> str:
    """A follow-up as a standalone query, from the last 6 messages; empty history or a bad reply keeps it as is."""
    context = "\n\n".join(describe_message(message) for message in history[-6:])
    query = ask_model(REWRITE_PROMPT, f"Conversation:\n\n{context}\n\nFollow-up: {question}", steps, "rewrite", temperature=0)
    return query.strip() or question
