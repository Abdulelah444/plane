# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The per-conversation document store the Copilot reads large inputs from.

A message, attachment or file larger than the model can read at once is not
summarised or cut: its exact text lives in a :class:`~plane.db.models.CopilotDocument`
row scoped to the conversation's session, and the model navigates it through the
``document_outline`` / ``document_read`` / ``document_find`` / ``document_quote``
tools. Every section is a stable id (``h1``… from Markdown headings, ``s1``…
from blank-line blocks when the text has none), so a read always recovers the
exact wording, never a paraphrase.

The text is stored whole and the outline is precomputed once, at registration.
This module is deliberately small and pure where it can be: the caller owns when
to resolve a session and when to register a document.
"""

from __future__ import annotations

import re
from typing import Optional

#: A document's text under this many characters is cheap enough that the model
#: usually reads it whole; the store still accepts it, but callers only bother to
#: park text this large or larger.
DOCUMENT_MIN_CHARS = 4_000

#: Sections longer than this are bounded on read by a cursor, so a single
#: heading that is itself a wall of text stays navigable.
DOCUMENT_READ_CAP = 8_000

#: The first line of a blank-line block is also its label, truncated so an
#: outline never turns into a document in its own right.
_OUTLINE_LABEL_MAX = 120

_HEADING_RE = re.compile(r"^(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$")
_FENCE_RE = re.compile(r"^[ \t]*(```|~~~)")
_SECTION_ID_RE = re.compile(r"^[hs][0-9]+$", re.IGNORECASE)


def _heading_sections(text: str) -> list[dict]:
    """Heading sections from Markdown, with the same fields the read tools use.

    Reuses ``plane.utils.copilot_text.sections_of`` (the exact parser the paged
    readers use), so a document's outline always agrees with what ``read``
    returns and ``quote`` can copy. Returns ``[]`` when the text has no headings.
    """
    from plane.utils.copilot_text import sections_of

    sections = []
    for section in sections_of(text):
        sections.append(
            {
                "id": section["id"],
                "name": section["name"],
                "start": section["start"],
                "end": section["end"],
                "size": section["size"],
                "empty": section["empty"],
            }
        )
    return sections


def _blank_block_sections(text: str) -> list[dict]:
    """Natural sections for text with no headings, split on blank-line blocks.

    Each run of non-blank lines is one section, labelled by its first line; the
    ``id`` is ``s1``, ``s2``… in order. Offsets are computed from the real text
    so a read returns the exact bytes the outline describes.
    """
    lines = text.splitlines()
    offsets: list[int] = []
    pos = 0
    for line in lines:
        offsets.append(pos)
        pos += len(line) + 1  # splitlines drops the newline; account for it

    blocks: list[tuple[int, int]] = []
    index = 0
    total = len(lines)
    while index < total:
        if not lines[index].strip():
            index += 1
            continue
        start_index = index
        while index < total and lines[index].strip():
            index += 1
        blocks.append((start_index, index))

    sections = []
    for number, (start_index, end_index) in enumerate(blocks):
        first = next(lines[i].strip() for i in range(start_index, end_index) if lines[i].strip())
        start = offsets[start_index]
        end = offsets[end_index - 1] + len(lines[end_index - 1])
        sections.append(
            {
                "id": f"s{number + 1}",
                "name": first[:_OUTLINE_LABEL_MAX],
                "start": start,
                "end": end,
                "size": max(0, end - start),
                "empty": False,
            }
        )
    return sections


def document_sections(text: str) -> list[dict]:
    """The navigable sections of a document, headings first, then blank blocks.

    A document with Markdown headings is sectioned by them (``h1``, ``h2``…);
    plain text with none is split on blank-line blocks (``s1``, ``s2``…). The
    result is never empty for non-empty text, so ``outline`` always exists.
    """
    text = text or ""
    headings = _heading_sections(text)
    if headings:
        return headings
    return _blank_block_sections(text)


def document_outline(text: str) -> list[dict]:
    """The public outline: one ``{id, name, size}`` per section, in order."""
    return [
        {"id": section["id"], "name": section["name"], "size": section["size"]}
        for section in document_sections(text)
    ]


def _normalize_name(name: str) -> str:
    return re.sub(r"[*_`~]+", "", (name or "").strip()).casefold()


def _resolve_section(sections: list[dict], reference: str) -> tuple[Optional[dict], Optional[list[dict]]]:
    """Resolve a section reference (an id, or a unique name) to one section.

    Returns ``(match, ambiguous)`` with exactly one set: a name matching several
    sections is reported as ambiguous rather than silently taking the first.
    """
    ref = (reference or "").strip()
    if not ref:
        return None, None
    if _SECTION_ID_RE.match(ref):
        wanted = ref.lower()
        for section in sections:
            if section["id"] == wanted:
                return section, None
        return None, None
    wanted = _normalize_name(ref)
    if not wanted:
        return None, None
    exact = [s for s in sections if _normalize_name(s["name"]) == wanted]
    if len(exact) == 1:
        return exact[0], None
    if len(exact) > 1:
        return None, exact
    partial = [s for s in sections if wanted in _normalize_name(s["name"])]
    if len(partial) == 1:
        return partial[0], None
    if len(partial) > 1:
        return None, partial
    return None, None


def read_section(text: str, section: str, *, cap: Optional[int] = None) -> dict:
    """Exact text of one section, paged with a cursor when it is very large.

    Never paraphrases: every character comes from ``text``. The outline is
    returned alongside so the model always sees where it is in the document.
    """
    text = text or ""
    limit = cap or DOCUMENT_READ_CAP
    sections = document_sections(text)
    outline = document_outline(text)
    match, ambiguous = _resolve_section(sections, section)
    base = {"outline": outline, "total_size": len(text)}
    if ambiguous is not None:
        return {
            **base,
            "error": f'Section "{section}" is ambiguous. Pick one id: '
            + ", ".join(f"{s['id']} ({s['size']} chars)" for s in ambiguous),
        }
    if match is None:
        names = ", ".join(f"{s['id']} “{s['name']}”" for s in sections) or "none"
        return {**base, "error": f'Section "{section}" was not found. Sections: {names}.'}
    body = text[match["start"] : match["end"]]
    result = {
        **base,
        "section": match["id"],
        "name": match["name"],
        "size": len(body),
        "truncated": False,
        "text": body,
    }
    if len(body) > limit:
        result["truncated"] = True
        result["cursor"] = _encode_cursor(match["id"], limit)
        result["text"] = body[:limit]
    return result


def read_cursor(text: str, cursor: str) -> dict:
    """Continue a section ``read`` from a cursor, returning the next page."""
    text = text or ""
    sections = document_sections(text)
    outline = document_outline(text)
    decoded = _decode_cursor(cursor)
    if decoded is None:
        return {"outline": outline, "total_size": len(text), "error": "Invalid cursor."}
    section_id = decoded["section_id"]
    section = next((s for s in sections if s["id"] == section_id), None)
    if section is None:
        return {"outline": outline, "total_size": len(text), "error": "This cursor's section is gone."}
    body = text[section["start"] : section["end"]]
    offset = decoded["offset"]
    page = body[offset : offset + DOCUMENT_READ_CAP]
    result = {
        "outline": outline,
        "total_size": len(text),
        "section": section_id,
        "name": section["name"],
        "size": len(body),
        "truncated": offset + len(page) < len(body),
        "text": page,
    }
    if result["truncated"]:
        result["cursor"] = _encode_cursor(section_id, offset + len(page))
    return result


def _section_of_offset(sections: list[dict], offset: int) -> Optional[dict]:
    for section in reversed(sections):
        if section["start"] <= offset:
            return section
    return sections[0] if sections else None


def find_in_document(text: str, query: str, *, limit: int = 5) -> dict:
    """Passages matching ``query``, each named by its section id and offset.

    Exact word matches are found first (case-insensitive substring), each with a
    short snippet around the hit. When nothing matches exactly, a token-overlap
    score over the sections is reported instead, so "meaning" still finds the
    right passage. Snippets are literal substrings of ``text`` — never rewritten.
    """
    text = text or ""
    query = (query or "").strip()
    sections = document_sections(text)
    outline = document_outline(text)
    if not query:
        return {"outline": outline, "matches": [], "summary": "No query given."}
    lowered = text.casefold()
    needle = query.casefold()
    matches: list[dict] = []
    start = 0
    while True:
        found = lowered.find(needle, start)
        if found < 0:
            break
        section = _section_of_offset(sections, found)
        snippet = text[max(0, found - 60) : found + len(query) + 120].strip()
        matches.append(
            {
                "section": section["id"] if section else None,
                "section_name": section["name"] if section else None,
                "offset": found,
                "excerpt": snippet if isinstance(snippet, str) else str(snippet),
            }
        )
        start = found + 1
    if matches:
        return {"outline": outline, "matches": matches[:limit], "total": len(matches)}

    # No exact hit: score sections by query-token overlap for a "meaning" match.
    terms = [t for t in re.findall(r"[A-Za-z0-9]+", query.casefold()) if len(t) > 2]
    scored = []
    for section in sections:
        body = text[section["start"] : section["end"]].casefold()
        if not terms:
            break
        score = sum(body.count(term) for term in terms)
        if score:
            scored.append((score, section))
    scored.sort(key=lambda pair: pair[0], reverse=True)
    fuzzy = []
    for score, section in scored[:limit]:
        body = text[section["start"] : section["end"]]
        fuzzy.append(
            {
                "section": section["id"],
                "section_name": section["name"],
                "score": score,
                "excerpt": body[:240],
            }
        )
    return {"outline": outline, "matches": fuzzy, "summary": "Approximate (meaning) matches."}


def quote_section(text: str, section: str) -> dict:
    """The exact section text, marked verbatim for word-for-word copying."""

    result = read_section(text, section)
    if "error" not in result and not result.get("truncated"):
        result["verbatim"] = True
    return result


# ---------------------------------------------------------------------------
# Cursors (opaque, self-contained; never trusted past ``read_cursor``)
# ---------------------------------------------------------------------------


def _encode_cursor(section_id: str, offset: int) -> str:
    import base64
    import json

    raw = json.dumps({"s": section_id, "o": offset}, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _decode_cursor(cursor: str) -> Optional[dict]:
    import base64
    import json

    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        data = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
    except Exception:
        return None
    if not isinstance(data, dict) or not isinstance(data.get("s"), str) or not isinstance(data.get("o"), int):
        return None
    return {"section_id": data["s"], "offset": max(0, data["o"])}


# ---------------------------------------------------------------------------
# Storage
# ---------------------------------------------------------------------------


def session_for(user, slug: str, *, create: bool = True):
    """The user's live copilot session in ``slug``, created if it does not exist.

    Mirrors the attachment store: at most one active session per workspace.
    ``create=False`` only reads — a *list* of documents must never create a
    session as a side effect — and returns ``None`` when there is none (or when
    the workspace is missing, a unit stub, a bad slug).
    """
    from plane.db.models import CopilotSession, Workspace

    workspace = Workspace.objects.filter(slug=slug).first()
    if workspace is None:
        return None
    session = CopilotSession.objects.filter(
        user=user, workspace=workspace, is_archived=False, deleted_at__isnull=True
    ).first()
    if session is None and create:
        session = CopilotSession.objects.create(workspace=workspace, user=user)
    return session


def document_entry(document) -> dict:
    """The compact ``{id, name, size, characters, outline}`` entry the client shows."""
    outline = document.outline if isinstance(document.outline, list) else []
    return {
        "id": str(document.id),
        "name": document.name,
        "size": int(document.size or 0),
        "characters": int(document.characters or 0),
        "outline": outline,
    }


def register_text(user, slug: str, name: str, text: str) -> Optional[dict]:
    """Store ``text`` as a document on the user's live session, returning its entry.

    Nothing here paraphrases or pages: the full text is written once and the
    outline precomputed. Reuses an existing document whose text is identical (the
    oversized pasted message is re-sent every turn, and a repeated large tool
    result should not be stored twice). ``None`` when there is no session.
    """
    import hashlib

    from plane.db.models import CopilotDocument

    text = text or ""
    session = session_for(user, slug)
    if session is None:
        return None
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    for existing in CopilotDocument.objects.filter(session=session, characters=len(text)).only("id", "text"):
        if hashlib.sha256(existing.text.encode("utf-8")).hexdigest() == digest:
            return document_entry(existing)
    document = CopilotDocument.objects.create(
        session=session,
        name=(name or "Document").strip()[:255] or "Document",
        size=len(text.encode("utf-8")),
        characters=len(text),
        outline=document_outline(text),
        text=text,
    )
    return document_entry(document)


def session_documents(user, slug: str) -> list[dict]:
    """The live session's documents, oldest first, as compact entries.

    Read-only: a list never creates a session. Returns ``[]`` when there is no
    live session yet.
    """
    from plane.db.models import CopilotDocument

    session = session_for(user, slug, create=False)
    if session is None:
        return []
    return [document_entry(doc) for doc in CopilotDocument.objects.filter(session=session).order_by("created_at", "id")]


def resolve_document(user, slug: str, document_id: str):
    """A document in one of the user's sessions, or ``None``.

    Scoped by the user's own sessions so one chat can never read another's (or
    another workspace's) documents.
    """
    from plane.db.models import CopilotDocument

    if not document_id:
        return None
    try:
        return (
            CopilotDocument.objects.filter(
                pk=document_id,
                session__user=user,
                session__workspace__slug=slug,
                session__deleted_at__isnull=True,
            )
            .select_related("session")
            .first()
        )
    except Exception:  # noqa: BLE001 - a bad id resolves to "not found"
        return None


def document_name_by_id(slug: str, document_id: str) -> Optional[str]:
    """A document's name by id, for a step line (no scoping to a user)."""
    from plane.db.models import CopilotDocument

    if not document_id:
        return None
    try:
        return (
            CopilotDocument.objects.filter(pk=document_id, session__workspace__slug=slug)
            .values_list("name", flat=True)
            .first()
        )
    except Exception:  # noqa: BLE001 - a bad id simply has no name
        return None