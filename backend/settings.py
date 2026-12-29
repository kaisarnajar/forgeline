"""Settings: each value comes from settings.json, else its environment variable, else its default."""

import json
import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).parent.parent
# Outside the workspace, and ignored by git: it can hold an API key.
SETTINGS_FILE = ROOT / "settings.json"


@dataclass(frozen=True)
class Setting:
    key: str
    env: str
    default: str | int | bool
    kind: str  # "text", "secret", "int" or "bool"
    section: str
    label: str
    help: str
    minimum: int = 1
    optional: bool = False  # True: an empty value is allowed
    restart: bool = False  # True: read once at startup, so a change needs a backend restart


SETTINGS = [
    Setting("model", "FORGELINE_MODEL", "devstral-small-2:24b", "text", "Model & provider", "Model",
            "The model to use. /model switches it too."),
    Setting("side_model", "FORGELINE_SIDE_MODEL", "", "text", "Model & provider", "Side model",
            "A smaller, faster model for the safety check, suggestions and summaries. Empty: the main model.",
            optional=True),
    Setting("vision_model", "FORGELINE_VISION_MODEL", "", "text", "Model & provider", "Vision model",
            "Reads images when the main model can't, and describes them as text. Empty: only a main model that "
            "can see reads images.", optional=True),
    Setting("base_url", "FORGELINE_BASE_URL", "http://localhost:11434/v1", "text", "Model & provider", "API URL",
            "Any OpenAI-compatible API. Ollama: http://localhost:11434/v1"),
    Setting("api_key", "FORGELINE_API_KEY", "ollama", "secret", "Model & provider", "API key",
            "Saved in settings.json in plain text (ignored by git). Ollama ignores it."),
    Setting("compress_at_local", "FORGELINE_COMPRESS_AT_LOCAL", 6000, "int", "Context & limits",
            "Compress at, Ollama (tokens)",
            "With Ollama, earlier messages are summarized above this. Keep it below the model's context size.",
            minimum=500),
    Setting("compress_at_api", "FORGELINE_COMPRESS_AT_API", 200000, "int", "Context & limits",
            "Compress at, hosted API (tokens)",
            "With a hosted API, earlier messages are summarized above this. Keep it below the model's context size.",
            minimum=500),
    Setting("soft_nag", "FORGELINE_SOFT_NAG", 8, "int", "Context & limits", "Remind after (tool calls)",
            "After this many tool calls in one reply, the model is reminded to wrap up."),
    Setting("hard_nag", "FORGELINE_HARD_NAG", 16, "int", "Context & limits", "Stop after (tool calls)",
            "At this many, the model gets no more tools and must sum up."),
    Setting("approval", "FORGELINE_APPROVAL", True, "bool", "Safety", "Ask before changes",
            "New chats start with approval mode on: a card asks before tools that change things."),
    Setting("fetch_domains", "FORGELINE_FETCH_DOMAINS", "", "text", "Safety", "Allowed web domains",
            "Comma-separated. fetch_url opens only these domains and their subdomains. Empty allows any public site."),
    Setting("memory", "FORGELINE_MEMORY", True, "bool", "Memory", "Remember across chats",
            "Remember facts from your messages, and use them in later replies."),
    Setting("embedding_model", "FORGELINE_EMBEDDING_MODEL", "nomic-embed-text", "text", "Memory",
            "Embedding model",
            "Turns text into vectors for memory search. With Ollama: ollama pull nomic-embed-text"),
    Setting("embedding_url", "FORGELINE_EMBEDDING_URL", "http://localhost:11434/v1", "text", "Memory",
            "Embedding API URL",
            "Any OpenAI-compatible API with /embeddings. Separate from the chat API, so memory works with any "
            "chat model."),
    Setting("memory_top_k", "FORGELINE_MEMORY_TOP_K", 3, "int", "Memory", "Memories per message",
            "How many memories go with each message, chosen by relevance, recency and importance."),
    Setting("memory_episodic_days", "FORGELINE_MEMORY_EPISODIC_DAYS", 90, "int", "Memory",
            "Forget unused events after (days)",
            "A memory of a single event is deleted after this many days without being used. Facts and standing "
            "instructions are kept. 0 keeps everything."),
    Setting("memory_limit", "FORGELINE_MEMORY_LIMIT", 200, "int", "Memory", "Memories kept per scope",
            "Past this, the least recent and least important memories are forgotten, standing instructions last. "
            "Counted separately for you and for each workspace. 0 means no limit."),
    Setting("rag", "FORGELINE_RAG", True, "bool", "Documents", "Search documents",
            "Index attached documents and workspace files so answers can search them."),
    Setting("rag_top_k", "FORGELINE_RAG_TOP_K", 6, "int", "Documents", "Chunks per search",
            "The most document chunks one search gives the model; fewer when the context window is tight."),
    Setting("rag_rerank", "FORGELINE_RAG_RERANK", True, "bool", "Documents", "Rerank results",
            "The side model scores the best chunks 0–3, so the most useful ones are read first."),
    Setting("rag_semantic_cache", "FORGELINE_RAG_SEMANTIC_CACHE", False, "bool", "Documents", "Reuse similar /ask answers",
            "For /ask only, reuse an answer given to a near-identical question in the last 5 minutes, while its "
            "sources are unchanged."),
    Setting("rag_query_cache", "FORGELINE_RAG_QUERY_CACHE", True, "bool", "Documents", "Reuse query embeddings",
            "Remember the vector of an identical search, so a repeated question skips the embedding call."),
    Setting("rag_hyde", "FORGELINE_RAG_HYDE", False, "bool", "Documents", "Hypothetical answers (HyDE)",
            "The side model drafts a short answer first, and that draft is searched by meaning. Helps some questions; "
            "leave off unless the eval says it helps."),
    Setting("rag_min_similarity", "FORGELINE_RAG_MIN_SIMILARITY", 0, "int", "Documents", "Minimum similarity (%)",
            "Meaning matches weaker than this are dropped before the two searches are merged. 0 keeps them all.",
            minimum=0),
    Setting("rag_classifier", "FORGELINE_RAG_CLASSIFIER", True, "bool", "Documents", "Check chunks for attacks",
            "The side model scores each new chunk for hidden instructions aimed at the AI, before search can use it."),
    Setting("rag_unsafe_below", "FORGELINE_RAG_UNSAFE_BELOW", 60, "int", "Documents", "Leave out below (%)",
            "Chunks scored less safe than this are left out of search."),
    Setting("rag_warn_below", "FORGELINE_RAG_WARN_BELOW", 80, "int", "Documents", "Warn below (%)",
            "Chunks scored less safe than this are shown to the model with a warning."),
    Setting("rag_file_summary", "FORGELINE_RAG_FILE_SUMMARY", False, "bool", "Documents", "Summarize each file",
            "Add a one-line summary of the file to each of its chunks, so searches match what the file is about. "
            "One side-model call per file when it is indexed."),
    Setting("rag_ocr", "FORGELINE_RAG_OCR", True, "bool", "Documents", "Read scanned PDFs",
            "A page with no text is rendered and read by a model that can see: one call per page. "
            "Needs a main or vision model that can see; slower and costs more."),
    Setting("deepgram_key", "FORGELINE_DEEPGRAM_KEY", "", "secret", "Voice", "Deepgram API key",
            "Turns your speech into text in the message box. Saved in settings.json in plain text (ignored by git). "
            "To remove it, type a space and save."),
    Setting("workspace", "FORGELINE_WORKSPACE", str(ROOT / "workspace"), "text", "Workspace", "Workspace folder",
            "The only folder the tools can reach.", restart=True),
    Setting("database_url", "FORGELINE_DATABASE_URL", "postgresql://forgeline:forgeline@localhost:5432/forgeline",
            "text", "Database", "Database URL",
            "The PostgreSQL database that saves chats and history. docker compose up -d starts one.", restart=True),
]
BY_KEY = {s.key: s for s in SETTINGS}


def load_saved() -> dict:
    try:
        saved = json.loads(SETTINGS_FILE.read_text())
    except (OSError, json.JSONDecodeError):
        return {}
    return saved if isinstance(saved, dict) else {}


saved = load_saved()


def convert(setting: Setting, value) -> str | int | bool:
    """A raw value (from a form, the environment or the file) as the setting's type; ValueError if it can't be."""
    if setting.kind == "int":
        number = int(str(value).strip())
        if number < setting.minimum:
            raise ValueError(f"must be at least {setting.minimum}")
        return number
    if setting.kind == "bool":
        if isinstance(value, bool):
            return value
        text = str(value).strip().lower()
        if text not in ("1", "0", "true", "false", "yes", "no", "on", "off"):
            raise ValueError("must be true or false")
        return text in ("1", "true", "yes", "on")
    text = str(value).strip()
    if not text and setting.kind != "secret" and not setting.optional:
        raise ValueError("can't be empty")
    return text


def source(key: str) -> str:
    """Where the value comes from: "settings.json", "environment" or "default"."""
    setting = BY_KEY[key]
    if key in saved:
        return "settings.json"
    return "environment" if os.getenv(setting.env) is not None else "default"


def get(key: str):
    """The setting's current value: settings.json, else the environment, else the default."""
    setting = BY_KEY[key]
    for raw in (saved.get(key), os.getenv(setting.env)):
        if raw is not None:
            try:
                return convert(setting, raw)
            except ValueError:
                pass  # a bad value falls back to the next source
    return setting.default


def save(changes: dict) -> dict[str, str]:
    """Check and save changed values; returns the errors by key (nothing is saved if there are any)."""
    errors, new = {}, dict(saved)
    for key, value in changes.items():
        setting = BY_KEY.get(key)
        if setting is None:
            errors[key] = "unknown setting"
            continue
        try:
            new[key] = convert(setting, value)
        except ValueError as error:
            errors[key] = str(error)
    if "base_url" in new and not str(new["base_url"]).startswith(("http://", "https://")):
        errors["base_url"] = "must start with http:// or https://"
    if "workspace" in new and not Path(str(new["workspace"])).expanduser().is_dir():
        errors["workspace"] = "isn't a folder"
    soft = new.get("soft_nag", get("soft_nag"))
    hard = new.get("hard_nag", get("hard_nag"))
    if soft > hard:
        errors["soft_nag"] = "must be at most the stop limit"
    if errors:
        return errors
    SETTINGS_FILE.write_text(json.dumps(new, indent=2) + "\n")
    SETTINGS_FILE.chmod(0o600)  # only you can read it: it can hold an API key
    saved.clear()
    saved.update(new)
    return {}


def mask(secret: str) -> str:
    """Enough of an API key to recognize it, never the whole key."""
    if not secret:
        return ""
    return f"{secret[:3]}…{secret[-4:]}" if len(secret) > 12 else "••••"


def listing(running: dict[str, str]) -> list[dict]:
    """Every setting for the settings page, secrets masked; `running` has values read once at startup."""
    rows = []
    for s in SETTINGS:
        value = get(s.key)
        rows.append({
            "key": s.key, "label": s.label, "help": s.help, "kind": s.kind, "section": s.section,
            "minimum": s.minimum, "source": source(s.key), "restart": s.restart,
            "value": mask(value) if s.kind == "secret" else value,
            # Only folders are read at startup for now, so compare them as resolved paths.
            "pending_restart": s.key in running and str(Path(str(value)).expanduser().resolve()) != running[s.key],
        })
    return rows
