"""Context compression: replace the earlier messages with a summary when the chat gets big."""

import os

import httpx

from backend.agent import MAIN_SCHEMAS
from backend.model import count_tokens, stream_model
from backend.prompts import SUMMARY_PROMPT

# Summarize earlier messages above this many tokens; below the 8K context to leave room for the reply.
COMPRESS_AT = int(os.getenv("FORGELINE_COMPRESS_AT", "6000"))
MAX_SUMMARY_TOOL_CHARS = 500  # tool results are the bulk of the context; the summary needs the gist


def auto_compact(messages: list[dict], steps: list[dict]) -> str:
    """Before a message goes to the model: if the chat is over COMPRESS_AT tokens, replace the
    earlier messages (in place) with a summary.

    Returns the summary, or "" if nothing was compressed (small chat or model unreachable).
    """
    if len(messages) <= 2:  # just the system prompt and the new message
        return ""
    try:
        if count_tokens(messages, MAIN_SCHEMAS) <= COMPRESS_AT:
            return ""
        summary = summarize(messages[1:-1], steps)  # without the system prompt and the new message
    except (httpx.HTTPError, KeyError):
        return ""
    if summary:
        messages[1:-1] = [summary_message(summary)]
    return summary


def summarize(conversation: list[dict], steps: list[dict]) -> str:
    """Ask the model for a short summary of the conversation."""
    transcript = "\n\n".join(describe_message(m) for m in conversation)
    request = [
        {"role": "system", "content": SUMMARY_PROMPT},
        {"role": "user", "content": f"The conversation:\n\n{transcript}"},
    ]
    reply = "".join(piece for kind, piece in stream_model(request, steps, [], "summary") if kind == "text")
    return reply.strip()


def summary_message(summary: str) -> dict:
    """The message that stands in for the earlier messages once they're summarized."""
    # Wording must match toHistory in frontend/app/page.tsx, which sends it from then on.
    return {"role": "system", "content": f"Summary of the conversation so far: {summary}"}


def describe_message(message: dict) -> str:
    """One message as plain text, for the summary request."""
    role, content = message["role"], message["content"]
    if role == "system":
        return f"Earlier summary: {content}"
    if role == "tool":
        if len(content) > MAX_SUMMARY_TOOL_CHARS:
            content = content[:MAX_SUMMARY_TOOL_CHARS] + " ... (cut off)"
        return f"Tool result: {content}"
    lines = [f"{role.capitalize()}: {content}"] if content else []
    for call in message.get("tool_calls", []):
        lines.append(f"Assistant used {call['function']['name']} {call['function']['arguments']}")
    return "\n".join(lines)
