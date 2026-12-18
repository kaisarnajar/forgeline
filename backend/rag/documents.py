"""Attached documents: saved into the workspace's documents/ folder, where the index finds them."""

from datetime import datetime, timezone
from pathlib import Path

from backend import db
from backend.rag.index import DOCUMENT_SUFFIXES, MAX_DOCUMENT_BYTES, MAX_TEXT_BYTES, drop_file
from backend.rag.parsing import KINDS
from backend.workspace import WORKSPACE

FOLDER = WORKSPACE / "documents"
ALLOWED_SUFFIXES = sorted(suffix for suffix, kind in KINDS.items() if kind != "old word")


def save(name: str, data: bytes) -> Path:
    """Save an attached file under a free name, or reuse an identical one; raises ValueError for a bad name, type or size."""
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
        return same
    target = free_path(FOLDER / name)
    target.write_bytes(data)
    return target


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
