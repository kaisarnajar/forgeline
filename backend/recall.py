"""The read path: the best memories for a message, added to it before the model replies."""

import json
import time
from datetime import datetime, timezone

import httpx

from backend import settings
from backend.embeddings import embed
from backend.memories import current_scopes, gives_orders, has_memories, search, touch
from backend.prompts import MEMORY_BLOCK

CANDIDATES = 10  # more than are used, so scoring can promote a less similar but important memory
DECAY = 0.995
RELEVANCE_WEIGHT = 3


def recall(text: str, scopes: list[str]) -> tuple[list[dict], list[dict]]:
    """The best memories for a message, ranked and cut to memory_top_k; and the candidates left out for giving orders."""
    [vector] = embed([text], "query")
    candidates = search(scopes, vector, CANDIDATES)
    left_out = [memory for memory in candidates if gives_orders(memory["text"])]
    usable = [memory for memory in candidates if not gives_orders(memory["text"])]
    return rank(usable)[: settings.get("memory_top_k")], left_out


def scaled(values: list[float]) -> list[float]:
    """Min-max to 0..1, so no score outweighs the others by its range; all equal counts as 0."""
    low, high = min(values), max(values)
    if high == low:
        return [0.0] * len(values)
    return [(value - low) / (high - low) for value in values]


def rank(candidates: list[dict]) -> list[dict]:
    """Best first by relevance (weighted), recency and importance; each memory keeps its three scores."""
    if not candidates:
        return []
    now = datetime.now(timezone.utc)
    raw = {
        "relevance": [memory["similarity"] for memory in candidates],
        "recency": [DECAY ** ((now - memory["last_accessed"]).total_seconds() / 3600) for memory in candidates],
        "importance": [memory["importance"] for memory in candidates],
    }
    scores = {name: scaled(values) for name, values in raw.items()}
    for index, memory in enumerate(candidates):
        memory["scores"] = {name: values[index] for name, values in scores.items()}
        parts = memory["scores"]
        memory["score"] = RELEVANCE_WEIGHT * parts["relevance"] + parts["recency"] + parts["importance"]
    return sorted(candidates, key=lambda memory: memory["score"], reverse=True)


def memory_block(recalled: list[dict]) -> str:
    lines = []
    for memory in recalled:
        label = "Standing instruction: " if memory["category"] == "procedural" else ""
        lines.append(f"- {label}{memory['text']} ({memory['updated_at']:%Y-%m-%d})")
    return MEMORY_BLOCK.format(memories="\n".join(lines))

def search_memory(arguments: str) -> str:
    """The search_memory tool: the best memories for the model's query, framed like recalled ones."""
    try:
        query = str(json.loads(arguments or "{}")["query"]).strip()
    except (json.JSONDecodeError, KeyError, TypeError):
        query = ""
    if not query:
        return 'Error: give a query, e.g. {"query": "how the user deploys"}.'
    scopes = current_scopes()
    if not settings.get("memory"):
        return "Memory is off."
    if not has_memories(scopes):
        return "No memories match."
    try:
        recalled, _ = recall(query, scopes)
    except httpx.HTTPError:
        return f"Error: can't reach the embedding model at {settings.get('embedding_url')}."
    if not recalled:
        return "No memories match."
    touch(scopes, [memory["id"] for memory in recalled])
    return memory_block(recalled)


def add_to_message(message: dict, text: str, turn: dict) -> str:
    """Append the best memories for text to the message, for this model call only; returns a note if it failed."""
    scopes = current_scopes()
    if not settings.get("memory") or not has_memories(scopes):
        return ""
    started = time.monotonic()
    try:
        recalled, left_out = recall(text, scopes)
    except httpx.HTTPError:
        return f"Memory skipped for this message: can't reach the embedding model at {settings.get('embedding_url')}."
    turn["memories_left_out"] = [memory["text"] for memory in left_out]
    if not recalled:
        return ""
    message["content"] += "\n\n" + memory_block(recalled)
    touch(scopes, [memory["id"] for memory in recalled])
    turn["memories"] = [
        {"id": m["id"], "text": m["text"], "category": m["category"], "score": m["score"], "scores": m["scores"]}
        for m in recalled
    ]
    turn["recall_ms"] = round((time.monotonic() - started) * 1000)
    return ""
