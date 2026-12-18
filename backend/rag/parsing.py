"""Turn a file into clean text for the document index, with where each piece came from."""

from pathlib import Path
from zipfile import BadZipFile

import docx
from docx.opc.exceptions import PackageNotFoundError
from pypdf import PdfReader
from pypdf.errors import PdfReadError

from backend import settings
from backend.rag import ocr
from backend.web import html_to_text

KINDS = {
    ".py": "python", ".js": "javascript", ".jsx": "javascript", ".ts": "typescript", ".tsx": "typescript",
    ".go": "go", ".rs": "rust", ".java": "java", ".c": "c", ".h": "c", ".cpp": "cpp", ".cs": "csharp",
    ".rb": "ruby", ".php": "php", ".sh": "shell", ".sql": "sql", ".css": "css",
    ".md": "markdown", ".markdown": "markdown", ".txt": "text", ".rst": "text",
    ".html": "html", ".htm": "html", ".json": "json", ".yaml": "yaml", ".yml": "yaml", ".toml": "toml",
    ".pdf": "pdf", ".docx": "word", ".doc": "old word",
}


def kind_of(path: Path) -> str:
    return KINDS.get(path.suffix.lower(), "text")


def parse(path: Path) -> dict:
    """The file's kind and its pieces: text with start and end lines (or a page, for PDFs)."""
    kind = kind_of(path)
    if kind == "pdf":
        return {"kind": kind, "pieces": pdf_pieces(path)}
    if kind == "old word":
        raise ValueError(f"{path.name} is an old .doc file; save it as .docx to use it.")
    if kind == "word":
        text = word_text(path)
        return {"kind": kind, "pieces": [piece(text)] if text.strip() else []}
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
    pieces = []
    for number, text in enumerate(pages, start=1):
        scanned = not text.strip() and settings.get("rag_ocr")
        if scanned:
            text = ocr.page_text(path, number)  # a scanned page: read it with the vision model
        if text.strip():
            pieces.append({**piece(text, number), "ocr": bool(scanned)})
    if not pieces:
        raise ValueError(
            f"{path.name} has no text to read; it may be a scan. "
            "Turn on Scanned PDFs in Settings and set a vision model."
        )
    return pieces


def word_text(path: Path) -> str:
    """Paragraphs and tables in order; headings marked with # so they can split sections."""
    try:
        document = docx.Document(str(path))
    except (PackageNotFoundError, BadZipFile, KeyError, ValueError) as error:
        raise ValueError(f"{path.name} couldn't be read as a Word file: {error}") from error
    lines = []
    for block in document.iter_inner_content():
        if isinstance(block, docx.table.Table):
            for row in block.rows:
                cells = [cell.text.strip() for cell in row.cells]
                lines.append(" | ".join(cells))
            continue
        text = block.text.strip()
        if text:
            lines.append(heading_mark(block.style.name if block.style else "") + text)
    return "\n".join(lines)


def heading_mark(style: str) -> str:
    """'# ' for Title and Heading 1, '## ' for Heading 2, and so on; '' for normal text."""
    if style == "Title":
        return "# "
    if style.startswith("Heading ") and style[8:].isdigit():
        return "#" * int(style[8:]) + " "
    return ""


def piece(text: str, page: int | None = None) -> dict:
    return {"text": text, "start_line": 1, "end_line": len(text.splitlines()), "page": page}
