"""Images in messages: sent as they are to a main model that can see, else described as text by the vision model."""

import hashlib
import threading
from collections import OrderedDict

from backend import model, settings
from backend.prompts import DESCRIBE_IMAGE_PROMPT

MAX_IMAGES = 4  # per message
IMAGE_TYPES = ("data:image/png;", "data:image/jpeg;", "data:image/webp;", "data:image/gif;")
MAX_DESCRIPTIONS = 200  # the least recently used go first
# Image hash -> description; the chat resends every image with each message. Chats run in parallel, hence the lock.
descriptions: OrderedDict[str, str] = OrderedDict()
descriptions_lock = threading.Lock()


def reader() -> str:
    """The model that reads images: the main model if it can see, else the vision model if it can; "" if none."""
    if model.can_see(model.current_model):
        return model.current_model
    vision = settings.get("vision_model")
    return vision if vision and model.can_see(vision) else ""


def prepare(messages: list[dict], steps: list[dict]) -> None:
    """Keep only real images; if the main model can't see, swap each one for a description, in place."""
    for message in messages:
        message["images"] = clean(message.get("images"))
    if not any(message["images"] for message in messages):
        return
    who = reader()
    if who != model.current_model:  # a main model that can see gets the images themselves
        images_to_text(messages, who, steps)


def as_text(messages: list[dict], steps: list[dict]) -> list[dict]:
    """Copies of the messages with each image swapped for its description, for code that reads only text."""
    copies = [dict(message) for message in messages]
    if any(clean(message.get("images")) for message in copies):
        images_to_text(copies, reader(), steps)
    return copies


def clean(images: list[str] | None) -> list[str]:
    """Only real image data URLs, at most MAX_IMAGES."""
    return [url for url in images or [] if url.startswith(IMAGE_TYPES)][:MAX_IMAGES]


def images_to_text(messages: list[dict], who: str, steps: list[dict]) -> None:
    """Add a [Image n: description] line per image to each message's text and drop the images, in place."""
    for message in messages:
        urls = clean(message.get("images"))
        if urls:
            notes = [f"[Image {n}: {describe(url, who, steps)}]" for n, url in enumerate(urls, 1)]
            message["content"] = (message["content"] + "\n\n" + "\n".join(notes)).strip()
        message["images"] = []


def describe(url: str, who: str, steps: list[dict]) -> str:
    if not who:
        return "not read, because no model here can read images"
    key = hashlib.sha256(url.encode()).hexdigest()
    with descriptions_lock:
        if key in descriptions:
            descriptions.move_to_end(key)  # recently used, so it's kept longest
            return descriptions[key]
    # Outside the lock: a model call takes seconds, and other chats shouldn't wait for it.
    image = [{"type": "text", "text": "Describe this image."}, {"type": "image_url", "image_url": {"url": url}}]
    request = [{"role": "system", "content": DESCRIBE_IMAGE_PROMPT}, {"role": "user", "content": image}]
    text = "".join(piece for kind, piece in model.stream_model(request, steps, [], "image", who) if kind == "text")
    if not text.strip():
        return "the vision model returned no description"  # not saved, so it's tried again next time
    with descriptions_lock:
        descriptions[key] = text.strip()
        descriptions.move_to_end(key)
        while len(descriptions) > MAX_DESCRIPTIONS:
            descriptions.popitem(last=False)  # the least recently used
    return text.strip()
