import httpx

from backend import images, settings
from backend.agent import MAIN_SCHEMAS
from backend.model import ask_model, count_tokens
from backend.prompts import SUMMARY_PROMPT

MAX_SUMMARY_TOOL_CHARS = 500  # tool results are the bulk of the context; the summary needs the gist


def auto_compact(messages: list[dict], steps: list[dict]) -> str:
    """Over the compress_at setting, replace earlier messages in place with a summary; returns it or ""."""
    if len(messages) <= 2:  # just the system prompt and the new message
        return ""
    try:
        if count_tokens(messages, MAIN_SCHEMAS) <= settings.get("compress_at"):
            return ""
        summary = summarize(messages[1:-1], steps)  # without the system prompt and the new message
    except (httpx.HTTPError, KeyError):
        return ""
    if summary:
        messages[1:-1] = [summary_message(summary)]
    return summary


def summarize(conversation: list[dict], steps: list[dict]) -> str:
    # Images as text first: the summary is all that's left of them afterwards.
    transcript = "\n\n".join(describe_message(m) for m in images.as_text(conversation, steps))
    return ask_model(SUMMARY_PROMPT, f"The conversation:\n\n{transcript}", steps, "summary")


def summary_message(summary: str) -> dict:
    # Wording must match toHistory in frontend/app/page.tsx, which sends it from then on.
    return {"role": "system", "content": f"Summary of the conversation so far: {summary}"}


def describe_message(message: dict) -> str:
    role, content = message["role"], message["content"]
    if role == "system":
        return f"Earlier summary: {content}"
    if role == "tool":
        if len(content) > MAX_SUMMARY_TOOL_CHARS:
            content = content[:MAX_SUMMARY_TOOL_CHARS] + " ... (cut off)"
        return f"Tool result: {content}"
    lines = [f"{role.capitalize()}: {content}"] if content else []
    if message.get("images"):
        lines.append(f"({len(message['images'])} image(s) attached)")
    for call in message.get("tool_calls", []):
        lines.append(f"Assistant used {call['function']['name']} {call['function']['arguments']}")
    return "\n".join(lines)
