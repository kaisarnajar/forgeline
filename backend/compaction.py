import httpx

from backend import images
from backend.agent import MAIN_SCHEMAS
from backend.model import ask_model, compress_at, count_tokens
from backend.prompts import SUMMARY_PROMPT

MAX_SUMMARY_TOOL_CHARS = 500  # tool results are the bulk of the context; the summary needs the gist
KEEP_TURNS = 4  # the latest turns stay word for word, since "yes, do that" needs them exactly


def kept_from(conversation: list[dict]) -> int:
    """Where the last KEEP_TURNS turns start; 0 when there's nothing older to summarize."""
    starts = [index for index, message in enumerate(conversation) if message["role"] == "user"]
    return starts[-KEEP_TURNS] if len(starts) > KEEP_TURNS else 0


def compact(conversation: list[dict], steps: list[dict]) -> tuple[str, int]:
    """Summarize all but the last turns, or everything if that's all there is; returns the summary and turns kept."""
    start = kept_from(conversation) or len(conversation)
    summary = summarize(conversation[:start], steps)
    return summary, (KEEP_TURNS if start < len(conversation) else 0)


def auto_compact(messages: list[dict], steps: list[dict]) -> tuple[str, int]:
    """Over the compress limit, replace older messages in place with a summary; returns it and the turns kept."""
    if len(messages) <= 2:  # just the system prompt and the new message
        return "", 0
    try:
        if count_tokens(messages, MAIN_SCHEMAS) <= compress_at():
            return "", 0
        conversation = messages[1:-1]  # without the system prompt and the new message
        summary, kept = compact(conversation, steps)
    except (httpx.HTTPError, KeyError):
        return "", 0
    if summary:
        start = kept_from(conversation) if kept else len(conversation)
        messages[1:1 + start] = [summary_message(summary)]
    return summary, kept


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
