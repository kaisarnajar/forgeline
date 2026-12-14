"""Turn a file into clean text for the document index, with where each piece came from."""

from pathlib import Path

from backend.web import html_to_text

KINDS = {
    ".py": "python", ".js": "javascript", ".jsx": "javascript", ".ts": "typescript", ".tsx": "typescript",
    ".go": "go", ".rs": "rust", ".java": "java", ".c": "c", ".h": "c", ".cpp": "cpp", ".cs": "csharp",
    ".rb": "ruby", ".php": "php", ".sh": "shell", ".sql": "sql", ".css": "css",
    ".md": "markdown", ".markdown": "markdown", ".txt": "text", ".rst": "text",
    ".html": "html", ".htm": "html", ".json": "json", ".yaml": "yaml", ".yml": "yaml", ".toml": "toml",
    ".pdf": "pdf", ".docx": "word",
}


def kind_of(path: Path) -> str:
    return KINDS.get(path.suffix.lower(), "text")


def parse(path: Path) -> dict:
    """The file's kind and its pieces: text with start and end lines (or a page, for PDFs)."""
    kind = kind_of(path)
    if kind in ("pdf", "word"):
        raise ValueError(f"{path.name}: reading {kind} files isn't supported yet.")
    text = path.read_text(encoding="utf-8", errors="replace")
    if kind == "html":
        text = html_to_text(text)  # its line numbers are of the clean text, not of the HTML source
    return {"kind": kind, "pieces": [piece(text)] if text.strip() else []}


def piece(text: str, page: int | None = None) -> dict:
    return {"text": text, "start_line": 1, "end_line": len(text.splitlines()), "page": page}
