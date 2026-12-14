"""Attached documents: saved into the workspace's documents/ folder, where the index finds them."""

from pathlib import Path

from backend.doc_index import DOCUMENT_SUFFIXES, MAX_DOCUMENT_BYTES, MAX_TEXT_BYTES
from backend.parsing import KINDS
from backend.workspace import WORKSPACE

FOLDER = WORKSPACE / "documents"
ALLOWED_SUFFIXES = sorted(suffix for suffix, kind in KINDS.items() if kind != "old word")


def save(name: str, data: bytes) -> Path:
    """Save an attached file under a free name; raises ValueError for a bad name, type or size."""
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
    target = free_path(FOLDER / name)
    target.write_bytes(data)
    return target


def free_path(path: Path) -> Path:
    """path, or 'name (2).ext', 'name (3).ext'... if it's taken."""
    number = 2
    candidate = path
    while candidate.exists():
        candidate = path.with_name(f"{path.stem} ({number}){path.suffix}")
        number += 1
    return candidate
