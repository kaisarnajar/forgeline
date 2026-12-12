"""The write path: facts from the user's own words, saved as memories after the reply."""

import threading

import httpx
import psycopg

from backend import settings
from backend.memories import add, current_scopes
from backend.model import ask_model
from backend.prompts import EXTRACT_PROMPT
from backend.research import parse_json

CATEGORIES = ("semantic", "episodic", "procedural")
CONTEXT_MESSAGES = 4  # earlier messages sent along, only to make sense of short replies
CONTEXT_CHARS = 500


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
