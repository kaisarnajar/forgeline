"""Images in messages: sent as they are to a main model that can see, else described as text by the vision model."""

import hashlib

from backend import model, settings
from backend.prompts import DESCRIBE_IMAGE_PROMPT

MAX_IMAGES = 4  # per message
IMAGE_TYPES = ("data:image/png;", "data:image/jpeg;", "data:image/webp;", "data:image/gif;")
MAX_DESCRIPTIONS = 200
descriptions: dict[str, str] = {}  # image hash -> description; the chat resends every image with each message


def reader() -> str:
    """The model that reads images: the main model if it can see, else the vision model if it can; "" if none."""
    if model.can_see(model.current_model):
        return model.current_model
    vision = settings.get("vision_model")
    return vision if vision and model.can_see(vision) else ""


def prepare(messages: list[dict], steps: list[dict]) -> None:
    """Keep only real images; if the main model can't see, swap each one for a description, in place."""
    for message in messages:
        message["images"] = [url for url in message.get("images") or [] if url.startswith(IMAGE_TYPES)][:MAX_IMAGES]
    if not any(message["images"] for message in messages):
        return
    who = reader()
    if who == model.current_model:
        return  # it sees them itself
    for message in messages:
        if message["images"]:
            notes = [f"[Image {n}: {describe(url, who, steps)}]" for n, url in enumerate(message["images"], 1)]
            message["content"] = (message["content"] + "\n\n" + "\n".join(notes)).strip()
            message["images"] = []


def describe(url: str, who: str, steps: list[dict]) -> str:
    if not who:
        return "not read, because no model here can read images"
    key = hashlib.sha256(url.encode()).hexdigest()
    if key not in descriptions:
        image = [{"type": "text", "text": "Describe this image."}, {"type": "image_url", "image_url": {"url": url}}]
        request = [{"role": "system", "content": DESCRIBE_IMAGE_PROMPT}, {"role": "user", "content": image}]
        text = "".join(piece for kind, piece in model.stream_model(request, steps, [], "image", who) if kind == "text")
        if not text.strip():
            return "the vision model returned no description"
        if len(descriptions) >= MAX_DESCRIPTIONS:
            descriptions.clear()
        descriptions[key] = text.strip()
    return descriptions[key]
