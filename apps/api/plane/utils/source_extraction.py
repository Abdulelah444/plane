# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Extract plain text from an uploaded or pasted source document.

One extractor for template generation and (later) copilot attachments, so both
accept the same types with the same limits. Everything here is best-effort: a
format we cannot read raises ``ExtractionError`` with a sentence a person can act
on, never a stack trace.
"""

from __future__ import annotations

import csv
import io
import json
import re
import zipfile
from html.parser import HTMLParser

# Stated in the UI: past this, the tail is dropped and the numbers are shown.
MAX_EXTRACT_CHARS = 200_000
MAX_UPLOAD_BYTES = 10 * 1024 * 1024

SUPPORTED_EXTENSIONS = (".md", ".markdown", ".txt", ".html", ".htm", ".pdf", ".docx", ".csv", ".json")


class ExtractionError(Exception):
    """A file we could not read, with a message meant for the person."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class _TextFromHtml(HTMLParser):
    """Keep readable text; drop script/style so a page's code is not the source."""

    def __init__(self):
        super().__init__()
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip += 1
        elif tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            # Markdown heading so the extracted text has a usable outline.
            self.parts.append("\n\n" + "#" * int(tag[1]) + " ")
        elif tag == "li":
            self.parts.append("\n- ")
        elif tag in ("p", "div", "br", "tr"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self._skip:
            self._skip -= 1
        elif tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self.parts.append("\n\n")

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)


def _clean(text: str) -> str:
    # Collapse the runaway blank lines HTML/PDF extraction tends to produce.
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _from_html(raw: str) -> str:
    parser = _TextFromHtml()
    parser.feed(raw)
    return _clean("".join(parser.parts))


def _from_csv(raw: str) -> str:
    try:
        rows = list(csv.reader(io.StringIO(raw)))
    except csv.Error as exc:
        raise ExtractionError(f"This CSV could not be read: {exc}") from exc
    # A table reads best as "header: value" lines, which the model follows well.
    if not rows:
        return ""
    header = [cell.strip() for cell in rows[0]]
    lines = [", ".join(header)]
    for row in rows[1:]:
        pairs = [f"{header[i] if i < len(header) else i}: {cell}" for i, cell in enumerate(row)]
        lines.append("; ".join(pairs))
    return _clean("\n".join(lines))


def _from_json(raw: str) -> str:
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ExtractionError(f"This JSON could not be read: {exc.msg} (line {exc.lineno}).") from exc
    # Pretty-printed JSON is the most faithful text of a JSON document.
    return _clean(json.dumps(parsed, indent=2, ensure_ascii=False))


def _from_docx(data: bytes) -> str:
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise ExtractionError("This .docx file is not a readable Word document.") from exc
    try:
        xml = archive.read("word/document.xml").decode("utf-8", errors="replace")
    except KeyError as exc:
        raise ExtractionError("This .docx has no document body to read.") from exc
    # Paragraphs and runs, in order; tabs become spaces.
    xml = xml.replace("</w:p>", "\n").replace("<w:tab/>", " ").replace("<w:br/>", "\n")
    text = re.sub(r"<[^>]+>", "", xml)
    return _clean(text)


def _from_pdf(data: bytes) -> str:
    try:
        from pypdf import PdfReader
    except ImportError as exc:  # pragma: no cover - dependency is declared
        raise ExtractionError("PDF reading is not available on this server.") from exc
    try:
        reader = PdfReader(io.BytesIO(data))
    except Exception as exc:
        raise ExtractionError("This PDF could not be opened.") from exc
    pages = []
    for page in reader.pages:
        try:
            pages.append(page.extract_text() or "")
        except Exception:
            pages.append("")
    text = _clean("\n".join(pages))
    if not text:
        raise ExtractionError("This PDF has no selectable text (it may be a scan).")
    return text


def extract_text(*, name: str, data: bytes | None = None, text: str | None = None) -> tuple[str, bool]:
    """Extract text from a file or pasted string.

    Returns ``(text, truncated)``. Truncation is reported with the real numbers by
    the caller, so the person sees what was dropped rather than a vague warning.
    """
    lower = (name or "").lower()

    if data is not None and len(data) > MAX_UPLOAD_BYTES:
        raise ExtractionError(
            f"This file is {len(data) / 1024 / 1024:.1f} MB; the limit is {MAX_UPLOAD_BYTES // 1024 // 1024} MB."
        )

    if data is None:
        if text is None:
            raise ExtractionError("There is nothing to read.")
        raw = text
        if lower.endswith(".pdf") or lower.endswith(".docx"):
            raise ExtractionError("Upload this file instead of pasting it: it is binary.")
    else:
        if lower.endswith(".pdf"):
            raw = _from_pdf(data)
        elif lower.endswith(".docx"):
            raw = _from_docx(data)
        else:
            decoded = data.decode("utf-8", errors="replace")
            if lower.endswith((".html", ".htm")):
                raw = _from_html(decoded)
            elif lower.endswith(".csv"):
                raw = _from_csv(decoded)
            elif lower.endswith(".json"):
                raw = _from_json(decoded)
            elif lower.endswith((".md", ".markdown")):
                raw = _clean(decoded)
            elif lower.endswith(".txt"):
                raw = _clean(decoded)
            elif lower.endswith(SUPPORTED_EXTENSIONS):
                raw = _clean(decoded)
            else:
                # No extension: accept it as text rather than refusing a paste.
                raw = _clean(decoded)

    truncated = len(raw) > MAX_EXTRACT_CHARS
    return raw[:MAX_EXTRACT_CHARS], truncated
