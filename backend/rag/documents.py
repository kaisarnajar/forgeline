"""Attached documents: held until their message is sent, then moved into documents/, where the index finds them."""

import re
import shutil
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from backend import db, settings
from backend.rag.index import DOCUMENT_SUFFIXES, MAX_DOCUMENT_BYTES, MAX_TEXT_BYTES, drop_file
from backend.rag.parsing import KINDS
from backend.workspace import WORKSPACE

FOLDER = WORKSPACE / "documents"
# Outside the workspace, so neither the index nor the agent sees a file whose message wasn't sent.
PENDING = Path(tempfile.gettempdir()) / "forgeline-pending"
PENDING_ID = re.compile(r"[0-9a-f]{32}")
PENDING_DAYS = 1
ALLOWED_SUFFIXES = sorted(suffix for suffix, kind in KINDS.items() if kind != "old word")


def save(name: str, data: bytes) -> dict:
    """Hold an attached file until its message is sent, or reuse an identical sent one; ValueError for a bad file."""
    name = Path(name).name.strip()  # only the file name, never a folder from the upload
    path = Path(name)
    if not name or name.startswith("."):
        raise ValueError("The file needs a name.")
    suffix = path.suffix.lower()
    if suffix == ".doc":
        raise ValueError("an old .doc file: save it as .docx to attach it.")
    if suffix not in ALLOWED_SUFFIXES:
        raise ValueError("this type can't be attached: use PDF, Word (.docx), text, Markdown, HTML or code.")
    limit = MAX_DOCUMENT_BYTES if suffix in DOCUMENT_SUFFIXES else MAX_TEXT_BYTES
    if not data:
        raise ValueError("the file is empty.")
    if len(data) > limit:
        size = f"{limit // 1_000_000} MB" if limit >= 1_000_000 else f"{limit // 1000} KB"
        raise ValueError(f"too big: the limit for this type is {size}.")
    FOLDER.mkdir(exist_ok=True)
    same = same_file(data)
    if same:
        return {"name": same.name, "path": str(same.relative_to(WORKSPACE))}
    pending_id = uuid.uuid4().hex
    (PENDING / pending_id).mkdir(parents=True)
    (PENDING / pending_id / name).write_bytes(data)
    return {"name": name, "pending_id": pending_id}


def send(pending_ids: list[str]) -> list[Path]:
    """Move held files into documents/ now their message is sent; one already there is reused, a missing one skipped."""
    FOLDER.mkdir(exist_ok=True)
    sent = []
    for pending_id in pending_ids:
        held = pending_file(pending_id)
        if not held:
            continue
        same = same_file(held.read_bytes())  # the same file attached twice before sending
        if same:
            sent.append(same)
        else:
            target = free_path(FOLDER / held.name)
            shutil.move(held, target)
            sent.append(target)
        discard(pending_id)
    return sent


def discard(pending_id: str) -> None:
    """Delete a held file whose message won't be sent."""
    if PENDING_ID.fullmatch(pending_id):
        shutil.rmtree(PENDING / pending_id, ignore_errors=True)


def sweep_pending() -> None:
    """Delete held files left behind by a closed tab or a blocked message."""
    if not PENDING.is_dir():
        return
    cutoff = time.time() - PENDING_DAYS * 86400
    for folder in PENDING.iterdir():
        if folder.stat().st_mtime < cutoff:
            shutil.rmtree(folder, ignore_errors=True)


def pending_file(pending_id: str) -> Path | None:
    if not PENDING_ID.fullmatch(pending_id) or not (PENDING / pending_id).is_dir():
        return None
    return next((PENDING / pending_id).iterdir(), None)


def listing() -> list[dict]:
    """Every attached document, newest first, with how many chunks the index holds for it."""
    if not FOLDER.is_dir():
        return []
    with db.connect() as connection:
        rows = connection.execute(
            "SELECT path, count(*) AS chunks FROM chunks WHERE workspace = %s AND path LIKE 'documents/%%' GROUP BY path",
            (str(WORKSPACE),),
        ).fetchall()
    counts = {row["path"]: row["chunks"] for row in rows}
    documents = []
    for path in FOLDER.iterdir():
        if path.is_file() and not path.name.startswith("."):
            relative = str(path.relative_to(WORKSPACE))
            info = path.stat()
            documents.append({
                "name": path.name,
                "path": relative,
                "size": info.st_size,
                "added": datetime.fromtimestamp(info.st_mtime, timezone.utc).isoformat(),
                "chunks": counts.get(relative, 0),
            })
    return sorted(documents, key=lambda document: document["added"], reverse=True)


def delete(name: str) -> None:
    """Delete an attached document and its chunks; raises ValueError if there is none by that name."""
    path = FOLDER / name
    if Path(name).name != name or not path.is_file():
        raise ValueError(f"No attached document is called {name}.")
    drop_file(path.relative_to(WORKSPACE).as_posix())
    path.unlink()


def chunks(name: str) -> list[dict]:
    """An attached document's chunks as the index stores them; raises ValueError if there is no such document."""
    path = FOLDER / name
    if Path(name).name != name or not path.is_file():
        raise ValueError(f"No attached document is called {name}.")
    with db.connect() as connection:
        rows = connection.execute(
            """SELECT page, start_line, end_line, section, symbol, text, flagged, safe_score FROM chunks
               WHERE workspace = %s AND path = %s ORDER BY page NULLS FIRST, start_line""",
            (str(WORKSPACE), path.relative_to(WORKSPACE).as_posix()),
        ).fetchall()
    checked = settings.get("rag_classifier")
    for row in rows:
        score = row["safe_score"]
        row["left_out"] = bool(checked and score is not None and score < settings.get("rag_unsafe_below"))
    return rows


def same_file(data: bytes) -> Path | None:
    """An attached file with exactly these bytes, so attaching it again doesn't index a second copy."""
    for path in FOLDER.iterdir():
        if path.is_file() and path.stat().st_size == len(data) and path.read_bytes() == data:
            return path
    return None


def free_path(path: Path) -> Path:
    """path, or 'name (2).ext', 'name (3).ext'... if it's taken."""
    number = 2
    candidate = path
    while candidate.exists():
        candidate = path.with_name(f"{path.stem} ({number}){path.suffix}")
        number += 1
    return candidate
