"""Saved chats, listed in the sidebar. In memory only for now: gone when the backend restarts.

A chat is saved as the browser shows it (its messages, cards and notes), under its session id.
"""

from datetime import datetime

TITLE_CHARS = 40

chats: dict[str, dict] = {}


def save(chat_id: str, messages: list[dict]) -> None:
    """Save (or update) a chat; its title is the start of its first message."""
    first = next((m["text"] for m in messages if m.get("role") == "user"), "New chat")
    title = first if len(first) <= TITLE_CHARS else first[:TITLE_CHARS].rstrip() + "…"
    chats[chat_id] = {
        "id": chat_id,
        "title": title,
        "updated": datetime.now().isoformat(timespec="seconds"),
        "messages": messages,
        "pinned": chats.get(chat_id, {}).get("pinned", False),  # saving keeps the pin
    }


def pin(chat_id: str, pinned: bool) -> None:
    """Pin a chat to the top of the sidebar, or unpin it."""
    chats[chat_id]["pinned"] = pinned


def listing() -> list[dict]:
    """Every chat's id, title and pin, most recently updated first."""
    newest_first = sorted(chats.values(), key=lambda chat: chat["updated"], reverse=True)
    return [{"id": chat["id"], "title": chat["title"], "pinned": chat["pinned"]} for chat in newest_first]
