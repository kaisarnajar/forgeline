"""Cut parsed text into chunks small enough to search and to send to the model."""

import ast
import math
import re

CHUNK_TOKENS = 400
OVERLAP_TOKENS = 50  # so a sentence cut at a boundary is whole in one of the two chunks
CHARS_PER_TOKEN = 4  # a rough estimate; there's no tokenizer for every model
MIN_TOKENS = 120  # smaller sections are merged with the next, since a tiny chunk carries little meaning
HEADING = re.compile(r"^(#{1,6})\s+(.*)")


def tokens(text: str) -> int:
    return math.ceil(len(text) / CHARS_PER_TOKEN)


def span_tokens(lines: list[str], start: int, end: int) -> int:
    """Tokens in lines start..end (from 1), counted line by line as fixed() counts them."""
    return sum(tokens(line) for line in lines[start - 1:end])


def structured(piece: dict, kind: str) -> list[dict]:
    """Chunks that follow the text's own structure: functions and classes, or heading sections."""
    lines = piece["text"].splitlines(keepends=True)
    if kind == "python":
        sections = python_sections(piece["text"], len(lines))
    elif kind in ("markdown", "word"):
        sections = heading_sections(lines)
    else:
        sections = None
    if not sections:
        return [labelled(chunk, "", "") for chunk in fixed(piece)]
    chunks = []
    for section in merge_small(sections, lines):
        text = "".join(lines[section["start"] - 1:section["end"]])
        if not text.strip():
            continue  # blank lines between definitions
        part = {"text": text, "start_line": piece["start_line"] + section["start"] - 1, "page": piece.get("page")}
        for chunk in fixed(part):  # one chunk, unless the section is too big for one
            chunks.append(labelled(chunk, section["symbol"], section["section"]))
    return chunks


def with_header(chunk: dict, path: str, summary: str = "") -> dict:
    """The chunk with a header naming where it is (and what the file is about), so searches for those find it."""
    parts = [path]
    if chunk.get("page"):
        parts.append(f"p.{chunk['page']}")
    parts += [label for label in (chunk.get("section"), chunk.get("symbol")) if label]
    header = " · ".join(parts)
    if summary:
        header += "\n" + summary
    return {**chunk, "header": header}


def labelled(chunk: dict, symbol: str, section: str) -> dict:
    return {**chunk, "symbol": symbol or None, "section": section or None}


def python_sections(text: str, line_count: int) -> list[dict] | None:
    """One section per top-level function or class (methods of a big class apart), code between them too."""
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return None  # not valid Python, so cut it by size instead
    lines = text.splitlines(keepends=True)
    spans = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            start = min([node.lineno] + [d.lineno for d in node.decorator_list])
            spans += definition_spans(node, start, lines)
    return fill_gaps(spans, line_count)


def definition_spans(node: ast.AST, start: int, lines: list[str]) -> list[dict]:
    """The definition as one span; a class too big for one chunk becomes one span per method."""
    whole = {"start": start, "end": node.end_lineno, "symbol": node.name, "section": ""}
    if not isinstance(node, ast.ClassDef) or span_tokens(lines, start, node.end_lineno) <= CHUNK_TOKENS:
        return [whole]
    spans = []
    for child in node.body:
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
            child_start = min([child.lineno] + [d.lineno for d in child.decorator_list])
            spans.append({"start": child_start, "end": child.end_lineno, "symbol": f"{node.name}.{child.name}", "section": ""})
    return fill_gaps(spans, node.end_lineno, start, node.name)


def fill_gaps(spans: list[dict], last: int, first: int = 1, symbol: str = "") -> list[dict]:
    """The spans in order, with the lines between them (imports, class headers) as spans of their own."""
    filled = []
    line = first
    for span in sorted(spans, key=lambda s: s["start"]):
        if span["start"] > line:
            filled.append({"start": line, "end": span["start"] - 1, "symbol": symbol, "section": ""})
        filled.append(span)
        line = span["end"] + 1
    if line <= last:
        filled.append({"start": line, "end": last, "symbol": symbol, "section": ""})
    return filled


def heading_sections(lines: list[str]) -> list[dict] | None:
    """One section per heading, named by its path of headings, e.g. Leave › Carry-over."""
    sections = []
    path: list[tuple[int, str]] = []  # (level, title) of the headings above this line
    in_code = False
    for number, line in enumerate(lines, start=1):
        if line.lstrip().startswith("```"):
            in_code = not in_code  # a # inside a code block is a comment, not a heading
        match = None if in_code else HEADING.match(line)
        if match:
            level = len(match.group(1))
            path = [p for p in path if p[0] < level] + [(level, match.group(2).strip())]
            sections.append({"start": number, "end": number, "symbol": "", "section": " › ".join(t for _, t in path)})
        elif sections:
            sections[-1]["end"] = number
        else:
            sections.append({"start": number, "end": number, "symbol": "", "section": ""})
    return sections if any(s["section"] for s in sections) else None


def merge_small(sections: list[dict], lines: list[str]) -> list[dict]:
    """Join a small section with the next while both still fit in one chunk."""
    def size(section: dict) -> int:
        return span_tokens(lines, section["start"], section["end"])

    merged = []
    for section in sections:
        last = merged[-1] if merged else None
        if last and size(last) < MIN_TOKENS and size(last) + size(section) <= CHUNK_TOKENS:
            merged[-1] = {
                "start": last["start"],
                "end": section["end"],
                "symbol": joined_names(last["symbol"], section["symbol"]),
                "section": joined_names(last["section"], section["section"]),
            }
        else:
            merged.append(section)
    return merged


def joined_names(first: str, second: str) -> str:
    """Both labels once each; a class or heading is dropped when one of its methods or subheadings is named."""
    names = []
    for name in (first.split(", ") if first else []) + (second.split(", ") if second else []):
        if name not in names:
            names.append(name)
    return ", ".join(n for n in names if not any(other.startswith((n + ".", n + " › ")) for other in names))


def fixed(piece: dict) -> list[dict]:
    """Chunks of about CHUNK_TOKENS that overlap by about OVERLAP_TOKENS, cut only at line ends."""
    lines = numbered_lines(piece)
    chunks = []
    start = 0
    while start < len(lines):
        end = start
        size = 0
        while end < len(lines) and (end == start or size + lines[end][1] <= CHUNK_TOKENS):
            size += lines[end][1]
            end += 1
        chunks.append(make_chunk(lines[start:end], piece.get("page")))
        if end == len(lines):
            break
        start = max(overlap_start(lines, start, end), start + 1)
    return chunks


def numbered_lines(piece: dict) -> list[tuple[str, int, int]]:
    """(text, tokens, line number) for each line; a line too long for one chunk is split into parts."""
    lines = []
    limit = CHUNK_TOKENS * CHARS_PER_TOKEN
    for offset, line in enumerate(piece["text"].splitlines(keepends=True)):
        number = piece["start_line"] + offset
        for cut in range(0, len(line), limit):
            part = line[cut:cut + limit]
            lines.append((part, tokens(part), number))
    return lines


def overlap_start(lines: list, start: int, end: int) -> int:
    """Where the next chunk starts: back from end by whole lines, up to OVERLAP_TOKENS."""
    begin = end
    size = 0
    while begin - 1 > start and size + lines[begin - 1][1] <= OVERLAP_TOKENS:
        begin -= 1
        size += lines[begin][1]
    return begin


def make_chunk(lines: list, page: int | None) -> dict:
    return {
        "text": "".join(text for text, _, _ in lines),
        "start_line": lines[0][2],
        "end_line": lines[-1][2],
        "page": page,
    }
