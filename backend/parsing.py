"""Turn a file into clean text for the document index, with where each piece came from."""

from pathlib import Path

from pypdf import PdfReader
from pypdf.errors import PdfReadError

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
    if kind == "pdf":
        return {"kind": kind, "pieces": pdf_pieces(path)}
    if kind == "word":
        raise ValueError(f"{path.name}: reading {kind} files isn't supported yet.")
    text = path.read_text(encoding="utf-8", errors="replace")
    if kind == "html":
        text = html_to_text(text)  # its line numbers are of the clean text, not of the HTML source
    return {"kind": kind, "pieces": [piece(text)] if text.strip() else []}


def pdf_pieces(path: Path) -> list[dict]:
    """One piece per page that has text, so citations can name the page."""
    try:
        reader = PdfReader(path)
        if reader.is_encrypted and not reader.decrypt(""):
            raise ValueError(f"{path.name} is password-protected.")
        pages = [page.extract_text() or "" for page in reader.pages]
    except (PdfReadError, OSError) as error:
        raise ValueError(f"{path.name} couldn't be read as a PDF: {error}") from error
    pieces = [piece(text, number) for number, text in enumerate(pages, start=1) if text.strip()]
    if not pieces:
        raise ValueError(f"{path.name} has no text to read; it may be a scan.")
    return pieces


def piece(text: str, page: int | None = None) -> dict:
    return {"text": text, "start_line": 1, "end_line": len(text.splitlines()), "page": page}
