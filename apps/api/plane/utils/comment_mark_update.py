# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The shared rule behind a comment-mark update.

Every document that can carry comment anchors accepts a mark update in one of
two shapes, decided by whether the document can be sent whole:

* **whole document** (``description_html``): the client sends the body with its
  marks. The body may keep or add marks, but every other byte of content must be
  identical, so this path can never be used to edit a document. Work item
  descriptions and page bodies (when their writer is the only one editing) use
  it.
* **ranges only** (``marks``): the client names the ranges to anchor and the
  server places the wrappers in the stored body. A collaborative page body is
  owned by the live server, so nothing may push a whole copy back; only this
  shape is safe there.

Both shapes end in the same place: ``result_html`` with the marks applied, or a
4xx answer built from ``error``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from plane.utils.comment_marks import (
    MarkTarget,
    MarkTargetError,
    build_marked_html,
    normalize_without_comment_marks,
    parse_mark_targets,
)
from plane.utils.content_validator import validate_html_content


@dataclass
class MarkUpdateResult:
    """Either the HTML to store, or an error to answer with."""

    html: Optional[str] = None
    error_field: Optional[str] = None
    error_message: Optional[str] = None
    #: ``mark`` requests only: thread ids placed in the body, never in the body.
    placed: list[str] = field(default_factory=list)
    unplaced: list[str] = field(default_factory=list)

    @property
    def is_error(self) -> bool:
        return self.error_field is not None


def _sanitize(html: Optional[str]) -> tuple[Optional[str], Optional[str]]:
    """Validate and sanitize HTML, returning (html, error)."""
    is_valid, error_msg, sanitized_html = validate_html_content(html or "")
    if not is_valid:
        return None, error_msg or "HTML content is not valid"
    return sanitized_html or "", None


def resolve_mark_update(stored_html: Optional[str], data) -> MarkUpdateResult:
    """Decide the new stored HTML for a mark update request.

    ``data`` is the request body. ``description_html`` wins when present; else
    ``marks`` is applied to the stored body. Nothing is saved here.
    """
    stored = stored_html or ""

    if "description_html" in data:
        raw = data.get("description_html")
        if not isinstance(raw, str):
            return MarkUpdateResult(
                error_field="description_html",
                error_message="This field is required and must be a string.",
            )
        incoming, error = _sanitize(raw)
        if error is not None:
            return MarkUpdateResult(error_field="description_html", error_message=error)
        stored_sanitized, stored_error = _sanitize(stored)
        if stored_error is not None:
            return MarkUpdateResult(error_field="error", error_message=stored_error)
        if normalize_without_comment_marks(incoming) != normalize_without_comment_marks(stored_sanitized):
            return MarkUpdateResult(
                error_field="error",
                error_message=(
                    "This endpoint only adds or removes comment marks; it cannot change the document content."
                ),
            )
        return MarkUpdateResult(html=incoming)

    if "marks" in data:
        try:
            targets: list[MarkTarget] = parse_mark_targets(data.get("marks"))
        except MarkTargetError as error:
            return MarkUpdateResult(error_field="marks", error_message=str(error))
        if not targets:
            return MarkUpdateResult(error_field="marks", error_message="Provide at least one mark.")
        result = MarkUpdateResult(html=build_marked_html(stored, targets))
        result.placed, result.unplaced = _partition_placed(result.html or "", targets)
        return result

    return MarkUpdateResult(
        error_field="error",
        error_message="Send description_html or marks.",
    )


def _partition_placed(html: str, targets: list[MarkTarget]) -> tuple[list[str], list[str]]:
    """Which targets now have a wrapper carrying their thread id in ``html``."""
    placed: list[str] = []
    unplaced: list[str] = []
    for target in targets:
        needle = f'data-comment-thread-id="{target.thread_id}"'
        (placed if needle in html else unplaced).append(target.thread_id)
    return placed, unplaced


def error_response_payload(result: MarkUpdateResult) -> dict:
    """The 400 body for a failed mark update."""
    if result.error_field == "error":
        return {"error": result.error_message}
    return {result.error_field or "error": [result.error_message]}
