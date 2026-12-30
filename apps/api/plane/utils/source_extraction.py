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

from bs4 import BeautifulSoup

from plane.utils.copilot_text import markdown_of_html

# The only size limit is on the upload itself; extracted text is never cut, so a
# large document stays whole and is paged by the reader (paging by section or
# cursor reaches its last line). A 10 MB upload is the server-protection limit.
MAX_UPLOAD_BYTES = 10 * 1024 * 1024

SUPPORTED_EXTENSIONS = (".md", ".markdown", ".txt", ".html", ".htm", ".pdf", ".docx", ".csv", ".json")

# A string literal that reads as prose rather than code: long enough to be a
# sentence and containing a space. Shorter values are kept only when they sit
# next to an object key (see ``_js_key_value_pairs``).
_PROSE_MIN_CHARS = 15

# A script line this long with no whitespace is minified/bundled code, not data.
_MINIFIED_LINE_CHARS = 500

# A script whose body is a single JSON object/array literal is pretty-printed
# whole rather than mined for string literals.
_JSON_LITERAL_RE = re.compile(r"^\s*[\[{].*[\]}]\s*$", re.DOTALL)

# A JS string literal: single, double or backtick quoted, with escapes.
_STRING_LITERAL_RE = re.compile(
    r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|`(?:\\.|[^`\\])*`'
)

# A key/value pair whose value is a string literal: ``key: "value"``.
_KEY_VALUE_RE = re.compile(
    r"([A-Za-z_$][\w$]*)\s*:\s*(\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`)"
)

# A backtick template string that holds HTML (``innerHTML = `...` ``).
_HTML_TEMPLATE_RE = re.compile(r"`((?:\\.|[^`\\])*)`", re.DOTALL)

# Signatures of known library bundles, which contribute no prose.
_BUNDLE_SIGNATURES = ("webpack", "sourceMappingURL", "!function", "(function(){")


class ExtractionError(Exception):
    """A file we could not read, with a message meant for the person."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def _clean(text: str) -> str:
    # Collapse the runaway blank lines HTML/PDF extraction tends to produce.
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _decode_js_string(literal: str) -> str:
    """Decode a JS string literal (with its quotes) to its text value."""
    quote = literal[0]
    body = literal[1:-1]
    if quote == "`":
        # Template literals: drop ``${...}`` interpolations, keep the text.
        body = re.sub(r"\$\{[^}]*\}", "", body)
    # Decode the common escapes; unknown ones are left as-is.
    escapes = {
        "n": "\n",
        "t": "\t",
        "r": "\r",
        "b": "\b",
        "f": "\f",
        "v": "\v",
        "0": "\0",
        "\\": "\\",
        "'": "'",
        '"': '"',
        "`": "`",
    }

    def _sub(match: re.Match) -> str:
        char = match.group(1)
        if char == "x" and len(match.group(0)) >= 4:
            try:
                return chr(int(match.group(0)[2:4], 16))
            except ValueError:
                return match.group(0)
        if char == "u" and len(match.group(0)) >= 6:
            try:
                return chr(int(match.group(0)[2:6], 16))
            except ValueError:
                return match.group(0)
        return escapes.get(char, match.group(0))

    return re.sub(r"\\(x[0-9a-fA-F]{2}|u[0-9a-fA-F]{4}|.)", _sub, body)


def _looks_like_prose(value: str) -> bool:
    """A string that reads as human text, not an identifier or code token."""
    stripped = value.strip()
    if len(stripped) < _PROSE_MIN_CHARS:
        return False
    return " " in stripped


def _looks_like_html(value: str) -> bool:
    """A template string that holds markup rather than plain prose."""
    return bool(re.search(r"<[a-zA-Z][^>]*>", value))


def _is_minified(script: str) -> bool:
    """A script that is minified/bundled code, not a readable data object."""
    for line in script.splitlines():
        if len(line) > _MINIFIED_LINE_CHARS and " " not in line:
            return True
    lowered = script.lower()
    return any(sig.lower() in lowered for sig in _BUNDLE_SIGNATURES)


def _js_key_value_pairs(script: str) -> list[str]:
    """``key: value`` lines for string-valued object entries, in source order."""
    lines: list[str] = []
    for match in _KEY_VALUE_RE.finditer(script):
        key, literal = match.group(1), match.group(2)
        value = _decode_js_string(literal).strip()
        if not value:
            continue
        lines.append(f"{key}: {value}")
    return lines


def _js_prose_literals(script: str) -> list[str]:
    """Standalone string literals that read as prose, in source order."""
    literals: list[str] = []
    for match in _STRING_LITERAL_RE.finditer(script):
        value = _decode_js_string(match.group(0)).strip()
        # HTML template strings are rendered as Markdown elsewhere; keep them
        # out of the prose list so they are not emitted twice as raw tags.
        if _looks_like_html(value):
            continue
        if _looks_like_prose(value):
            literals.append(value)
    return literals


def _pretty_json(raw: str) -> str | None:
    """Pretty-print a JSON string, or ``None`` when it is not valid JSON."""
    try:
        parsed = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        return None
    return json.dumps(parsed, indent=2, ensure_ascii=False)


def _render_js_script(script: str) -> str:
    """Human text from an inline JS script, or ``""`` when it has none.

    A script whose body is a JSON object/array literal is pretty-printed whole.
    Otherwise string literals that read as prose are collected, keeping an
    object key next to its value (``title: One server per company``). A
    template string that holds HTML is rendered as Markdown. Minified/bundled
    code contributes nothing.
    """
    if _is_minified(script):
        return ""

    # A whole-script JSON literal is the most faithful text of a data object.
    if _JSON_LITERAL_RE.match(script):
        pretty = _pretty_json(script)
        if pretty is not None:
            return pretty

    parts: list[str] = []

    # Template strings that hold HTML become Markdown, not raw tags.
    for match in _HTML_TEMPLATE_RE.finditer(script):
        value = _decode_js_string(match.group(0))
        if _looks_like_html(value):
            rendered = markdown_of_html(value)
            if rendered.strip():
                parts.append(rendered)

    key_values = _js_key_value_pairs(script)
    parts.extend(key_values)

    # Standalone prose literals, skipping any already shown as a key's value.
    seen_values = {line.split(": ", 1)[1] for line in key_values if ": " in line}
    for literal in _js_prose_literals(script):
        if literal not in seen_values:
            parts.append(literal)

    return "\n".join(parts)


def _render_script(script: str, script_type: str) -> str:
    """Human text from one inline ``<script>``, or ``""`` when it has none."""
    if script_type in ("application/json", "application/ld+json"):
        return _pretty_json(script) or ""
    # Missing type, ``text/javascript`` and ``module`` are all JS.
    return _render_js_script(script)


def _from_html(raw: str) -> tuple[str, dict]:
    """Extract text from an HTML file, including hidden template/script content.

    Returns ``(text, meta)``. The visible body comes first, then each
    ``<template>``'s inner HTML under a heading named after its ``id``, then a
    trailing ``## Embedded page data`` section for inline script data. ``meta``
    reports whether any hidden content was included and how much visible text
    there was, so the caller can tell the model the file did parse.
    """
    soup = BeautifulSoup(raw, "html.parser")

    body = markdown_of_html(raw)

    template_sections: list[str] = []
    for template in soup.find_all("template"):
        inner = template.decode_contents()
        rendered = markdown_of_html(inner)
        if not rendered.strip():
            continue
        template_id = (template.get("id") or "").strip()
        heading = template_id or "Template"
        template_sections.append(f"## {heading}\n\n{rendered}")

    script_sections: list[str] = []
    for script in soup.find_all("script"):
        if script.get("src"):
            continue
        script_type = (script.get("type") or "").strip().lower()
        content = script.string or script.get_text() or ""
        if not content.strip():
            continue
        rendered = _render_script(content, script_type)
        if rendered.strip():
            script_sections.append(rendered)

    parts: list[str] = []
    if body.strip():
        parts.append(body)
    if template_sections:
        parts.append("\n\n".join(template_sections))
    if script_sections:
        note = "This content came from the page's inline scripts, not its visible text."
        parts.append(f"## Embedded page data\n\n{note}\n\n" + "\n\n".join(script_sections))

    text = _clean("\n\n".join(parts))

    embedded = bool(template_sections or script_sections)
    meta = {
        "embedded_content": embedded,
        "visible_chars": len(body.strip()),
    }
    return text, meta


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

    Returns ``(text, truncated)``. The text is always whole — it is never cut at
    a character limit; ``truncated`` stays for callers that report whether the
    extractor dropped a tail (it never does now, so it is always ``False``).
    """
    text, truncated, _meta = extract_text_with_meta(name=name, data=data, text=text)
    return text, truncated


def extract_text_with_meta(
    *, name: str, data: bytes | None = None, text: str | None = None
) -> tuple[str, bool, dict]:
    """Extract text from a file or pasted string, with extraction metadata.

    Returns ``(text, truncated, meta)``. The whole extracted text is returned —
    no character cap — so a reader can page all the way to its last line.
    ``meta`` carries ``embedded_content`` (whether hidden
    ``<template>``/``<script>`` content was included), ``visible_chars`` (the
    length of the visible body text) and ``source_bytes`` (the original file
    size), so a caller can tell the model the file did parse even when its
    visible text is small.
    """
    lower = (name or "").lower()
    meta: dict = {"embedded_content": False, "visible_chars": 0, "source_bytes": 0}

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
        meta["source_bytes"] = len(data)
        if lower.endswith(".pdf"):
            raw = _from_pdf(data)
        elif lower.endswith(".docx"):
            raw = _from_docx(data)
        else:
            decoded = data.decode("utf-8", errors="replace")
            if lower.endswith((".html", ".htm")):
                raw, html_meta = _from_html(decoded)
                meta.update(html_meta)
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

    # The text is never cut: a large document stays whole and readers page it.
    return raw, False, meta


def add_hidden_content_meta(payload: dict, meta: dict) -> None:
    """Annotate a read result with what the extractor hid or recovered.

    When hidden ``<template>``/``<script>`` content was folded into the text,
    mark ``embedded_content`` so the model knows the detail came from the page's
    own scripts rather than its visible text. When the visible text is tiny
    compared with the file size, mark ``visible_text_small`` so the model never
    claims the file "didn't parse" when it did — the rest of the content is in
    scripts, templates or binary data.
    """
    if meta.get("embedded_content"):
        payload["embedded_content"] = True
        payload["embedded_note"] = (
            "This file's detail was hidden in <template> elements or inline "
            "scripts; it has been included in the text below."
        )

    source_bytes = meta.get("source_bytes") or 0
    visible_chars = meta.get("visible_chars") or 0
    # HTML is verbose: a page whose visible text is under a tenth of its byte
    # size is mostly markup, scripts or templates, not a failed parse.
    if source_bytes > 0 and visible_chars < source_bytes * 0.1:
        payload["visible_text_small"] = True
        payload["visible_text_note"] = (
            "The visible text is small relative to the file size; the rest of "
            "the content is in markup, scripts, templates or binary data, not "
            "missing."
        )
