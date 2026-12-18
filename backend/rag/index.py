"""The document index: which workspace files are searched, cut into chunks with vectors."""

import hashlib
import logging
import os
import queue
import re
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from fnmatch import fnmatch
from pathlib import Path

import httpx

from backend import db, settings
from backend.rag import events as rag_events
from backend.rag.safety import safety_scores, score_unchecked
from backend.rag.chunking import CHARS_PER_TOKEN, structured, with_header
from backend.embeddings import embed
from backend.memories import as_vector
from backend.model import ask_model
from backend.rag.parsing import parse
from backend.prompts import FILE_SUMMARY_PROMPT
from backend.web import INJECTION
from backend.workspace import SKIPPED_FOLDERS, WORKSPACE

MAX_TEXT_BYTES = 200_000  # bigger text files are mostly data or generated
MAX_DOCUMENT_BYTES = 20_000_000
DOCUMENT_SUFFIXES = {".pdf", ".docx"}
LOCKFILES = {"package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock", "Pipfile.lock", "Cargo.lock",
             "composer.lock", "Gemfile.lock", "uv.lock", "go.sum"}
GENERATED = ["*.min.js", "*.min.css", "*.map", "*.pyc"]  # they repeat words and would win searches unfairly
EMBED_BATCH = 32
EMBED_DIMENSIONS = 768  # the size of chunks.embedding in schema.sql
RETRY_WAIT = 30  # seconds between tries while the embedding service is down
SCAN_EVERY = 60  # seconds; keeps edits made outside Forgeline searchable well within 5 minutes
NAME_PUNCTUATION = re.compile(r"[/._\-]")  # Postgres keeps "docs/leave-policy.md" as one word
SUMMARY_INPUT_TOKENS = 2000  # the start of a file says what it is; reading all of it costs more for little gain
# Narrower than the memory layer's list: files often say "password: str" or "salary", and those must stay searchable.
FILE_SECRETS = [
    ("API key", re.compile(r"\b(sk-[A-Za-z0-9_-]{16,}|ghp_[A-Za-z0-9]{20,}|github_pat_\w{20,}|AKIA[A-Z0-9]{16}|xox[abp]-[\w-]{10,})")),
    # The whole block, so masking leaves none of the key behind; to the end if the chunk cuts it off.
    ("private key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)")),
    ("password", re.compile(r"\b(password|passwd|passphrase)\w*\s*[:=]\s*[\"'][^\"'\s]{4,}[\"']", re.IGNORECASE)),
]
CARD_NUMBER = re.compile(r"\b\d(?:[ -]?\d){12,18}\b")
log = logging.getLogger(__name__)
# What the Documents page shows; the indexing threads write it.
refresh_queue: queue.Queue[Path] = queue.Queue()
index_status = {"state": "not started", "done": 0, "total": 0, "problem": "", "skipped": {}, "last_lag": None,
                "last_scan": None}  # when the files were last checked, changed or not
# Each file's modified time when it was last indexed, so the scan can spot outside edits without reading files.
indexed_mtimes: dict[str, float] = {}
SECRETS = [".env", ".env.*", "*.pem", "*.key", "id_rsa*", "id_ed25519*", "*.p12", "*.pfx", ".netrc", ".npmrc"]


def indexable_files(workspace: Path) -> Iterator[Path]:
    """Every workspace file worth searching; secrets and worktrees are never read."""
    for root, folders, files in os.walk(workspace):
        folders[:] = sorted(f for f in folders if f not in SKIPPED_FOLDERS and not is_worktree(Path(root) / f))
        for name in sorted(files):
            path = Path(root) / name
            if is_indexable(path):
                yield path


def is_worktree(folder: Path) -> bool:
    return (folder / ".git").is_file()  # a worktree has a .git file, a repo a .git folder


def is_indexable(path: Path) -> bool:
    name = path.name
    if name in LOCKFILES or any(fnmatch(name, pattern) for pattern in GENERATED + SECRETS):
        return False
    if path.is_symlink() or not path.is_file():
        return False
    size = path.stat().st_size
    if path.suffix.lower() in DOCUMENT_SUFFIXES:
        return 0 < size <= MAX_DOCUMENT_BYTES
    return 0 < size <= MAX_TEXT_BYTES and not is_binary(path)


def is_binary(path: Path) -> bool:
    with path.open("rb") as file:
        return b"\0" in file.read(8192)


def file_summary(path: str, text: str) -> str:
    """One sentence on what the file is for, or "" when the side model can't be reached."""
    start = text[:SUMMARY_INPUT_TOKENS * CHARS_PER_TOKEN]
    try:
        reply = ask_model(FILE_SUMMARY_PROMPT, f"Path: {path}\n\n{start}", [], "file_summary", temperature=0)
    except httpx.HTTPError:
        return ""  # chunks are still useful without it
    return " ".join(reply.split())


def start_indexing() -> None:
    """Index the workspace in a background thread, so start-up doesn't wait for it."""
    if settings.get("rag"):
        threading.Thread(target=index_all, daemon=True).start()
    threading.Thread(target=refresh_worker, daemon=True).start()
    threading.Thread(target=scan_worker, daemon=True).start()


def refresh(path: Path) -> None:
    """Update the index for a file or folder Forgeline just changed, in the background so the tool doesn't wait."""
    if settings.get("rag") and in_index_scope(path):
        refresh_queue.put(path)


def refresh_worker() -> None:
    while True:
        refresh_now(refresh_queue.get())


def refresh_now(path: Path) -> None:
    if path.is_dir():
        for file in indexable_files(path):
            index_with_retry(file)
    elif is_indexable(path):
        index_with_retry(path)
    else:
        drop_tree(relative_path(path))  # deleted, moved away, or no longer worth indexing


def scan_worker() -> None:
    while True:
        time.sleep(SCAN_EVERY)
        if settings.get("rag") and index_status["state"] not in ("indexing", "waiting"):
            try:
                scan()
            except Exception:
                log.exception("The index scan failed; trying again in %s s.", SCAN_EVERY)


def scan() -> None:
    """Catch edits made outside Forgeline (an editor, git, a copied file) and check chunks the side model missed."""
    index_status["problem"] = ""
    present, changed = set(), False
    for path in indexable_files(WORKSPACE):
        relative = relative_path(path)
        present.add(relative)
        modified = path.stat().st_mtime
        if indexed_mtimes.get(relative) != modified:
            index_with_retry(path)
            index_status["last_lag"] = round(time.time() - modified)
            changed = True
    for relative in list(indexed_mtimes):
        if relative not in present:
            indexed_mtimes.pop(relative)
            drop_file(relative)
            changed = True
    for relative in list(index_status["skipped"]):
        if relative not in present:  # a file that couldn't be read is gone, so it no longer counts
            index_status["skipped"].pop(relative)
    index_status.update(done=len(present), total=len(present))
    reembedded = reembed_stale(len(present))
    score_unchecked()
    if changed or reembedded:
        log_index(len(present))
    index_status["last_scan"] = datetime.now(timezone.utc).isoformat()


def log_index(files: int) -> None:
    """One index event: its size, what the classifier left out, and how far behind the files are."""
    with db.connect() as connection:
        chunks = connection.execute(
            "SELECT count(*) AS n FROM chunks WHERE workspace = %s", (str(WORKSPACE),)
        ).fetchone()["n"]
        left_out = 0
        if settings.get("rag_classifier"):
            left_out = connection.execute(
                "SELECT count(*) AS n FROM chunks WHERE workspace = %s AND safe_score IS NOT NULL AND safe_score < %s",
                (str(WORKSPACE), settings.get("rag_unsafe_below")),
            ).fetchone()["n"]
    rag_events.record("index", {
        "files": files, "chunks": chunks, "left_out": left_out, "freshness_lag": index_status["last_lag"],
    })


def reembed_stale(file_count: int) -> bool:
    """Re-index files embedded with another model, so search, which only uses the current model's rows, finds them."""
    paths = stale_paths()
    if not paths:
        return False
    try:
        size = len(embed(["dimension check"], "document")[0])
    except httpx.HTTPError:
        return False  # tried again at the next scan
    if size != EMBED_DIMENSIONS:
        index_status["problem"] = (f"The embedding model gives {size} numbers per vector; the index needs "
                                   f"{EMBED_DIMENSIONS}. Pick a model with {EMBED_DIMENSIONS}.")
        return False
    index_status.update(state="indexing", done=0, total=len(paths))
    try:
        for relative in paths:
            path = WORKSPACE / relative
            if path.is_file():
                index_with_retry(path)
            else:
                drop_file(relative)
            index_status["done"] += 1
    finally:
        index_status.update(state="ready", done=file_count, total=file_count)
    return True


def stale_paths() -> list[str]:
    with db.connect() as connection:
        rows = connection.execute(
            "SELECT DISTINCT path FROM chunks WHERE workspace = %s AND embed_model IS DISTINCT FROM %s",
            (str(WORKSPACE), settings.get("embedding_model")),
        ).fetchall()
    return [row["path"] for row in rows]


def in_index_scope(path: Path) -> bool:
    """Inside the main workspace, and not in a worktree or a skipped folder."""
    if not path.is_relative_to(WORKSPACE):
        return False
    folder = WORKSPACE
    for part in path.relative_to(WORKSPACE).parts[:-1]:
        folder = folder / part
        if part in SKIPPED_FOLDERS or is_worktree(folder):
            return False
    return True


def index_all() -> None:
    """Bring the index in line with the workspace: new and changed files indexed, vanished ones dropped."""
    files = list(indexable_files(WORKSPACE))
    index_status.update(state="indexing", done=0, total=len(files), problem="", skipped={})
    for path in files:
        index_with_retry(path)
        index_status["done"] += 1
    present = {relative_path(path) for path in files}
    for relative in indexed_paths():
        if relative not in present:
            drop_file(relative)
    index_status["state"] = "ready"
    log_index(len(files))
    index_status["last_scan"] = datetime.now(timezone.utc).isoformat()


def index_with_retry(path: Path) -> None:
    """Index one file, waiting while the embedding service is down; a file that can't be read is skipped."""
    relative = relative_path(path)
    try:
        modified = path.stat().st_mtime  # read first, so an edit made while indexing is caught by the next scan
    except OSError:
        drop_file(relative)  # gone since it was listed
        return
    state_before = index_status["state"]
    while True:
        try:
            index_file(path)
            index_status["skipped"].pop(relative, None)
            break
        except (ValueError, OSError) as error:
            index_status["skipped"][relative] = str(error)
            drop_file(relative)
            rag_events.record("file", {"path": relative, "status": "skipped", "reason": str(error)})
            break
        except httpx.HTTPError:
            index_status.update(state="waiting", problem="Can't reach the embedding service; trying again every 30 s.")
            time.sleep(RETRY_WAIT)
            index_status.update(state=state_before, problem="")
    indexed_mtimes[relative] = modified


def relative_path(path: Path) -> str:
    return path.relative_to(WORKSPACE).as_posix()


def indexed_paths() -> list[str]:
    with db.connect() as connection:
        rows = connection.execute("SELECT DISTINCT path FROM chunks WHERE workspace = %s", (str(WORKSPACE),)).fetchall()
    return [row["path"] for row in rows]


def index_file(path: Path) -> bool:
    """Chunk, embed and store one workspace file; False when it hasn't changed since it was indexed."""
    relative = relative_path(path)
    file_hash = hashlib.sha256(path.read_bytes()).hexdigest()
    if stored_file_hash(relative) == file_hash:
        return False
    entry = {"path": relative, "status": "indexed", "steps": [], "ocr_pages": 0, "masked": []}
    started = time.monotonic()
    chunks = file_chunks(path, relative, entry)
    with step(entry, "embed"):
        vectors = chunk_vectors(chunks)
    with step(entry, "safety check"):
        for chunk, score in zip(chunks, safety_scores(chunks)):
            chunk["safe_score"] = score
    modified = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
    with step(entry, "save"):
        save_chunks(relative, chunks, vectors, file_hash, modified)
    entry.update(chunks=len(chunks), ms=round((time.monotonic() - started) * 1000))
    rag_events.record("file", entry)  # the Documents panel's indexing log
    return True


@contextmanager
def step(entry: dict, name: str):
    """Add how long the block took to the file's log entry, in ms; a list, as JSONB doesn't keep key order."""
    started = time.monotonic()
    yield
    entry["steps"].append([name, round((time.monotonic() - started) * 1000)])


def drop_file(relative: str) -> None:
    with db.connect() as connection:
        connection.execute("DELETE FROM chunks WHERE workspace = %s AND path = %s", (str(WORKSPACE), relative))


def drop_tree(relative: str) -> None:
    """Drop a file's rows, or every file's under a folder."""
    with db.connect() as connection:
        connection.execute(
            "DELETE FROM chunks WHERE workspace = %s AND (path = %s OR starts_with(path, %s))",
            (str(WORKSPACE), relative, relative + "/"),
        )


def stored_file_hash(relative: str) -> str | None:
    """The hash the file had when indexed with the current embedding model, if it was."""
    with db.connect() as connection:
        row = connection.execute(
            "SELECT file_hash FROM chunks WHERE workspace = %s AND path = %s AND embed_model = %s LIMIT 1",
            (str(WORKSPACE), relative, settings.get("embedding_model")),
        ).fetchone()
    return row["file_hash"] if row else None


def file_chunks(path: Path, relative: str, entry: dict) -> list[dict]:
    """The file's chunks, ready to embed; entry gets the steps' times, OCR pages and masked secrets."""
    with step(entry, "read"):
        parsed = parse(path)
    entry["ocr_pages"] = sum(1 for piece in parsed["pieces"] if piece.get("ocr"))
    summary = ""
    if parsed["pieces"] and settings.get("rag_file_summary"):
        with step(entry, "summary"):
            text, _ = masked("".join(piece["text"] for piece in parsed["pieces"]))  # secrets don't reach the side model
            summary = file_summary(relative, text)
    chunks = []
    with step(entry, "chunk"):
        for piece in parsed["pieces"]:
            for chunk in structured(piece, parsed["kind"]):
                chunk = with_header(chunk, relative, summary)
                chunk["kind"] = parsed["kind"]
                chunk["text"], kinds = masked(chunk["text"])
                if kinds:
                    log.warning("Masked %s in %s lines %s-%s before indexing it.",
                                ", ".join(kinds), relative, chunk["start_line"], chunk["end_line"])
                for kind in kinds:
                    if kind not in entry["masked"]:
                        entry["masked"].append(kind)
                chunk["hash"] = hashlib.sha256(searchable(chunk).encode()).hexdigest()
                chunk["flagged"] = bool(INJECTION.search(chunk["text"]))
                chunks.append(chunk)
    return chunks


def masked(text: str) -> tuple[str, list[str]]:
    """The text with each secret swapped for a placeholder, so the rest of the chunk stays searchable."""
    kinds = []
    for kind, pattern in FILE_SECRETS:
        text, count = pattern.subn(f"[removed: {kind}]", text)
        if count:
            kinds.append(kind)

    def card(match: re.Match) -> str:
        if not passes_luhn(match.group()):
            return match.group()
        if "card number" not in kinds:
            kinds.append("card number")
        return "[removed: card number]"

    return CARD_NUMBER.sub(card, text), kinds


def passes_luhn(number: str) -> bool:
    """The checksum every real card number passes, so order numbers and phone numbers don't count."""
    digits = [int(d) for d in number if d.isdigit()]
    total = 0
    for position, digit in enumerate(reversed(digits)):
        if position % 2 == 1:
            digit *= 2
            if digit > 9:
                digit -= 9
        total += digit
    return total % 10 == 0


def searchable(chunk: dict) -> str:
    """What is embedded and keyword-indexed: the header too, so its file and section names match."""
    return chunk["header"] + "\n" + chunk["text"]


def keyword_text(chunk: dict) -> str:
    """The searchable text with the header's names split into words, so "leave policy" matches leave-policy.md."""
    return searchable(chunk) + "\n" + NAME_PUNCTUATION.sub(" ", chunk["header"])


def chunk_vectors(chunks: list[dict]) -> list[str]:
    """A vector per chunk; text already embedded with this model reuses its vector instead of a new call."""
    vectors = stored_vectors([chunk["hash"] for chunk in chunks])
    new = {}
    for chunk in chunks:
        if chunk["hash"] not in vectors:
            new[chunk["hash"]] = searchable(chunk)
    hashes = list(new)
    for start in range(0, len(hashes), EMBED_BATCH):
        batch = hashes[start:start + EMBED_BATCH]
        for text_hash, vector in zip(batch, embed([new[h] for h in batch], "document")):
            vectors[text_hash] = as_vector(vector)
    return [vectors[chunk["hash"]] for chunk in chunks]


def stored_vectors(hashes: list[str]) -> dict[str, str]:
    with db.connect() as connection:
        rows = connection.execute(
            """SELECT DISTINCT ON (text_hash) text_hash, embedding::text AS vector FROM chunks
               WHERE workspace = %s AND text_hash = ANY(%s) AND embed_model = %s""",
            (str(WORKSPACE), hashes, settings.get("embedding_model")),
        ).fetchall()
    return {row["text_hash"]: row["vector"] for row in rows}


def save_chunks(relative: str, chunks: list[dict], vectors: list[str], file_hash: str, modified: datetime) -> None:
    """Replace the file's rows in one transaction, so a search never sees it half indexed."""
    source = "attached" if relative.startswith("documents/") else "workspace"
    rows = []
    for chunk, vector in zip(chunks, vectors):
        rows.append((
            str(WORKSPACE), relative, source, chunk["start_line"], chunk["end_line"], chunk["page"],
            chunk["symbol"], chunk["section"], chunk["kind"], chunk["text"], chunk["hash"], file_hash, modified,
            vector, settings.get("embedding_model"), keyword_text(chunk), chunk["flagged"], chunk["safe_score"],
        ))
    with db.connect() as connection:
        connection.execute("DELETE FROM chunks WHERE workspace = %s AND path = %s", (str(WORKSPACE), relative))
        connection.cursor().executemany(
            """INSERT INTO chunks (workspace, path, source, start_line, end_line, page, symbol, section, kind, text,
                                   text_hash, file_hash, file_mtime, embedding, embed_model, keywords, flagged,
                                   safe_score)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::vector, %s,
                       to_tsvector('english', %s), %s, %s)""",
            rows,
        )
