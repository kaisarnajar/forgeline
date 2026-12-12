"""Turns text into vectors for memory search, over any OpenAI-compatible /embeddings API."""

import time

import httpx

from backend import settings
from backend.model import ATTEMPTS, RETRY_STATUSES, auth, base_url, retry_wait

# nomic-embed-text is trained with these task prefixes, and matches noticeably better with them.
NOMIC_PREFIXES = {"query": "search_query: ", "document": "search_document: "}


def embedding_url() -> str:
    return settings.get("embedding_url").rstrip("/")


def headers() -> dict:
    # The chat API key goes only to the chat API, never to another server.
    return auth() if embedding_url() == base_url() else {}


def with_prefix(texts: list[str], kind: str, model: str) -> list[str]:
    if "nomic" not in model:
        return texts
    return [NOMIC_PREFIXES[kind] + text for text in texts]


def embed(texts: list[str], kind: str) -> list[list[float]]:
    """One vector per text, in the same order; kind is "query" or "document"."""
    if not texts:
        return []
    model = settings.get("embedding_model")
    payload = {"model": model, "input": with_prefix(texts, kind, model)}
    for attempt in range(1, ATTEMPTS + 1):
        try:
            response = httpx.post(f"{embedding_url()}/embeddings", headers=headers(), json=payload, timeout=60)
        except httpx.TransportError:
            if attempt == ATTEMPTS:
                raise
            time.sleep(retry_wait(attempt))
            continue
        if response.status_code in RETRY_STATUSES and attempt < ATTEMPTS:
            time.sleep(retry_wait(attempt, response))
            continue
        response.raise_for_status()
        break
    data = sorted(response.json()["data"], key=lambda item: item["index"])
    return [item["embedding"] for item in data]
