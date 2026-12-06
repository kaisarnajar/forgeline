"""Code-level blocks only stop harmful actions; this stops a harmful request before it starts."""

from backend.model import stream_model
from backend.prompts import REFUSAL_TEXT, SAFETY_PROMPT


def refusal(message: str, steps: list[dict]) -> str:
    """The refusal to send if the message is harmful, or "" if it's fine."""
    request = [
        {"role": "system", "content": SAFETY_PROMPT},
        {"role": "user", "content": f"The message:\n\n{message}"},
    ]
    reply = "".join(piece for kind, piece in stream_model(request, steps, [], "safety") if kind == "text")
    if not reply.strip():
        return REFUSAL_TEXT.format(reason="The model's safety filter blocked this request.")
    verdict, _, reason = reply.strip().partition(":")
    if verdict.strip().upper() != "UNSAFE":
        return ""
    return REFUSAL_TEXT.format(reason=reason.strip() or "It looks harmful.").strip()
