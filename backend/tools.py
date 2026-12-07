"""Tools the model can call. To add one: write it, give it a schema, register it in setup_tools()."""

import ipaddress
import json
import os
import re
import shlex
import signal
import socket
import subprocess
import sys
from collections.abc import Callable, Iterator
from fnmatch import fnmatch
from html.parser import HTMLParser
from itertools import product
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx

from backend import settings

# The sandbox: the only folder the tools can reach, so the agent can't change Forgeline itself.
# Read once at startup: everything below builds on it, so changing it needs a restart.
WORKSPACE = Path(settings.get("workspace")).expanduser().resolve()
WORKSPACE.mkdir(parents=True, exist_ok=True)

MAX_FILE_CHARS = 6000  # so one tool result can't fill the context
MAX_RESULTS = 200
SKIPPED_FOLDERS = {".git", "node_modules", ".venv", "__pycache__", ".next"}
MAX_SEARCH_FILE_SIZE = 1_000_000  # bytes; skips logs and data dumps

# Allowed programs, each with its only allowed first arguments (None = any).
ALLOWED_COMMANDS = {
    "ls": None,
    "pwd": None,
    "cat": None,
    "head": None,
    "tail": None,
    "wc": None,
    "grep": None,
    "find": None,
    "echo": None,
    "date": None,
    "git": {"status", "log", "diff", "show"},
    "python3": {"--version"},  # not "python3 script.py": that could do anything
    "node": {"--version"},
    "npm": {"--version", "list", "ls"},
}
# Arguments that would let an allowed program change files or run other programs.
BLOCKED_ARGUMENTS = {"-delete", "-exec", "-execdir", "-ok", "-okdir", "-fprint", "-fprintf", "-fls"}
SHELL_CHARACTERS = set(";&|<>`$\n")
COMMAND_TIMEOUT = 15  # seconds
# Stops git in workspace/ from finding Forgeline's own repository above it.
GIT_ENV = {**os.environ, "GIT_CEILING_DIRECTORIES": str(WORKSPACE.parent)}
PYTHON_TIMEOUT = 30  # seconds
PYTHON = os.path.realpath(sys.executable)
# macOS sandbox: no network, writes only in the workspace, and no reading the home folder (API keys).
PYTHON_SANDBOX = """(version 1)
(allow default)
(deny network*)
(deny file-write*)
(allow file-write* (subpath (param "WORKSPACE")) (subpath "/private/tmp") (literal "/dev/null"))
(deny file-read* (subpath (param "HOME")))
(allow file-read-metadata)
(allow file-read* (subpath (param "WORKSPACE")) (subpath (param "PYTHON_HOME")))"""
FETCH_TIMEOUT = 15  # seconds
MAX_FETCH_BYTES = 2_000_000
MAX_REDIRECTS = 5
SEARCH_URL = "https://html.duckduckgo.com/html/"
MAX_SEARCH_RESULTS = 8
SKIPPED_HTML_TAGS = {"script", "style", "noscript", "svg", "template"}
BLOCK_HTML_TAGS = {
    "p", "div", "br", "li", "tr", "pre", "table", "ul", "ol", "blockquote", "title",
    "section", "article", "header", "footer", "h1", "h2", "h3", "h4", "h5", "h6",
}
WORKTREES_FOLDER = "worktrees"  # inside each repo: worktrees/<branch>
BRANCH_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


# ---- Helpers ----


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


# ---- Tools ----


def read_file(path: str, offset: int = 1, limit: int = 2000) -> str:
    try:
        target = safe_path(path)
    except ValueError as error:
        return f"Error: {error}"
    if not target.is_file():
        return f"Error: {path} is not a file."
    try:
        lines = target.read_text(encoding="utf-8").splitlines()
    except UnicodeDecodeError:
        return f"Error: {path} is not a text file."

    start = max(0, offset - 1)
    selected = lines[start : start + limit]
    if not selected:
        return "(empty file)" if not lines else f"Error: {path} has only {len(lines)} lines."
    numbered = "\n".join(f"{n:>6}\t{line}" for n, line in enumerate(selected, start=start + 1))
    return cut_off(numbered)


def write_file(path: str, content: str) -> str:
    try:
        target = writable_path(path)
    except ValueError as error:
        return f"Error: {error}"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return f"Wrote {len(content)} characters to {path}."


def edit_file(path: str, old_string: str, new_string: str) -> str:
    try:
        target = writable_path(path)
    except ValueError as error:
        return f"Error: {error}"
    if not target.is_file():
        return f"Error: {path} is not a file."
    if not old_string:
        return "Error: old_string is empty. Give the exact text to replace."

    content = target.read_text(encoding="utf-8")
    count = content.count(old_string)
    if count == 0:
        return f"Error: old_string was not found in {path}. Use read_file to check the current text."
    if count > 1:
        return (
            f"Error: old_string appears {count} times in {path}. "
            "Include more surrounding lines so it matches only once."
        )
    target.write_text(content.replace(old_string, new_string, 1), encoding="utf-8")
    return f"Edited {path}: replaced 1 occurrence."


def delete_file(path: str) -> str:
    try:
        target = writable_path(path)
    except ValueError as error:
        return f"Error: {error}"
    if target == WORKSPACE:
        return "Error: the workspace itself cannot be deleted."
    if target.is_file():
        target.unlink()
        return f"Deleted {path}."
    if not target.is_dir():
        return f"Error: {path} does not exist."
    if any(target.iterdir()):
        return f"Error: {path} is a folder with files in it. Delete its files first."
    target.rmdir()
    return f"Deleted the empty folder {path}."


def move_file(source: str, destination: str) -> str:
    try:
        old, new = writable_path(source), writable_path(destination)
    except ValueError as error:
        return f"Error: {error}"
    if not old.exists():
        return f"Error: {source} does not exist."
    if old == WORKSPACE or new.is_relative_to(old):
        return f"Error: {source} cannot be moved into itself."
    if new.exists():
        return f"Error: {destination} already exists."
    new.parent.mkdir(parents=True, exist_ok=True)
    old.rename(new)
    return f"Moved {source} to {destination}."


def list_files(pattern: str, path: str = "") -> str:
    try:
        folder = safe_path(path)
    except ValueError as error:
        return f"Error: {error}"
    if not folder.is_dir():
        return f"Error: {path} is not a folder."

    files = [
        str(file.relative_to(WORKSPACE))
        for file in walk_files(folder)
        if matches_glob(str(file.relative_to(folder)), pattern)
    ]
    if not files:
        return f"No files matching {pattern} in {path or '.'}"
    result = "\n".join(files[:MAX_RESULTS])
    if len(files) > MAX_RESULTS:
        result += f"\n... and {len(files) - MAX_RESULTS} more files"
    return result


def search_files(pattern: str, path: str = "", file_pattern: str = "") -> str:
    try:
        folder = safe_path(path)
    except ValueError as error:
        return f"Error: {error}"
    if not folder.is_dir():
        return f"Error: {path} is not a folder."
    try:
        regex = re.compile(pattern)
    except re.error as error:
        return f"Error: invalid regular expression: {error}"

    matches = []
    for file in walk_files(folder):
        if file_pattern and not matches_glob(str(file.relative_to(folder)), file_pattern):
            continue
        if file.stat().st_size > MAX_SEARCH_FILE_SIZE:
            continue
        try:
            lines = file.read_text(encoding="utf-8").splitlines()
        except (UnicodeDecodeError, OSError):
            continue  # binary or unreadable
        for number, line in enumerate(lines, start=1):
            if regex.search(line):
                matches.append(f"{file.relative_to(WORKSPACE)}:{number}: {line.strip()[:200]}")
                if len(matches) >= MAX_RESULTS:
                    return "\n".join(matches) + f"\n... (stopped at {MAX_RESULTS} matches)"
    return "\n".join(matches) or f"No matches for {pattern}"


def run_command(command: str) -> str:
    if any(character in command for character in SHELL_CHARACTERS):
        return "Error: ; & | < > ` $ are not allowed. Run one simple command at a time."
    try:
        args = shlex.split(command)
    except ValueError as error:
        return f"Error: could not read the command: {error}"
    if not args:
        return "Error: the command is empty."

    program, rest = args[0], args[1:]
    if program not in ALLOWED_COMMANDS:
        return f"Error: {program} is not allowed. Allowed: {', '.join(sorted(ALLOWED_COMMANDS))}."
    allowed_first = ALLOWED_COMMANDS[program]
    if allowed_first is not None and (not rest or rest[0] not in allowed_first):
        options = ", ".join(f"{program} {first}" for first in sorted(allowed_first))
        return f"Error: {program} is only allowed as: {options}."
    for arg in rest:
        if arg in BLOCKED_ARGUMENTS or arg.startswith("--output"):
            return f"Error: {arg} is not allowed."
        if arg.startswith(("/", "~")) or ".." in arg:
            return f"Error: {arg} points outside the workspace."

    try:
        # No shell: the command runs exactly as split above.
        result = subprocess.run(
            args, cwd=WORKSPACE, env=GIT_ENV, capture_output=True, text=True, timeout=COMMAND_TIMEOUT
        )
    except FileNotFoundError:
        return f"Error: {program} is not installed."
    except subprocess.TimeoutExpired:
        return f"Error: the command took longer than {COMMAND_TIMEOUT} seconds and was stopped."
    output = (result.stdout + result.stderr) or "(no output)"
    return f"Exit code {result.returncode}\n{cut_off(output)}"


def run_python(path: str) -> str:
    """Run a script, or a folder's unit tests, in the sandbox."""
    try:
        target = safe_path(path)
    except ValueError as error:
        return f"Error: {error}"
    if target.is_dir():
        folder, args = target, ["-m", "unittest", "discover"]
    elif target.suffix == ".py" and target.is_file():
        folder, args = target.parent, [target.name]
    else:
        return f"Error: {path} is not a .py file or a folder."
    if not Path("/usr/bin/sandbox-exec").exists():
        return "Error: run_python needs the macOS sandbox, so it only works on macOS."

    sandbox = [
        "/usr/bin/sandbox-exec", "-p", PYTHON_SANDBOX,
        "-D", f"WORKSPACE={WORKSPACE}", "-D", f"HOME={Path.home().resolve()}", "-D", f"PYTHON_HOME={sys.base_prefix}",
    ]
    env = {"PATH": "/usr/bin:/bin", "HOME": str(WORKSPACE), "TMPDIR": "/private/tmp", "PYTHONDONTWRITEBYTECODE": "1"}
    process = subprocess.Popen(
        [*sandbox, PYTHON, "-I", *args], cwd=folder, env=env,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True,
    )
    try:
        output, _ = process.communicate(timeout=PYTHON_TIMEOUT)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        process.communicate()
        return f"Error: it ran longer than {PYTHON_TIMEOUT} seconds and was stopped."
    return f"Exit code {process.returncode}\n{cut_off(output or '(no output)')}"


class PageText(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.skipping = 0

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag in SKIPPED_HTML_TAGS:
            self.skipping += 1
        elif tag in BLOCK_HTML_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in SKIPPED_HTML_TAGS:
            self.skipping = max(0, self.skipping - 1)
        elif tag in BLOCK_HTML_TAGS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self.skipping:
            self.parts.append(data)


def html_to_text(html: str) -> str:
    parser = PageText()
    parser.feed(html)
    parser.close()
    lines = (" ".join(line.split()) for line in "".join(parser.parts).splitlines())
    return "\n".join(line for line in lines if line)


def check_url(url: str) -> None:
    """Raises ValueError unless the URL is http(s) on a public address."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("only http and https URLs work.")
    try:
        addresses = {info[4][0] for info in socket.getaddrinfo(parts.hostname, None)}
    except socket.gaierror:
        raise ValueError(f"could not find {parts.hostname}.")
    if not all(ipaddress.ip_address(address.split("%")[0]).is_global for address in addresses):
        raise ValueError(f"{parts.hostname} is a local or private address.")


def fetch_url(url: str) -> str:
    """Read a web page as text."""
    try:
        for _ in range(MAX_REDIRECTS + 1):
            check_url(url)
            with httpx.stream("GET", url, timeout=FETCH_TIMEOUT, headers={"User-Agent": "Forgeline"}) as response:
                if response.is_redirect:
                    url = str(response.url.join(response.headers["location"]))
                    continue
                kind = response.headers.get("content-type", "")
                if kind and not kind.startswith("text/") and "json" not in kind and "xml" not in kind:
                    return f"Error: {url} is not a text page ({kind})."
                body = bytearray()
                for chunk in response.iter_bytes():
                    body += chunk
                    if len(body) > MAX_FETCH_BYTES:
                        break
                text = bytes(body[:MAX_FETCH_BYTES]).decode(response.encoding or "utf-8", errors="replace")
                if "html" in kind:
                    text = html_to_text(text)
                return f"Status {response.status_code}\n{cut_off(text or '(empty page)')}"
        return "Error: too many redirects."
    except ValueError as error:
        return f"Error: {error}"
    except httpx.HTTPError as error:
        return f"Error: could not fetch {url}: {error}"


class SearchResults(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.results: list[dict] = []
        self.field = ""

    def handle_starttag(self, tag: str, attrs: list) -> None:
        attributes = dict(attrs)
        classes = (attributes.get("class") or "").split()
        if tag == "a" and "result__a" in classes:
            href = attributes.get("href") or ""
            url = parse_qs(urlsplit(href).query).get("uddg", [href])[0]
            self.results.append({"title": "", "url": url, "snippet": ""})
            self.field = "title"
        elif tag == "a" and "result__snippet" in classes and self.results:
            self.field = "snippet"

    def handle_endtag(self, tag: str) -> None:
        if tag == "a":
            self.field = ""

    def handle_data(self, data: str) -> None:
        if self.field:
            self.results[-1][self.field] += data


def web_search(query: str) -> str:
    """Search the web with DuckDuckGo."""
    try:
        response = httpx.post(SEARCH_URL, data={"q": query}, headers={"User-Agent": "Mozilla/5.0"}, timeout=FETCH_TIMEOUT)
        response.raise_for_status()
    except httpx.HTTPError as error:
        return f"Error: the search failed: {error}"
    parser = SearchResults()
    parser.feed(response.text)
    results = [r for r in parser.results if "duckduckgo.com/y.js" not in r["url"]][:MAX_SEARCH_RESULTS]
    if not results:
        return f"No results for {query}."
    return "\n\n".join(
        f"{i}. {' '.join(r['title'].split())}\n   {r['url']}\n   {' '.join(r['snippet'].split())}"
        for i, r in enumerate(results, 1)
    )


# ---- Worktrees ----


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


# ---- Skills ----

SKILLS_FOLDER = "skills"  # relative to the workspace
# Skills that ship with Forgeline; a workspace skill with the same name replaces one of these.
BUNDLED_SKILLS = Path(__file__).parent.parent / "skills"


def parse_skill(text: str) -> tuple[dict, str]:
    if not text.startswith("---"):
        return {}, text.strip()
    _, front_matter, instructions = text.split("---", 2)
    fields = {}
    for line in front_matter.strip().splitlines():
        key, colon, value = line.partition(":")
        if colon:
            fields[key.strip()] = value.strip().strip("\"'")
    return fields, instructions.strip()


def find_skills() -> dict[str, dict]:
    """Every skill by name, read on each call; workspace skills override bundled ones."""
    skills = {}
    for file in sorted(BUNDLED_SKILLS.glob("*/SKILL.md")):
        try:
            add_skill(skills, file, file.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError):
            continue
    try:
        folder = safe_path(SKILLS_FOLDER)
    except ValueError:
        return skills  # skills/ is a symlink pointing outside the workspace
    for file in sorted(folder.glob("*/SKILL.md")):
        try:
            # safe_path again: a skill folder could be a symlink pointing outside.
            add_skill(skills, file, safe_path(str(file.relative_to(WORKSPACE))).read_text(encoding="utf-8"))
        except (ValueError, OSError, UnicodeDecodeError):
            continue
    return skills


def add_skill(skills: dict[str, dict], file: Path, text: str) -> None:
    fields, instructions = parse_skill(text)
    name = fields.get("name") or file.parent.name
    skills[name] = {"description": fields.get("description", ""), "instructions": instructions}


def skills_prompt() -> str:
    skills = find_skills()
    if not skills:
        return ""
    lines = "\n".join(f"- {name}: {skill['description']}" for name, skill in skills.items())
    return (
        "Skills:\n"
        "Skills hold detailed instructions for specific tasks. Only their names and "
        "descriptions are listed here. When a task matches a skill, call load_skill "
        "with its name first, then follow its instructions.\n"
        f"{lines}"
    )


def load_skill(skill: str) -> str:
    skills = find_skills()
    if skill not in skills:
        available = ", ".join(skills) or "none"
        return f"Error: there is no skill called {skill}. Available skills: {available}."
    return cut_off(skills[skill]["instructions"]) or "(this skill has no instructions)"


# ---- Tool schemas ----


def schema(name: str, description: str, properties: dict, required: list[str]) -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {"type": "object", "properties": properties, "required": required},
        },
    }


PATH = {"type": "string", "description": "Path relative to the workspace root, e.g. src/app.py"}
FOLDER = {"type": "string", "description": "Folder to look in, relative to the workspace root. Default: the whole workspace."}

READ_FILE_SCHEMA = schema(
    "read_file",
    "Read a text file from the workspace. Each line starts with its line number and a tab; "
    "the numbers are not part of the file.",
    {
        "path": PATH,
        "offset": {"type": "integer", "description": "First line to read, starting at 1. Default: 1."},
        "limit": {"type": "integer", "description": "How many lines to read. Default: 2000."},
    },
    ["path"],
)

WRITE_FILE_SCHEMA = schema(
    "write_file",
    "Create a new file, or replace a whole file, with the given content. "
    "Folders are created as needed. For small changes to an existing file, use edit_file instead.",
    {"path": PATH, "content": {"type": "string", "description": "The complete new content of the file."}},
    ["path", "content"],
)

DELETE_FILE_SCHEMA = schema(
    "delete_file",
    "Delete a file, or an empty folder. This cannot be undone, so only delete what the user asked for "
    "or files you created yourself.",
    {"path": PATH},
    ["path"],
)

MOVE_FILE_SCHEMA = schema(
    "move_file",
    "Move or rename a file or folder. Folders are created as needed; an existing file is never replaced.",
    {
        "source": {"type": "string", "description": "The file or folder to move, relative to the workspace root"},
        "destination": {"type": "string", "description": "Its new path, relative to the workspace root"},
    },
    ["source", "destination"],
)

EDIT_FILE_SCHEMA = schema(
    "edit_file",
    "Replace one exact piece of text in a file. old_string must match the file exactly "
    "(without line numbers) and appear only once; include surrounding lines to make it unique.",
    {
        "path": PATH,
        "old_string": {"type": "string", "description": "The exact text to replace."},
        "new_string": {"type": "string", "description": "The text to put in its place."},
    },
    ["path", "old_string", "new_string"],
)

LIST_FILES_SCHEMA = schema(
    "list_files",
    "List files whose path matches a glob pattern, like **/*.py or src/*.py. "
    "Skips .git, node_modules, .venv, __pycache__ and .next.",
    {"pattern": {"type": "string", "description": "Glob pattern, e.g. **/*.tsx"}, "path": FOLDER},
    ["pattern"],
)

SEARCH_FILES_SCHEMA = schema(
    "search_files",
    "Search file contents with a regular expression. Returns matching lines as path:line: text. "
    "Skips .git, node_modules, .venv, __pycache__ and .next.",
    {
        "pattern": {"type": "string", "description": "Regular expression, e.g. def \\w+\\("},
        "path": FOLDER,
        "file_pattern": {"type": "string", "description": "Only search files matching this glob, e.g. *.py"},
    },
    ["pattern"],
)

RUN_COMMAND_SCHEMA = schema(
    "run_command",
    "Run one simple command in the workspace folder and return its exit code and output. "
    f"Only these programs are allowed: {', '.join(sorted(ALLOWED_COMMANDS))}. "
    "git is limited to status, log, diff and show. "
    "No chaining, pipes or redirects (; & | < > ` $), and no paths outside the workspace.",
    {"command": {"type": "string", "description": "The command to run, e.g. ls -la src"}},
    ["command"],
)

RUN_PYTHON_SCHEMA = schema(
    "run_python",
    "Run Python code to check that it works. Give a .py file to run that script, or a folder to run "
    "its unit tests (python3 -m unittest discover, which finds test_*.py). Returns the exit code and "
    f"output. Runs with Python {sys.version_info.major}.{sys.version_info.minor} and only its standard "
    f"library, no network, can only write inside the workspace, and stops after {PYTHON_TIMEOUT} seconds.",
    {"path": {"type": "string", "description": "A .py file or a folder, relative to the workspace root"}},
    ["path"],
)

FETCH_URL_SCHEMA = schema(
    "fetch_url",
    "Read a web page, like documentation, as plain text. HTML is turned into text; JSON and other "
    "text come back as they are. Only public http and https addresses work, and long pages are cut off.",
    {"url": {"type": "string", "description": "The full URL, e.g. https://docs.python.org/3/library/json.html"}},
    ["url"],
)

WEB_SEARCH_SCHEMA = schema(
    "web_search",
    f"Search the web and get the top {MAX_SEARCH_RESULTS} results, each with a title, URL and short "
    "snippet. Use it to find documentation, error messages or libraries, then read a page with fetch_url.",
    {"query": {"type": "string", "description": "What to search for, e.g. httpx stream timeout"}},
    ["query"],
)

WORKTREE_SCHEMA = schema(
    "worktree",
    "Git worktrees: a second working folder of a git repo, on its own branch, so work there "
    "can't touch the main folder or other worktrees. action=create makes <repo>/worktrees/<branch> "
    "on a new branch from the current commit; action=list shows the repo's worktrees. Use one "
    "per approach (or per sub agent or teammate) to try things side by side. The repo must "
    "already be a git repository.",
    {
        "action": {"type": "string", "enum": ["create", "list"]},
        "repo": {"type": "string", "description": "The repo's folder, relative to the workspace. Default: the workspace itself."},
        "branch": {"type": "string", "description": "create: the new branch, also the folder name, e.g. exp-a"},
    },
    ["action"],
)

LOAD_SKILL_SCHEMA = schema(
    "load_skill",
    "Load the full instructions of a skill listed in the Skills section of the system prompt. "
    "Call it before a task that matches the skill's description.",
    # "skill", not "name": Ollama mistakes {"name": ...} arguments for a tool call and drops it.
    {"skill": {"type": "string", "description": "The skill's name, e.g. python-tests"}},
    ["skill"],
)

# Run by agent.py: it changes the conversation, which only the agent loop has.
UNLOAD_SKILL_SCHEMA = schema(
    "unload_skill",
    "Drop a loaded skill's instructions from the conversation once you're done with that task, "
    "so they stop taking up space. You can load it again later if you need it.",
    {"skill": {"type": "string", "description": "The skill's name, e.g. code-review"}},
    ["skill"],
)

# Run by agent.py, not setup_tools(); only the main agent gets it, so sub agents can't nest.
SUBAGENTS_SCHEMA = schema(
    "run_subagents",
    "Run 2 to 4 independent tasks in parallel, each by a sub agent with its own tools "
    "and a fresh context. Use it only when the tasks don't depend on each other, like "
    "creating separate files. Each task must be self-contained, since a sub agent sees "
    "nothing else. You get their final answers, right away or, if they run in the "
    "background, in a later message.",
    {
        "tasks": {
            "type": "array",
            "items": {"type": "string"},
            "description": "One complete task description per sub agent",
        },
        "agent_type": {
            "type": "string",
            "enum": ["explore", "general"],
            "description": "explore: read-only (find, read, search; can't change files), for "
            "looking into code. general (default): all tools, for tasks that create or edit files.",
        },
    },
    ["tasks"],
)
# Run by agent.py too: it reads the chat's background jobs.
CHECK_BACKGROUND_SCHEMA = schema(
    "check_background",
    "Check on the background jobs started with run_subagents: whether each sub agent is "
    "still running, done or failed. Their results still arrive in a later message.",
    {},
    [],
)

# What an explore sub agent may use: nothing that writes (run_command's list is read-only).
EXPLORE_TOOLS = {"read_file", "list_files", "search_files", "run_command", "fetch_url", "web_search", "load_skill", "unload_skill"}

# "teammate", not "name": Ollama's parser drops calls with a "name" argument.
TEAM_SCHEMA = schema(
    "team",
    "Run a team of teammates. action=hire adds one (give teammate and role). action=run hands "
    "the team a list of tasks: they go into a shared queue, each free teammate takes the next "
    "one itself, and you get every report when the queue is done. action=status lists the "
    "team. Unlike sub agents, teammates keep their history across tasks, so later tasks can "
    "build on earlier ones; the tasks still run in any order, by any teammate.",
    {
        "action": {"type": "string", "enum": ["hire", "run", "status"]},
        "teammate": {"type": "string", "description": "hire: the new teammate's name, e.g. sam"},
        "role": {"type": "string", "description": "hire: what it's for, e.g. python developer"},
        "tasks": {
            "type": "array",
            "items": {"type": "string"},
            "description": "run: one complete task per item, e.g. Create add.py with add(a, b)",
        },
    },
    ["action"],
)


# ---- Registry ----


class ToolRegistry:
    def __init__(self) -> None:
        self.schemas: list[dict] = []
        self.handlers: dict[str, Callable[..., str]] = {}

    def register(self, schema: dict, handler: Callable[..., str]) -> None:
        self.schemas.append(schema)
        self.handlers[schema["function"]["name"]] = handler

    def run(self, name: str, arguments: str) -> str:
        """Run a tool; problems come back as an error message for the model, not a crash."""
        handler = self.handlers.get(name)
        if handler is None:
            return f"Error: there is no tool called {name}."
        try:
            return handler(**json.loads(arguments or "{}"))
        except (json.JSONDecodeError, TypeError) as error:
            return f"Error: bad arguments for {name}: {error}"


def setup_tools() -> ToolRegistry:
    registry = ToolRegistry()
    registry.register(READ_FILE_SCHEMA, read_file)
    registry.register(WRITE_FILE_SCHEMA, write_file)
    registry.register(EDIT_FILE_SCHEMA, edit_file)
    registry.register(DELETE_FILE_SCHEMA, delete_file)
    registry.register(MOVE_FILE_SCHEMA, move_file)
    registry.register(LIST_FILES_SCHEMA, list_files)
    registry.register(SEARCH_FILES_SCHEMA, search_files)
    registry.register(RUN_COMMAND_SCHEMA, run_command)
    registry.register(RUN_PYTHON_SCHEMA, run_python)
    registry.register(FETCH_URL_SCHEMA, fetch_url)
    registry.register(WEB_SEARCH_SCHEMA, web_search)
    registry.register(LOAD_SKILL_SCHEMA, load_skill)
    registry.register(WORKTREE_SCHEMA, worktree)
    return registry
