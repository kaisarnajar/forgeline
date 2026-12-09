"""Saved chats for the sidebar, in memory only: gone when the backend restarts."""

from datetime import datetime

import httpx

from backend.model import ask_model
from backend.prompts import TITLE_PROMPT

TITLE_CHARS = 40
MAX_CHARS = 1500  # of the first message, to keep the title call cheap

chats: dict[str, dict] = {}


def save(chat_id: str, messages: list[dict]) -> None:
    first = next((m["text"] for m in messages if m.get("role") == "user"), "")
    old = chats.get(chat_id, {})
    title = old["title"] if old.get("first") == first else make_title(first)  # one title call per chat
    chats[chat_id] = {
        "id": chat_id,
        "title": title,
        "first": first,
        "updated": datetime.now().isoformat(timespec="seconds"),
        "messages": messages,
        "pinned": old.get("pinned", False),
    }


def make_title(first: str) -> str:
    """A short title from the first message by the side model; the message itself, cut short, if that fails."""
    if not first:
        return "New chat"
    try:
        title = ask_model(TITLE_PROMPT, first[:MAX_CHARS], [], "title").strip().strip('"').rstrip(".")
    except httpx.HTTPError:
        title = ""
    if not title or "\n" in title:
        title = first
    return title if len(title) <= TITLE_CHARS else title[:TITLE_CHARS].rstrip() + "…"


def pin(chat_id: str, pinned: bool) -> None:
    chats[chat_id]["pinned"] = pinned


def listing() -> list[dict]:
    newest_first = sorted(chats.values(), key=lambda chat: chat["updated"], reverse=True)
    return [{"id": chat["id"], "title": chat["title"], "pinned": chat["pinned"]} for chat in newest_first]
