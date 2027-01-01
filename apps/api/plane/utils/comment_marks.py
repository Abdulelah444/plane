# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Helpers for comment marks stored inside work item descriptions and pages.

A comment mark is a ``<mark data-comment-thread-id="...">`` wrapper around a
quoted range. The wrapper is presentation/anchoring metadata only: exports and
Copilot reads strip it and keep the marked text, and the mark-only endpoints use
:func:`normalize_without_comment_marks` to prove that a request changed only
comment marks and never the document content.

The mark is written by more than one path, so the placement rules live here
instead of in a view. A work item description is saved whole, so its client can
send the full HTML with its marks. A page body is a Yjs document that a
collaborative server owns and rewrites as people type, so nothing may push a
stale copy of it back: a page mark request names the new ranges only and this
module inserts the wrappers into the stored HTML, anchored on its text.
"""

from __future__ import annotations

import html as html_std
import re
from typing import Iterable, Optional
from uuid import UUID

from bs4 import BeautifulSoup, NavigableString
from django.utils.html import strip_tags

COMMENT_MARK_ATTRIBUTE = "data-comment-thread-id"
COMMENT_MARK_TAG = "mark"
# A spot is a zero-width inline marker at the caret position: it has no text to
# wrap, so it is an empty inline node carrying only the thread id.
COMMENT_SPOT_TAG = "comment-spot"

MAX_QUOTED_LENGTH = 5000
MAX_CONTEXT_LENGTH = 1000


def strip_comment_marks(html: Optional[str]) -> str:
    """Remove comment-mark wrappers while keeping their inner HTML untouched."""
    if not html:
        return ""

    if COMMENT_MARK_ATTRIBUTE not in html:
        return html

    soup = BeautifulSoup(html, "html.parser")
    marks = soup.find_all("mark", attrs={COMMENT_MARK_ATTRIBUTE: True})
    spots = soup.find_all(COMMENT_SPOT_TAG, attrs={COMMENT_MARK_ATTRIBUTE: True})
    if not marks and not spots:
        return html
    for mark in marks:
        mark.unwrap()
    for spot in spots:
        spot.decompose()
    return str(soup)


def strip_comment_mark_for_thread(html: Optional[str], thread_id: str) -> str:
    """Remove one thread's mark/spot wrapper while keeping its inner HTML untouched.

    The deleted thread's range ``<mark>`` is unwrapped (its quoted text stays in
    the body) and its zero-width ``<comment-spot>`` is dropped. Every other
    thread's mark is left exactly as it is.
    """
    if not html or not thread_id or COMMENT_MARK_ATTRIBUTE not in html:
        return html or ""

    soup = BeautifulSoup(html, "html.parser")
    changed = False
    for mark in soup.find_all(COMMENT_MARK_TAG, attrs={COMMENT_MARK_ATTRIBUTE: thread_id}):
        mark.unwrap()
        changed = True
    for spot in soup.find_all(COMMENT_SPOT_TAG, attrs={COMMENT_MARK_ATTRIBUTE: thread_id}):
        spot.decompose()
        changed = True
    return str(soup) if changed else html


def normalize_without_comment_marks(html: Optional[str]) -> str:
    """Parse HTML and return it without comment marks, normalized by the parser.

    Used for equality checks where one side may contain marks and the other may
    not, so both sides go through the same serialization path.
    """
    if not html:
        return ""
    soup = BeautifulSoup(html, "html.parser")
    for mark in soup.find_all("mark", attrs={COMMENT_MARK_ATTRIBUTE: True}):
        mark.unwrap()
    for spot in soup.find_all(COMMENT_SPOT_TAG, attrs={COMMENT_MARK_ATTRIBUTE: True}):
        spot.decompose()
    return str(soup)


def stripped_text(html: Optional[str]) -> str:
    """Visible text of a stored HTML body, for the ``*_stripped`` mirror.

    A comment mark contributes its text like any other tag, which is what
    search wants.
    """
    return strip_tags(html or "")


# ---------------------------------------------------------------------------
# Mark placement for documents the server stores as HTML but does not own
# ---------------------------------------------------------------------------


class MarkTarget:
    """One range that should carry a comment thread id.

    ``prefix``/``suffix`` are a short slice of visible text around the quote,
    used to pick the right occurrence when ``quoted_text`` appears more than
    once. Thread ids are opaque strings: pages and work items generate them on
    the client, and only work item anchors require a UUID.

    An optional structural ``target`` pins the range to a templated data-block
    id instead of to a text substring: ``{"kind": "card"|"row"|"field",
    "id": "R3", "fieldKey": "refused_when"}``. Placement by id survives a
    regeneration that keeps the id and dies cleanly (the target is unplaced)
    when the id disappears.
    """

    __slots__ = ("thread_id", "quoted_text", "prefix", "suffix", "target", "kind")

    def __init__(
        self, thread_id: str, quoted_text: str, prefix: str = "", suffix: str = "", target=None, kind: str = "range"
    ):
        self.thread_id = thread_id
        self.quoted_text = quoted_text
        self.prefix = prefix or ""
        self.suffix = suffix or ""
        self.target = target
        # "range" wraps quoted text; "spot" places a zero-width marker at the
        # caret (between prefix and suffix) with no quoted text.
        self.kind = kind

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, MarkTarget):
            return NotImplemented
        return (self.thread_id, self.quoted_text, self.prefix, self.suffix, self.target, self.kind) == (
            other.thread_id,
            other.quoted_text,
            other.prefix,
            other.suffix,
            other.target,
            other.kind,
        )

    def __hash__(self) -> int:
        return hash((self.thread_id, self.quoted_text, self.prefix, self.suffix, repr(self.target), self.kind))

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"MarkTarget({self.thread_id!r}, {self.quoted_text!r}, target={self.target!r}, kind={self.kind!r})"


class MarkTargetError(ValueError):
    """A mark target is malformed (bad id, blank text, too long)."""


# A thread id ends up in an HTML attribute, so it may not carry the characters
# that would break out of one.
_UNSAFE_THREAD_ID = re.compile(r"""[\s"'<>]""")


def parse_mark_targets(raw: object) -> list[MarkTarget]:
    """Validate a client ``marks`` payload into :class:`MarkTarget` objects.

    Raises :class:`MarkTargetError` with a message meant for the API response.
    """
    if not isinstance(raw, list):
        raise MarkTargetError("marks must be a list.")
    if len(raw) > 100:
        raise MarkTargetError("Too many marks in one request.")

    targets: list[MarkTarget] = []
    seen: set[str] = set()
    for index, item in enumerate(raw):
        if not isinstance(item, dict):
            raise MarkTargetError(f"marks[{index}] must be an object.")

        thread_id = item.get("thread_id")
        # DRF serializes a UUID to str, but accept a UUID object too.
        if isinstance(thread_id, UUID):
            thread_id = str(thread_id)
        if not isinstance(thread_id, str) or not thread_id.strip():
            raise MarkTargetError(f"marks[{index}].thread_id is required.")
        if _UNSAFE_THREAD_ID.search(thread_id):
            raise MarkTargetError(f"marks[{index}].thread_id must be a plain id.")
        if thread_id in seen:
            raise MarkTargetError(f"marks[{index}].thread_id is repeated.")
        seen.add(thread_id)

        kind = item.get("kind") or "range"
        if kind not in ("range", "spot"):
            raise MarkTargetError(f"marks[{index}].kind must be 'range' or 'spot'.")

        prefix = item.get("prefix") or ""
        suffix = item.get("suffix") or ""
        if not isinstance(prefix, str) or not isinstance(suffix, str):
            raise MarkTargetError(f"marks[{index}].prefix and suffix must be strings.")

        quoted_text = item.get("quoted_text")
        if kind == "spot":
            # A spot has no quote: its position is the gap between prefix and
            # suffix, so at least one side of the context must be present.
            if quoted_text not in (None, "") and not (isinstance(quoted_text, str) and not quoted_text.strip()):
                raise MarkTargetError(f"marks[{index}].quoted_text must be empty for a spot.")
            if not prefix.strip() and not suffix.strip():
                raise MarkTargetError(f"marks[{index}] spot needs a prefix or a suffix.")
            if len(prefix) > MAX_CONTEXT_LENGTH or len(suffix) > MAX_CONTEXT_LENGTH:
                raise MarkTargetError(f"marks[{index}] spot context is too long.")
            targets.append(
                MarkTarget(
                    thread_id=thread_id,
                    quoted_text="",
                    prefix=prefix,
                    suffix=suffix,
                    kind="spot",
                )
            )
            continue

        if not isinstance(quoted_text, str) or not quoted_text.strip():
            raise MarkTargetError(f"marks[{index}].quoted_text cannot be blank.")
        if len(quoted_text) > MAX_QUOTED_LENGTH:
            raise MarkTargetError(f"marks[{index}].quoted_text is too long.")

        target = item.get("target")
        if target is not None:
            if not isinstance(target, dict):
                raise MarkTargetError(f"marks[{index}].target must be an object.")
            kind = target.get("kind")
            if kind not in ("card", "row", "field"):
                raise MarkTargetError(f"marks[{index}].target.kind must be card, row or field.")
            target_id = target.get("id")
            if not isinstance(target_id, str) or not target_id.strip():
                raise MarkTargetError(f"marks[{index}].target.id is required.")
            if _UNSAFE_THREAD_ID.search(target_id):
                raise MarkTargetError(f"marks[{index}].target.id must be a plain id.")
            clean = {"kind": kind, "id": target_id.strip()}
            if kind == "field":
                field_key = target.get("fieldKey")
                if not isinstance(field_key, str) or not field_key.strip():
                    raise MarkTargetError(f"marks[{index}].target.fieldKey is required for a field.")
                clean["fieldKey"] = field_key.strip()
            target = clean

        targets.append(
            MarkTarget(
                thread_id=thread_id,
                quoted_text=quoted_text,
                prefix=prefix[:MAX_CONTEXT_LENGTH],
                suffix=suffix[:MAX_CONTEXT_LENGTH],
                target=target,
                kind=kind,
            )
        )
    return targets


def build_marked_html(html: Optional[str], targets: Iterable[MarkTarget]) -> str:
    """Return ``html`` with a wrapper for every target that can be located.

    Only text nodes are split, so the surrounding markup is handed back as it
    was. A range the document no longer contains is skipped (callers compare the
    result to detect that), and a range already carrying the same thread id is
    left alone, so repeating a request is harmless.
    """
    soup = BeautifulSoup(html or "", "html.parser")
    for target in targets:
        _apply_target(soup, target)
    return str(soup)


# An id-based target is located by one of these attributes, then every text
# node inside the element is wrapped. The attribute name is the anchor target,
# so a regeneration that keeps the id keeps the anchor and one that drops it
# leaves the target unplaced — never guessed.
_TARGET_ATTRS = {
    "card": "data-card-id",
    "row": "data-row-id",
    "field": "data-field-key",
}


def _find_target_element(soup: BeautifulSoup, target: dict):
    """Locate the element a structural target points at, or None."""
    kind = target.get("kind")
    target_id = target.get("id")
    attr = _TARGET_ATTRS.get(kind)
    if not attr or not target_id:
        return None
    if kind == "field":
        # A field belongs to a card: find the field row (data-field-key) inside
        # the card identified by data-card-id.
        card = soup.find(attrs={"data-card-id": target_id})
        if card is None:
            return None
        return card.find_next(attrs={"data-field-key": target.get("fieldKey")})
    return soup.find(attrs={attr: target_id})


def _apply_target(soup: BeautifulSoup, target: MarkTarget) -> None:
    if target.kind == "spot":
        _apply_spot(soup, target)
        return
    if target.target is not None:
        element = _find_target_element(soup, target.target)
        if element is None:
            return
        _wrap_element_texts(soup, element, target.thread_id)
        return

    runs = _text_runs(soup)
    start = _find_quote("".join(run.text for run in runs), target.quoted_text, target.prefix, target.suffix)
    if start is None:
        return
    end = start + len(target.quoted_text)

    # Every overlap is worked out before the tree is touched: wrapping one run
    # changes its parent's children, so no coordinate may be read afterwards. A
    # run can meet two disjoint parts of one quote (a second thread anchored
    # across an already marked range), so its spans are applied in one pass.
    spans_by_run: dict[int, list[tuple[int, int]]] = {}
    for index, run in enumerate(runs):
        overlap_start = max(start, run.start)
        overlap_end = min(end, run.end)
        if overlap_start >= overlap_end:
            continue
        spans_by_run.setdefault(index, []).append((overlap_start - run.start, overlap_end - run.start))

    for index, spans in spans_by_run.items():
        _wrap_run(soup, runs[index].string, spans, target.thread_id)


def _apply_spot(soup: BeautifulSoup, target: MarkTarget) -> None:
    """Place a zero-width ``<comment-spot>`` at the gap between prefix and suffix.

    A spot has no quoted text to wrap: the caret sits where ``prefix`` ends and
    ``suffix`` begins. When neither side of the context is still in the document
    the spot cannot be placed and is left unplaced — never guessed at the end of
    the document; the thread then stays in the pane only, marked as orphaned.
    A spot already carrying the thread id is left alone (idempotent).
    """
    if soup.find(COMMENT_SPOT_TAG, attrs={COMMENT_MARK_ATTRIBUTE: target.thread_id}) is not None:
        return

    runs = _text_runs(soup)
    visible = "".join(run.text for run in runs)
    position = _find_spot_gap(visible, target.prefix, target.suffix)
    if position is None:
        return

    marker = soup.new_tag(COMMENT_SPOT_TAG)
    marker[COMMENT_MARK_ATTRIBUTE] = target.thread_id

    if not runs:
        # No text at all: put the marker in the last block, or at the root.
        container = soup.find(["p", "div", "li", "h1", "h2", "h3", "h4", "h5", "h6"]) or soup
        container.append(marker)
        return

    # Find the run containing the gap. A gap at a run boundary sits in the run
    # whose end it is (the text after prefix), so the marker keeps the same
    # inline context as the caret in the editor.
    chosen = runs[-1]
    offset = len(chosen.text)
    for run in runs:
        if run.start <= position < run.end:
            chosen = run
            offset = position - run.start
            break
    else:
        if position == runs[-1].end:
            chosen = runs[-1]
            offset = len(chosen.text)

    _split_run_at(soup, chosen.string, offset, marker)


def _split_run_at(soup: BeautifulSoup, string: NavigableString, offset: int, marker) -> None:
    """Split one text node at ``offset`` and insert ``marker`` at the gap."""
    text = str(string)
    before = text[:offset]
    after = text[offset:]
    if before:
        string.insert_before(soup.new_string(before))
    string.insert_after(marker)
    if after:
        marker.insert_after(soup.new_string(after))
    string.extract()


def _find_spot_gap(visible: str, prefix: str, suffix: str) -> Optional[int]:
    """Best offset where ``prefix`` ends and ``suffix`` begins, or None.

    Every occurrence of the context anchor yields a candidate; the one with the
    most matching context on both sides wins, and a single candidate wins.
    """
    anchors: list[int] = []
    if prefix:
        start = 0
        while True:
            at = visible.find(prefix, start)
            if at == -1:
                break
            anchors.append(at + len(prefix))
            start = at + 1
    if suffix:
        start = 0
        while True:
            at = visible.find(suffix, start)
            if at == -1:
                break
            anchors.append(at)
            start = at + 1
    if not anchors:
        return None

    unique = sorted(set(anchors))

    def score(position: int) -> int:
        total = 0
        if prefix:
            total += _common_suffix_length(visible[:position], prefix)
        if suffix:
            total += _common_prefix_length(visible[position:], suffix)
        return total

    return max(unique, key=lambda position: (score(position), -position))


class _TextRun:
    """One text node outside every comment mark, with its span in the visible text."""

    __slots__ = ("string", "start", "text", "end")

    def __init__(self, string: NavigableString, start: int):
        self.string = string
        self.start = start
        self.text = str(string)
        self.end = start + len(self.text)



def _text_runs(soup: BeautifulSoup) -> list[_TextRun]:
    """Text nodes that may be wrapped, in document order, with their visible spans.

    Text inside an existing comment mark is part of the visible text (a second
    thread can anchor across it) but is never wrapped again, which keeps a
    retried request idempotent. Neighbouring text nodes share one span, so a
    quote is found whether or not the document happens to split it. Whitespace
    only nodes are dropped from the span, so a quote never matches through a
    line break.
    """
    entries: list[tuple[object, str, bool]] = []

    def walk(node, inside_mark: bool) -> None:
        for child in node.children:
            name = getattr(child, "name", None)
            if isinstance(child, NavigableString):
                entries.append((getattr(child, "_normal", child), str(child), inside_mark))
            elif name == COMMENT_MARK_TAG and child.has_attr(COMMENT_MARK_ATTRIBUTE):
                walk(child, True)
            elif name == COMMENT_SPOT_TAG:
                # A spot is zero-width: it has no text and never splits a run.
                continue
            else:
                walk(child, inside_mark)

    walk(soup, False)

    runs: list[_TextRun] = []
    offset = 0
    for node, text, inside_mark in entries:
        if not text.strip():
            continue
        if not inside_mark:
            runs.append(_TextRun(node, offset))
        offset += len(text)
    return runs


def _find_quote(visible: str, quoted_text: str, prefix: str, suffix: str) -> Optional[int]:
    """Best occurrence of ``quoted_text`` in ``visible``, or None."""
    candidates: list[int] = []
    from_index = 0
    while True:
        found = visible.find(quoted_text, from_index)
        if found == -1:
            break
        candidates.append(found)
        from_index = found + 1
    if not candidates:
        return None
    if len(candidates) == 1:
        return candidates[0]

    def score(position: int) -> int:
        before = visible[:position]
        after = visible[position + len(quoted_text) :]
        total = 0
        if prefix:
            total += _common_suffix_length(before, prefix)
        if suffix:
            total += _common_prefix_length(after, suffix)
        return total

    return max(candidates, key=score)


def _common_prefix_length(a: str, b: str) -> int:
    limit = min(len(a), len(b))
    index = 0
    while index < limit and a[index] == b[index]:
        index += 1
    return index


def _common_suffix_length(a: str, b: str) -> int:
    limit = min(len(a), len(b))
    index = 0
    while index < limit and a[-1 - index] == b[-1 - index]:
        index += 1
    return index


def _wrap_run(soup: BeautifulSoup, string: NavigableString, spans: list[tuple[int, int]], thread_id: str) -> None:
    """Split one text node so each span in it becomes its own ``<mark>``."""
    text = str(string)
    if len(spans) == 1 and spans[0][0] <= 0 and spans[0][1] >= len(text):
        mark = soup.new_tag(COMMENT_MARK_TAG)
        mark[COMMENT_MARK_ATTRIBUTE] = thread_id
        # Append first, then swap: an empty new tag that replaces its string
        # first would leave the document with two adjacent strings that
        # BeautifulSoup merges on the next edit.
        mark.append(NavigableString(text))
        string.replace_with(mark)
        return

    ordered: list[NavigableString] = []
    cursor = 0
    for span_start, span_end in sorted(spans):
        if span_start > cursor:
            ordered.append(soup.new_string(text[cursor:span_start]))
        mark = soup.new_tag(COMMENT_MARK_TAG)
        mark[COMMENT_MARK_ATTRIBUTE] = thread_id
        mark.append(NavigableString(text[span_start:span_end]))
        ordered.append(mark)
        cursor = span_end
    if cursor < len(text):
        ordered.append(soup.new_string(text[cursor:]))

    anchor: NavigableString = string
    for node in ordered:
        anchor.insert_after(node)
        anchor = node
    string.extract()


def _wrap_element_texts(soup: BeautifulSoup, element, thread_id: str) -> None:
    """Wrap every text node inside ``element`` in a ``<mark data-comment-thread-id>``.

    Used for id-based targets: a card heading, a table row, or a card field row
    is highlighted as a whole. Inline elements (``<strong>``, ``<td>``) keep
    their shape; only the text inside them is wrapped, so the result stays valid
    HTML (a ``<mark>`` never wraps a ``<tr>`` or ``<table>``).
    """
    # Collect text nodes first: wrapping mutates the tree, so the set of nodes
    # must be fixed before any string is replaced.
    text_nodes: list[NavigableString] = []
    for node in element.descendants:
        if isinstance(node, NavigableString) and node.string and node.string.strip():
            text_nodes.append(node)

    for string in text_nodes:
        if string.parent and string.parent.name == COMMENT_MARK_TAG:
            continue  # already anchored; never wrap twice
        text = str(string)
        mark = soup.new_tag(COMMENT_MARK_TAG)
        mark[COMMENT_MARK_ATTRIBUTE] = thread_id
        mark.append(NavigableString(text))
        string.replace_with(mark)


def escape_attribute(value: str) -> str:
    """Escape a value for use inside a double-quoted HTML attribute."""
    return html_std.escape(value, quote=True)
