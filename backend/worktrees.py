"""The worktree tool: a second working folder of a git repo, on its own branch."""

import re
import subprocess
from pathlib import Path

from backend.workspace import COMMAND_TIMEOUT, GIT_ENV, WORKSPACE, safe_path

WORKTREES_FOLDER = "worktrees"  # inside each repo: worktrees/<branch>
BRANCH_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


def git(repo: Path, *args: str) -> str:
    """Run git in a repo; returns its output, or raises ValueError with git's error."""
    result = subprocess.run(
        ["git", *args], cwd=repo, env=GIT_ENV, capture_output=True, text=True, timeout=COMMAND_TIMEOUT
    )
    if result.returncode != 0:
        raise ValueError(result.stderr.strip() or f"git {args[0]} failed")
    return result.stdout


def git_repo(path: str) -> Path:
    """The repo at path; raises ValueError unless it's a git repo's main folder."""
    repo = safe_path(path)
    if not (repo / ".git").is_dir():  # a worktree has a .git file, not a folder
        raise ValueError(f"{path} is not a git repository. Worktrees need one first (Forgeline doesn't run git init).")
    return repo


def list_worktrees(repo: Path) -> str:
    lines = []
    for line in git(repo, "worktree", "list").splitlines():
        folder, rest = line.split(maxsplit=1)
        path = Path(folder).resolve()
        shown = path.relative_to(WORKSPACE).as_posix() if path.is_relative_to(WORKSPACE) else str(path)
        lines.append(f"{shown}  {rest}")
    return "\n".join(lines)


def worktree(action: str, repo: str = ".", branch: str = "") -> str:
    try:
        folder = git_repo(repo)
        if action == "list":
            return list_worktrees(folder)
        if action != "create":
            return "Error: action must be create or list."
        if not BRANCH_PATTERN.fullmatch(branch):
            return "Error: give a branch name of letters, digits, dots, dashes or underscores, e.g. exp-a."
        git(folder, "worktree", "add", f"{WORKTREES_FOLDER}/{branch}", "-b", branch)
    except (ValueError, OSError, subprocess.TimeoutExpired) as error:
        return f"Error: {error}"

    # Keep the worktrees out of the main folder's git status.
    exclude = folder / ".git" / "info" / "exclude"
    exclude.parent.mkdir(exist_ok=True)
    current = exclude.read_text(errors="replace") if exclude.exists() else ""
    if f"/{WORKTREES_FOLDER}/" not in current:
        with exclude.open("a") as file:
            file.write(f"\n/{WORKTREES_FOLDER}/\n")
    path = (folder / WORKTREES_FOLDER / branch).relative_to(WORKSPACE).as_posix()
    return f"Created {path} on the new branch {branch}. Work there; the main folder is untouched.\n\n{list_worktrees(folder)}"


def all_worktrees() -> str:
    """Every repo in the workspace (itself, or a folder one level down) with its worktrees."""
    repos = [WORKSPACE] + sorted(p for p in WORKSPACE.iterdir() if (p / ".git").is_dir())
    found = [list_worktrees(repo) for repo in repos if (repo / ".git").is_dir()]
    return "\n\n".join(found) or "No git repositories in the workspace."
