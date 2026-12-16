"""Scanned PDF pages: render with PDFium, then transcribe with a model that can see."""

import base64
import io

import httpx
import pypdfium2 as pdfium

from backend import images, settings
from backend.model import stream_model
from backend.prompts import OCR_PROMPT

SCALE = 2  # 144 dpi; a vision model shrinks it further
NO_TEXT = "NOTHING"


def page_image(path, number: int) -> str:
    """Page `number` as a PNG data URL."""
    document = pdfium.PdfDocument(str(path))
    try:
        page = document[number - 1]
        bitmap = page.render(scale=SCALE)
        image = bitmap.to_pil()
        try:
            image = image.convert("RGB")
            image.thumbnail((1568, 1568))
            buffer = io.BytesIO()
            image.save(buffer, format="PNG")
            return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode()
        finally:
            image.close()
            bitmap.close()
            page.close()
    finally:
        document.close()


def page_text(path, number: int) -> str:
    """The text of a scanned page, or "" when OCR is off, no model can see, or the call fails."""
    if not settings.get("rag_ocr"):
        return ""
    who = images.reader()
    if not who:
        return ""
    try:
        request = [
            {"role": "system", "content": OCR_PROMPT},
            {"role": "user", "content": [
                {"type": "text", "text": f"Page {number} of {path.name}"},
                {"type": "image_url", "image_url": {"url": page_image(path, number)}},
            ]},
        ]
        text = "".join(piece for kind, piece in stream_model(request, [], [], "ocr", who) if kind == "text")
    except (httpx.HTTPError, OSError, pdfium.PdfiumError):
        return ""  # an unreadable page is skipped, not a failed index run
    text = text.strip()
    return "" if text.strip(" .").upper() == NO_TEXT else text