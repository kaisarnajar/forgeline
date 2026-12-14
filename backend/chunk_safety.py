"""Scores document chunks for hidden instructions aimed at the AI, before search can use them."""

import httpx

from backend import db, settings
from backend.model import ask_model, parse_json
from backend.prompts import CHUNK_SAFETY_PROMPT
from backend.workspace import WORKSPACE

CHUNKS_PER_CALL = 10
UNCHECKED_PER_SCAN = 50  # bounds the side-model calls one scan can make


def safety_scores(chunks: list[dict]) -> list[float | None]:
    """A 0-100 safe score per chunk; None when it isn't checked (classifier off or side model down)."""
    if not settings.get("rag_classifier"):
        return [None] * len(chunks)
    scores = stored_scores([chunk["hash"] for chunk in chunks])
    new = {}
    for chunk in chunks:
        if chunk["hash"] not in scores:
            new[chunk["hash"]] = chunk["text"]
    hashes = list(new)
    for start in range(0, len(hashes), CHUNKS_PER_CALL):
        batch = hashes[start:start + CHUNKS_PER_CALL]
        scores.update(score_batch(batch, [new[h] for h in batch]))
    return [scores.get(chunk["hash"]) for chunk in chunks]


def score_unchecked() -> None:
    """Score chunks indexed while the side model was down."""
    if not settings.get("rag_classifier"):
        return
    with db.connect() as connection:
        rows = connection.execute(
            """SELECT DISTINCT text_hash, text FROM chunks WHERE workspace = %s AND safe_score IS NULL LIMIT %s""",
            (str(WORKSPACE), UNCHECKED_PER_SCAN),
        ).fetchall()
    chunks = [{"hash": row["text_hash"], "text": row["text"]} for row in rows]
    with db.connect() as connection:
        for chunk, score in zip(chunks, safety_scores(chunks)):
            if score is not None:
                connection.execute(
                    "UPDATE chunks SET safe_score = %s WHERE workspace = %s AND text_hash = %s AND safe_score IS NULL",
                    (score, str(WORKSPACE), chunk["hash"]),
                )


def stored_scores(hashes: list[str]) -> dict[str, float]:
    with db.connect() as connection:
        rows = connection.execute(
            """SELECT DISTINCT ON (text_hash) text_hash, safe_score FROM chunks
               WHERE workspace = %s AND text_hash = ANY(%s) AND safe_score IS NOT NULL""",
            (str(WORKSPACE), hashes),
        ).fetchall()
    return {row["text_hash"]: row["safe_score"] for row in rows}


def score_batch(hashes: list[str], texts: list[str]) -> dict[str, float]:
    """Scores for one call's chunks; any the model can't score are left out, to be checked later."""
    pieces = "\n\n".join(f"<piece {number}>\n{text}\n</piece {number}>" for number, text in enumerate(texts, start=1))
    try:
        reply = parse_json(ask_model(CHUNK_SAFETY_PROMPT, pieces, [], "chunk_safety", temperature=0)) or {}
    except httpx.HTTPError:
        return {}
    scores = {}
    for number, text_hash in enumerate(hashes, start=1):
        score = reply.get(str(number))
        if isinstance(score, (int, float)) and 0 <= score <= 100:
            scores[text_hash] = float(score)
    return scores
