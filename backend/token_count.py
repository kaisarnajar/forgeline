"""The token breakdown behind /tokens: where the tokens of the chat's latest model call go."""

from backend.model import count_tokens


def latest_request(turns: list[dict]) -> tuple[dict | None, dict | None]:
    """The request to break down, and its model call (for the reply's size).

    That's the latest call of the main agent (not a summary, plan or sub agent call), or the
    compacted chat if /compact ran after it; the call is None then, since it has no reply yet.
    """
    request, step = None, None
    for turn in turns:  # oldest first, so the latest one wins
        for turn_step in turn["steps"]:
            if turn_step.get("purpose", "agent") == "agent" and "subagent" not in turn_step:
                request, step = turn_step["request"], turn_step
        if "context" in turn:  # saved by /compact
            request, step = turn["context"], None
    return request, step


def breakdown(messages: list[dict], schemas: list[dict]) -> dict[str, int]:
    """Tokens per part of a request: system prompt, tool definitions and each kind of message.

    The model only reports totals, so messages are added one at a time and each part gets
    the tokens it added. The parts add up to the whole request.
    """
    previous = count_tokens(messages[:1], [])
    parts = {"System prompt": previous, "Tool definitions": 0}  # tools filled in last, listed second
    for i in range(1, len(messages)):
        current = count_tokens(messages[: i + 1], [])
        label = token_category(messages[i])
        parts[label] = parts.get(label, 0) + current - previous
        previous = current
    # With minus without tools, since Devstral's template puts tools by the last user message.
    parts["Tool definitions"] = count_tokens(messages, schemas) - previous
    return parts


def token_category(message: dict) -> str:
    """Which part of the breakdown a message (after the system prompt) belongs to."""
    if message["role"] == "system":  # after the first message, only a summary is "system"
        return "Summary of earlier messages"
    if message["role"] == "tool":
        return "Tool results"
    if message.get("tool_calls"):
        return "Tool calls"
    return "Your messages" if message["role"] == "user" else "Model's answers"
