"""The workspace folder and the shared helpers every tool uses to stay inside it."""

import os
from collections.abc import Iterator
from fnmatch import fnmatch
from itertools import product
from pathlib import Path

from backend import settings

# The only folder the tools can reach; read once at startup, so changing it needs a restart.
WORKSPACE = Path(settings.get("workspace")).expanduser().resolve()
WORKSPACE.mkdir(parents=True, exist_ok=True)

MAX_FILE_CHARS = 6000  # so one tool result can't fill the context
SKIPPED_FOLDERS = {".git", "node_modules", ".venv", "__pycache__", ".next"}
COMMAND_TIMEOUT = 15  # seconds
# Stops git in workspace/ from finding Forgeline's own repository above it.
GIT_ENV = {**os.environ, "GIT_CEILING_DIRECTORIES": str(WORKSPACE.parent)}


def cut_off(text: str) -> str:
    if len(text) <= MAX_FILE_CHARS:
        return text
    return text[:MAX_FILE_CHARS] + f"\n... (cut off: {len(text)} characters in total)"


def safe_path(path: str) -> Path:
    """The sandbox check for every file tool; raises ValueError outside the workspace."""
    # resolve() follows "..", absolute paths and symlinks, so all escapes land outside WORKSPACE.
    target = (WORKSPACE / path).resolve()
    if not target.is_relative_to(WORKSPACE):
        raise ValueError(
            f"{path} is outside the workspace. All file operations must stay inside the workspace folder."
        )
    return target


def writable_path(path: str) -> Path:
    """Like safe_path, but also refuses .git, where a change could break the repo or run hooks."""
    target = safe_path(path)
    if ".git" in target.relative_to(WORKSPACE).parts:
        raise ValueError(f"{path} is inside .git, which cannot be changed.")
    return target


def walk_files(folder: Path) -> Iterator[Path]:
    """Every file under folder, in a stable order, skipping SKIPPED_FOLDERS."""
    for root, folders, files in os.walk(folder):
        folders[:] = sorted(f for f in folders if f not in SKIPPED_FOLDERS)
        for name in sorted(files):
            yield Path(root) / name


def matches_glob(relative_path: str, pattern: str) -> bool:
    """fnmatch where every "**/" is optional, so src/**/*.py also matches src/app.py."""
    first, *rest = pattern.split("**/")
    for kept in product(["**/", ""], repeat=len(rest)):
        if fnmatch(relative_path, first + "".join(k + piece for k, piece in zip(kept, rest))):
            return True
    return False
