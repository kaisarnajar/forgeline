"""Long-term memories in the database. Every read and change is limited to the scopes it is given."""

import threading
from datetime import datetime, timezone

import httpx
import psycopg

from backend import db, settings
from backend.embeddings import embed
from backend.model import ask_model
from backend.prompts import EXTRACT_PROMPT, MEMORY_BLOCK
from backend.research import parse_json
from backend.workspace import WORKSPACE

CATEGORIES = ("semantic", "episodic", "procedural")
CONTEXT_MESSAGES = 4  # earlier messages sent along, only to make sense of short replies
CONTEXT_CHARS = 500
COLUMNS = "id, scope, category, text, importance, source_chat, created_at, updated_at, last_accessed"
CANDIDATES = 10  # more than are used, so scoring can promote a less similar but important memory
DECAY = 0.995
RELEVANCE_WEIGHT = 3


def current_scopes() -> list[str]:
    """The user's own memories, and this workspace's."""
    return ["user", f"workspace:{WORKSPACE}"]


def as_vector(numbers: list[float]) -> str:
    """A vector as pgvector's text form, so no extra library is needed."""
    return "[" + ",".join(str(number) for number in numbers) + "]"


def log(
    connection: psycopg.Connection, scope: str, op: str, actor: str, memory_id: int | None = None,
    old_text: str | None = None, new_text: str | None = None, source_chat: str | None = None,
) -> None:
    connection.execute(
        """INSERT INTO memory_events (memory_id, scope, op, old_text, new_text, actor, source_chat)
           VALUES (%s, %s, %s, %s, %s, %s, %s)""",
        (memory_id, scope, op, old_text, new_text, actor, source_chat),
    )


def add(
    scope: str, category: str, text: str, importance: float, actor: str, source_chat: str | None = None
) -> int:
    """Save a new memory and log it; returns its id."""
    [vector] = embed([text], "document")  # before the connection: no network call inside a transaction
    with db.connect() as connection:
        row = connection.execute(
            """INSERT INTO memories (scope, category, text, embedding, embed_model, importance, source_chat)
               VALUES (%s, %s, %s, %s::vector, %s, %s, %s) RETURNING id""",
            (scope, category, text, as_vector(vector), settings.get("embedding_model"), importance, source_chat),
        ).fetchone()
        log(connection, scope, "ADD", actor, row["id"], new_text=text, source_chat=source_chat)
    return row["id"]


def update(scopes: list[str], memory_id: int, text: str, actor: str, source_chat: str | None = None) -> bool:
    """Replace a memory's text in place, keeping the old text in the log; False if it isn't in these scopes."""
    [vector] = embed([text], "document")
    with db.connect() as connection:
        old = connection.execute(
            "SELECT scope, text FROM memories WHERE id = %s AND scope = ANY(%s) FOR UPDATE", (memory_id, scopes)
        ).fetchone()
        if old is None:
            return False
        connection.execute(
            """UPDATE memories SET text = %s, embedding = %s::vector, embed_model = %s, updated_at = now()
               WHERE id = %s""",
            (text, as_vector(vector), settings.get("embedding_model"), memory_id),
        )
        log(connection, old["scope"], "UPDATE", actor, memory_id, old["text"], text, source_chat)
    return True


def delete(scopes: list[str], memory_id: int, actor: str) -> bool:
    """Delete a memory and log it; False if it isn't in these scopes."""
    with db.connect() as connection:
        old = connection.execute(
            "DELETE FROM memories WHERE id = %s AND scope = ANY(%s) RETURNING scope, text", (memory_id, scopes)
        ).fetchone()
        if old is None:
            return False
        log(connection, old["scope"], "DELETE", actor, memory_id, old_text=old["text"])
    return True


def search(scopes: list[str], vector: list[float], limit: int) -> list[dict]:
    """The nearest memories, each with its similarity (1 is the same meaning)."""
    query = as_vector(vector)
    with db.connect() as connection:
        # Only vectors from the current model: another model's numbers can't be compared.
        return connection.execute(
            f"""SELECT {COLUMNS}, 1 - (embedding <=> %s::vector) AS similarity FROM memories
                WHERE scope = ANY(%s) AND embed_model = %s
                ORDER BY embedding <=> %s::vector LIMIT %s""",
            (query, scopes, settings.get("embedding_model"), query, limit),
        ).fetchall()


def listing(scopes: list[str]) -> list[dict]:
    """Every memory in these scopes, newest first, without the vectors."""
    with db.connect() as connection:
        return connection.execute(
            f"SELECT {COLUMNS} FROM memories WHERE scope = ANY(%s) ORDER BY created_at DESC", (scopes,)
        ).fetchall()


def recall(text: str, scopes: list[str]) -> list[dict]:
    """The best memories for a message: the closest candidates, ranked, cut to memory_top_k."""
    [vector] = embed([text], "query")
    return rank(search(scopes, vector, CANDIDATES))[: settings.get("memory_top_k")]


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


def touch(scopes: list[str], ids: list[int]) -> None:
    """Mark memories as just used, for recency."""
    with db.connect() as connection:
        connection.execute(
            "UPDATE memories SET last_accessed = now() WHERE id = ANY(%s) AND scope = ANY(%s)", (ids, scopes)
        )


def memory_block(recalled: list[dict]) -> str:
    lines = []
    for memory in recalled:
        label = "Standing instruction: " if memory["category"] == "procedural" else ""
        lines.append(f"- {label}{memory['text']} ({memory['updated_at']:%Y-%m-%d})")
    return MEMORY_BLOCK.format(memories="\n".join(lines))


def has_memories(scopes: list[str]) -> bool:
    with db.connect() as connection:
        return connection.execute(
            "SELECT EXISTS (SELECT 1 FROM memories WHERE scope = ANY(%s))", (scopes,)
        ).fetchone()["exists"]


def add_to_message(message: dict, text: str, turn: dict) -> str:
    """Append the best memories for text to the message, for this model call only; returns a note if it failed."""
    scopes = current_scopes()
    if not settings.get("memory") or not has_memories(scopes):
        return ""
    try:
        recalled = recall(text, scopes)
    except httpx.HTTPError:
        return f"Memory skipped for this message: can't reach the embedding model at {settings.get('embedding_url')}."
    if not recalled:
        return ""
    message["content"] += "\n\n" + memory_block(recalled)
    touch(scopes, [memory["id"] for memory in recalled])
    turn["memories"] = [
        {"text": m["text"], "category": m["category"], "score": m["score"], "scores": m["scores"]} for m in recalled
    ]
    return ""


def extract(text: str, context: str, steps: list[dict]) -> list[dict]:
    """Facts worth remembering from the user's message: [{fact, category, importance, scope}]; [] if none."""
    prompt_input = f"Earlier turns:\n{context or '(none)'}\n\nThe user's new message:\n{text}"
    reply = parse_json(ask_model(EXTRACT_PROMPT, prompt_input, steps, "extract", temperature=0)) or {}
    facts = reply.get("facts")
    if not isinstance(facts, list):
        return []
    return [fact for fact in map(checked_fact, facts) if fact]


def checked_fact(item) -> dict | None:
    """One extracted fact in the expected shape, or None if the model got it wrong."""
    if not isinstance(item, dict):
        return None
    fact, importance = item.get("fact"), item.get("importance")
    if not isinstance(fact, str) or not fact.strip() or not isinstance(importance, (int, float)):
        return None
    if item.get("category") not in CATEGORIES or item.get("scope") not in ("user", "workspace"):
        return None
    importance = min(max(float(importance), 0.0), 1.0)
    return {"fact": fact.strip(), "category": item["category"], "importance": importance, "scope": item["scope"]}


def remember_later(messages: list[dict], chat_id: str, steps: list[dict]) -> None:
    """Save facts from the user's latest message in a background thread, so the reply never waits for it."""
    if not settings.get("memory"):
        return
    earlier = [m for m in messages[-1 - CONTEXT_MESSAGES:-1] if m["role"] in ("user", "assistant")]
    context = "\n".join(f"{m['role']}: {m['content'][:CONTEXT_CHARS]}" for m in earlier)
    args = (messages[-1]["content"], context, chat_id, steps)
    threading.Thread(target=remember, args=args, daemon=True).start()


def remember(text: str, context: str, chat_id: str, steps: list[dict]) -> None:
    """Extract facts from text, which must be the user's own words, and save them."""
    try:
        for fact in extract(text, context, steps):
            scope = "user" if fact["scope"] == "user" else current_scopes()[1]
            add(scope, fact["category"], fact["fact"], fact["importance"], "extractor", chat_id)
    except (httpx.HTTPError, psycopg.Error):
        pass  # a failed write loses this message's facts, never the chat
