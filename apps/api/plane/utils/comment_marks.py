# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Helpers for comment marks stored inside work item descriptions.

A comment mark is a ``<mark data-comment-thread-id="...">`` wrapper around a
quoted range. The wrapper is presentation/anchoring metadata only: exports and
Copilot reads strip it and keep the marked text, and the mark-only description
endpoint uses :func:`strip_comment_marks` to prove that a request changed only
comment marks and never the document content.
"""

from __future__ import annotations

from typing import Optional

from bs4 import BeautifulSoup

COMMENT_MARK_ATTRIBUTE = "data-comment-thread-id"


def strip_comment_marks(html: Optional[str]) -> str:
    """Remove comment-mark wrappers while keeping their inner HTML untouched."""
    if not html:
        return ""

    if COMMENT_MARK_ATTRIBUTE not in html:
        return html

    soup = BeautifulSoup(html, "html.parser")
    marks = soup.find_all("mark", attrs={COMMENT_MARK_ATTRIBUTE: True})
    if not marks:
        return html
    for mark in marks:
        mark.unwrap()
    return str(soup)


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
    return str(soup)
