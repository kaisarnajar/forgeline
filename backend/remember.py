"""The write path: facts from the user's own words, saved as memories after the reply."""

import re
import threading

import httpx
import psycopg

from backend import settings
from backend.embeddings import embed
from backend.memories import add, current_scopes, delete, noop, search, update, withheld
from backend.model import ask_model
from backend.prompts import DECIDE_PROMPT, EXTRACT_PROMPT
from backend.research import parse_json

CATEGORIES = ("semantic", "episodic", "procedural")
CONTEXT_MESSAGES = 4  # earlier messages sent along, only to make sense of short replies
CONTEXT_CHARS = 500
NEIGHBOURS = 2  # closest stored memories the new fact is compared with
ADD = {"op": "ADD", "id": None, "text": ""}
SECRETS = [  # the prompt asks the model to skip these, but models still output them
    ("credential", re.compile(r"\b(password|passcode|passphrase|pin)\b\s*(is|:|=)\s*\S+", re.IGNORECASE)),
    ("credential", re.compile(r"\b(sk-|ghp_|gho_|github_pat_|AKIA|xox[abp]-)\S+")),
    ("credential", re.compile(r"\b[A-Za-z0-9_-]{32,}\b")),
    ("bank", re.compile(r"\b[A-Z]{2}\d{2}(?:\s?[A-Z0-9]){11,30}\b")),
    ("bank", re.compile(r"\baccount (number|no)\D{0,10}\d", re.IGNORECASE)),
    ("card", re.compile(r"\b\d(?:[ -]?\d){12,18}\b")),
    ("salary", re.compile(r"\b(salary|income|earns?)\b.{0,20}\d", re.IGNORECASE)),
]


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
            save(fact, scope, chat_id, steps)
    except (httpx.HTTPError, psycopg.Error):
        pass  # a failed write loses this message's facts, never the chat


def save(fact: dict, scope: str, chat_id: str, steps: list[dict]) -> None:
    """Add, update, delete or skip, by how the fact relates to the closest memories in its own scope."""
    kind = secret_kind(fact["fact"])
    if kind:
        withheld(scope, kind, chat_id)
        return
    [vector] = embed([fact["fact"]], "query")
    neighbours = search([scope], vector, NEIGHBOURS)
    decision = decide(fact["fact"], neighbours, steps) if neighbours else ADD
    if decision["op"] == "UPDATE":
        update([scope], decision["id"], decision["text"], "extractor", chat_id)
    elif decision["op"] == "DELETE":
        delete([scope], decision["id"], "extractor")
    elif decision["op"] == "NOOP":
        noop(scope, decision["id"], fact["fact"], "extractor", chat_id)
    else:
        add(scope, fact["category"], fact["fact"], fact["importance"], "extractor", chat_id)


def secret_kind(text: str) -> str | None:
    """The kind of secret the text holds, such as "credential", or None."""
    for kind, pattern in SECRETS:
        if pattern.search(text):
            return kind
    return None


def decide(fact: str, neighbours: list[dict], steps: list[dict]) -> dict:
    """What the new fact does to its closest memories: {op, id, text}."""
    listed = "\n".join(f"[{memory['id']}] {memory['text']}" for memory in neighbours)
    prompt_input = f"Stored memories:\n{listed}\n\nNew fact:\n{fact}"
    reply = parse_json(ask_model(DECIDE_PROMPT, prompt_input, steps, "decide", temperature=0))
    return checked_decision(reply, [memory["id"] for memory in neighbours])


def checked_decision(reply, ids: list[int]) -> dict:
    """The model's decision in the expected shape, or ADD if it got it wrong, so a fact is never lost."""
    if not isinstance(reply, dict) or reply.get("op") not in ("UPDATE", "DELETE", "NOOP") or reply.get("id") not in ids:
        return ADD
    text = reply.get("text")
    if reply["op"] == "UPDATE" and (not isinstance(text, str) or not text.strip()):
        return ADD
    return {"op": reply["op"], "id": reply["id"], "text": text.strip() if reply["op"] == "UPDATE" else ""}
