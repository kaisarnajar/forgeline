"""Code-level blocks only stop harmful actions; this stops a harmful request before it starts."""

from backend.model import ask_model
from backend.prompts import REFUSAL_TEXT, SAFETY_PROMPT


def refusal(message: str, steps: list[dict]) -> str:
    """The refusal to send if the message is harmful, or "" if it's fine."""
    reply = ask_model(SAFETY_PROMPT, f"The message:\n\n{message}", steps, "safety")
    if not reply:  # a provider's own filter can block the check itself
        return REFUSAL_TEXT.format(reason="The model's safety filter blocked this request.")
    verdict, _, reason = reply.partition(":")
    if verdict.strip().upper() != "UNSAFE":
        return ""
    return REFUSAL_TEXT.format(reason=reason.strip() or "It looks harmful.").strip()
