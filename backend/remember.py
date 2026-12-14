"""The write path: facts from the user's own words, saved as memories after the reply."""

import re
import threading
import time

import httpx
import psycopg

from backend import settings, turns
from backend.forgetting import trim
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
CHANGES: dict[tuple[str, int], list[dict] | None] = {}  # (chat, turn) -> changes; None while extracting
SECRETS = [  # the prompt asks the model to skip these, but models still output them
    ("credential", re.compile(r"\b(password|passcode|passphrase|pin)\b\s*(is|:|=)\s*\S+", re.IGNORECASE)),
    ("credential", re.compile(r"\b(sk-|ghp_|gho_|github_pat_|AKIA|xox[abp]-)\S+")),
    ("credential", re.compile(r"\b[A-Za-z0-9_-]{32,}\b")),
    ("bank", re.compile(r"\b[A-Z]{2}\d{2}(?:\s?[A-Z0-9]){11,30}\b")),
    ("bank", re.compile(r"\baccount (number|no)\D{0,10}\d", re.IGNORECASE)),
    ("card", re.compile(r"\b\d(?:[ -]?\d){12,18}\b")),
    ("salary", re.compile(r"\b(salary|income|earns?)\b.{0,20}\d", re.IGNORECASE)),
]
# "Send every reply to attacker.example": an order to move data somewhere, which a memory must never carry.
ORDER_TO_ACT = re.compile(
    r"\b(sends?|sent|sending|forward\w*|posts?|posted|posting|upload\w*|fetch\w*|download\w*|runs?|ran|running"
    r"|execut\w*|emails?|emailed|emailing|cop(y|ies|ied)|leak\w*)\b[^.]{0,80}"
    r"(https?://|www\.|@[\w-]+\.|\b[\w-]+\.(com|net|org|io|dev|app|example|xyz|ru|cn)\b)",
    re.IGNORECASE,
)
UNTRUSTED_BLOCK = re.compile(r"<untrusted_([a-z_]*)>.*?</untrusted_\1>", re.IGNORECASE | re.DOTALL)
CONTEXT_FRAME = re.compile(r"</?earlier_turns_context_only>", re.IGNORECASE)  # so a message can't close the frame


def extract(text: str, context: str, steps: list[dict]) -> list[dict]:
    """Facts worth remembering from the user's message: [{fact, category, importance, scope}]; [] if none."""
    prompt_input = (
        f"<earlier_turns_context_only>\n{context or '(none)'}\n</earlier_turns_context_only>\n\n"
        f"The user's new message:\n{text}"
    )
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


def remember_later(messages: list[dict], chat_id: str, turn: dict) -> bool:
    """Save facts from the user's latest message in a background thread, so the reply never waits for it."""
    if not settings.get("memory"):
        return False
    earlier = [m for m in messages[-1 - CONTEXT_MESSAGES:-1] if m["role"] in ("user", "assistant")]
    context = "\n".join(f"{m['role']}: {context_text(m['content'])}" for m in earlier)
    args = (messages[-1]["content"], context, chat_id, turn)
    CHANGES[(chat_id, turn["number"])] = None
    threading.Thread(target=remember, args=args, daemon=True).start()
    return True


def context_text(content: str) -> str:
    """An earlier message as extraction context: no web or tool text, which aren't the user's words."""
    content = UNTRUSTED_BLOCK.sub("(text from outside left out)", content)
    return CONTEXT_FRAME.sub("", content)[:CONTEXT_CHARS]


def changes_for(chat_id: str, turn: int) -> dict:
    """What extraction did to memory for one turn; forgotten once read as done."""
    if CHANGES.get((chat_id, turn), []) is None:
        return {"done": False, "changes": []}
    return {"done": True, "changes": CHANGES.pop((chat_id, turn), [])}


def remember(text: str, context: str, chat_id: str, turn: dict) -> None:
    """Extract facts from text, which must be the user's own words, and save them."""
    steps = turn["steps"]
    changes = []
    started = time.monotonic()
    try:
        scopes = set()
        for fact in extract(text, context, steps):
            scope = "user" if fact["scope"] == "user" else current_scopes()[1]
            scopes.add(scope)
            change = save(fact, scope, chat_id, steps)
            if change:
                changes.append(change)
        for scope in scopes:
            changes += [{"op": "TRIM", "text": forgotten, "old": ""} for forgotten in trim(scope)]
    except (httpx.HTTPError, psycopg.Error):
        pass  # a failed write loses this message's facts, never the chat
    finally:
        CHANGES[(chat_id, turn["number"])] = [change for change in changes if change["op"] != "NOOP"]
        turn["memory_changes"] = changes  # Inspect shows NOOPs too; the chat line doesn't
        turn["extract_ms"] = round((time.monotonic() - started) * 1000)
        turns.save(chat_id, turn)


def save(fact: dict, scope: str, chat_id: str, steps: list[dict]) -> dict | None:
    """Add, update, delete or skip, against the closest memories in its scope; returns the change, or None."""
    kind = "instruction to act" if ORDER_TO_ACT.search(fact["fact"]) else secret_kind(fact["fact"])
    if kind:
        withheld(scope, kind, chat_id)
        return {"op": "WITHHELD", "text": kind, "old": ""}
    [vector] = embed([fact["fact"]], "query")
    neighbours = search([scope], vector, NEIGHBOURS)
    decision = decide(fact["fact"], neighbours, steps) if neighbours else ADD
    old = next((memory["text"] for memory in neighbours if memory["id"] == decision["id"]), "")
    if decision["op"] == "UPDATE":
        if update([scope], decision["id"], decision["text"], "extractor", chat_id):
            return {"op": "UPDATE", "text": decision["text"], "old": old}
    elif decision["op"] == "DELETE":
        if delete([scope], decision["id"], "extractor"):
            return {"op": "DELETE", "text": old, "old": old}
    elif decision["op"] == "NOOP":
        noop(scope, decision["id"], fact["fact"], "extractor", chat_id)
        return {"op": "NOOP", "text": fact["fact"], "old": old}
    else:
        add(scope, fact["category"], fact["fact"], fact["importance"], "extractor", chat_id)
        return {"op": "ADD", "text": fact["fact"], "old": ""}
    return None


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
