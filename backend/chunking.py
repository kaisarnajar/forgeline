"""Cut parsed text into chunks small enough to search and to send to the model."""

import math

CHUNK_TOKENS = 400
OVERLAP_TOKENS = 50  # so a sentence cut at a boundary is whole in one of the two chunks
CHARS_PER_TOKEN = 4  # a rough estimate; there's no tokenizer for every model


def tokens(text: str) -> int:
    return math.ceil(len(text) / CHARS_PER_TOKEN)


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
