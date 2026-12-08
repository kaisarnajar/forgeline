"""Next-prompt suggestion: the model guesses what the user will ask next."""

from backend.compaction import describe_message
from backend.model import ask_model
from backend.prompts import SUGGEST_PROMPT

RECENT = 6  # messages; the latest exchange is what the next prompt follows from
MAX_CHARS = 1500  # per message, to keep this extra call cheap


def suggest_next(conversation: list[dict], steps: list[dict]) -> str:
    """One short next prompt in the user's voice, or "" when there's no clear one."""
    transcript = "\n\n".join(describe_message(m)[:MAX_CHARS] for m in conversation[-RECENT:])
    reply = ask_model(SUGGEST_PROMPT, f"The conversation:\n\n{transcript}", steps, "suggestion").strip('"').strip()
    return "" if reply.upper().startswith("NONE") or "\n" in reply else reply
