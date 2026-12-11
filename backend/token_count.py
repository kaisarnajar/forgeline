import httpx

from backend.model import count_tokens


def latest_request(turns: list[dict]) -> tuple[dict | None, dict | None]:
    """The latest main-agent request (or the compacted chat after /compact) and its model call."""
    request, step = None, None
    for turn in turns:  # oldest first, so the latest one wins
        for turn_step in turn["steps"]:
            if turn_step.get("purpose", "agent") == "agent" and "subagent" not in turn_step:
                request, step = turn_step["request"], turn_step
        if "context" in turn:  # saved by /compact
            request, step = turn["context"], None
    return request, step


def breakdown(messages: list[dict], schemas: list[dict]) -> dict[str, int]:
    """Where the chat's tokens go, by part: exact where the API allows it, else an estimate."""
    messages = countable(messages)
    try:
        return exact_breakdown(messages, schemas)
    except httpx.HTTPStatusError as error:
        if error.response.status_code != 400:
            raise
        # e.g. Anthropic only counts a whole chat, never the system prompt alone or a cut-off one
        return estimated_breakdown(messages, schemas)


def exact_breakdown(messages: list[dict], schemas: list[dict]) -> dict[str, int]:
    """The model only reports totals, so add messages one at a time and credit each the increase."""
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


def estimated_breakdown(messages: list[dict], schemas: list[dict]) -> dict[str, int]:
    """The whole chat counted exactly, shared out by each message's own size, counted as a lone message."""
    total = count_tokens(messages, [])
    overhead = count_tokens([{"role": "user", "content": "."}], [])  # what any message costs on top of its text
    sizes: dict[str, int] = {}
    for i, message in enumerate(messages):
        label = "System prompt" if i == 0 else token_category(message)
        alone = count_tokens([{"role": "user", "content": message_text(message) or "."}], [])
        sizes[label] = sizes.get(label, 0) + max(alone - overhead, 1)
    share = total / sum(sizes.values())
    parts = {"System prompt": 0, "Tool definitions": count_tokens(messages, schemas) - total}
    parts |= {label: round(size * share) for label, size in sizes.items()}
    parts["System prompt"] += total - sum(v for k, v in parts.items() if k != "Tool definitions")  # rounding
    return parts


def message_text(message: dict) -> str:
    """A message's text, its tool calls included, for measuring its size."""
    content = message.get("content") or ""
    if isinstance(content, list):  # text and image parts
        content = " ".join(part.get("text", "(image)") for part in content)
    calls = [f"{c['function']['name']} {c['function']['arguments']}" for c in message.get("tool_calls") or []]
    return "\n".join([content, *calls]).strip()


def countable(messages: list[dict]) -> list[dict]:
    """The messages with saved "(image)" placeholders as text: an API can't count a placeholder as an image."""
    fixed = []
    for message in messages:
        content = message.get("content")
        if isinstance(content, list):
            content = [
                {"type": "text", "text": "(image)"}
                if part.get("type") == "image_url" and not part["image_url"]["url"].startswith("data:")
                else part
                for part in content
            ]
            message = {**message, "content": content}
        fixed.append(message)
    return fixed


def token_category(message: dict) -> str:
    if message["role"] == "system":  # after the first message, only a summary is "system"
        return "Summary of earlier messages"
    if message["role"] == "tool":
        return "Tool results"
    if message.get("tool_calls"):
        return "Tool calls"
    return "Your messages" if message["role"] == "user" else "Model's answers"
