"""The document index: which workspace files are searched, cut into chunks with vectors."""

import os
from collections.abc import Iterator
from fnmatch import fnmatch
from pathlib import Path

import httpx

from backend.chunking import CHARS_PER_TOKEN
from backend.model import ask_model
from backend.prompts import FILE_SUMMARY_PROMPT
from backend.workspace import SKIPPED_FOLDERS

MAX_TEXT_BYTES = 200_000  # bigger text files are mostly data or generated
MAX_DOCUMENT_BYTES = 20_000_000
DOCUMENT_SUFFIXES = {".pdf", ".docx"}
LOCKFILES = {"package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock", "Pipfile.lock", "Cargo.lock",
             "composer.lock", "Gemfile.lock", "uv.lock", "go.sum"}
GENERATED = ["*.min.js", "*.min.css", "*.map", "*.pyc"]  # they repeat words and would win searches unfairly
SUMMARY_INPUT_TOKENS = 2000  # the start of a file says what it is; reading all of it costs more for little gain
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
