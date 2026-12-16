# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Comment marks: sanitizer allowlist, stripping and Copilot readability."""

import pytest

from plane.utils.comment_marks import (
    COMMENT_MARK_ATTRIBUTE,
    normalize_without_comment_marks,
    strip_comment_marks,
)
from plane.utils.content_validator import validate_html_content
from plane.utils.copilot_text import markdown_of_html
from plane.utils.copilot_work_item_reader import text_of


@pytest.mark.unit
class TestCommentMarkSanitizer:
    def test_mark_and_thread_id_survive_sanitization(self):
        html = (
            '<p>Hello <mark data-comment-thread-id="thread-1">world</mark>!</p>'
        )
        valid, _message, clean = validate_html_content(html)

        assert valid
        assert "<mark" in clean
        assert 'data-comment-thread-id="thread-1"' in clean
        assert "world" in clean

    def test_unknown_attributes_on_mark_are_stripped(self):
        html = '<p><mark data-comment-thread-id="t" onclick="alert(1)">text</mark></p>'
        _valid, _message, clean = validate_html_content(html)

        assert 'data-comment-thread-id="t"' in clean
        assert "onclick" not in clean


@pytest.mark.unit
class TestStripCommentMarks:
    def test_removes_wrapper_and_keeps_inner_html(self):
        html = '<p>Hello <mark data-comment-thread-id="t1"><strong>world</strong></mark>.</p>'
        stripped = strip_comment_marks(html)

        assert stripped == "<p>Hello <strong>world</strong>.</p>"
        assert COMMENT_MARK_ATTRIBUTE not in stripped

    def test_removes_nested_overlapping_marks(self):
        html = (
            '<p><mark data-comment-thread-id="a">Hel'
            '<mark data-comment-thread-id="b">lo</mark> world</mark></p>'
        )
        assert strip_comment_marks(html) == "<p>Hello world</p>"

    def test_leaves_plain_mark_tags_alone(self):
        html = '<p><mark>highlighted</mark> <mark data-comment-thread-id="t">quoted</mark></p>'
        assert strip_comment_marks(html) == "<p><mark>highlighted</mark> quoted</p>"

    def test_marked_and_unmarked_html_compare_equal(self):
        unmarked = "<p>Hello world</p>"
        marked = '<p>Hello <mark data-comment-thread-id="t">world</mark></p>'
        assert normalize_without_comment_marks(marked) == normalize_without_comment_marks(unmarked)


@pytest.mark.unit
class TestCopilotStripsCommentMarks:
    def test_markdown_of_html_drops_mark_and_thread_id(self):
        html = '<h2>Overview</h2><p>Hello <mark data-comment-thread-id="t1">world</mark>.</p>'
        markdown = markdown_of_html(html)

        assert "Hello world." in markdown
        assert "<mark" not in markdown
        assert "data-comment-thread-id" not in markdown
        assert "t1" not in markdown

    def test_text_of_drops_mark_and_thread_id(self):
        html = '<p>Hello <mark data-comment-thread-id="t1">world</mark>.</p>'
        text = text_of(html)

        assert text == "Hello world."
        assert "mark" not in text
        assert "t1" not in text
