"""Saved chats for the sidebar, in memory only: gone when the backend restarts."""

from datetime import datetime

TITLE_CHARS = 40

chats: dict[str, dict] = {}


def save(chat_id: str, messages: list[dict]) -> None:
    first = next((m["text"] for m in messages if m.get("role") == "user"), "New chat")
    title = first if len(first) <= TITLE_CHARS else first[:TITLE_CHARS].rstrip() + "…"
    chats[chat_id] = {
        "id": chat_id,
        "title": title,
        "updated": datetime.now().isoformat(timespec="seconds"),
        "messages": messages,
        "pinned": chats.get(chat_id, {}).get("pinned", False),
    }


def pin(chat_id: str, pinned: bool) -> None:
    chats[chat_id]["pinned"] = pinned


def listing() -> list[dict]:
    newest_first = sorted(chats.values(), key=lambda chat: chat["updated"], reverse=True)
    return [{"id": chat["id"], "title": chat["title"], "pinned": chat["pinned"]} for chat in newest_first]
