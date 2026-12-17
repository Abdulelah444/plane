# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Comment marks placed by the server into a stored HTML body.

These cover the case a collaborative page body creates: the client knows the
quote, not the whole document, so the server inserts the wrapper. The insert
must never touch the surrounding markup, must be idempotent, and must report a
range it could not find instead of guessing.
"""

import pytest

from plane.utils.comment_mark_update import resolve_mark_update
from plane.utils.comment_marks import (
    MarkTarget,
    MarkTargetError,
    build_marked_html,
    normalize_without_comment_marks,
    parse_mark_targets,
)


def _mark(thread_id, text, prefix="", suffix=""):
    return MarkTarget(thread_id=thread_id, quoted_text=text, prefix=prefix, suffix=suffix)


@pytest.mark.unit
class TestParseMarkTargets:
    def test_reads_a_range_and_its_context(self):
        targets = parse_mark_targets(
            [{"thread_id": "t-1", "quoted_text": "Friday at noon", "prefix": "ships every ", "suffix": " and"}]
        )

        assert targets == [_mark("t-1", "Friday at noon", "ships every ", " and")]

    def test_context_is_optional(self):
        (target,) = parse_mark_targets([{"thread_id": "t-1", "quoted_text": "x"}])
        assert target.prefix == ""
        assert target.suffix == ""

    @pytest.mark.parametrize(
        "payload",
        [
            None,
            "not a list",
            {},
            [{"quoted_text": "x"}],
            [{"thread_id": " ", "quoted_text": "x"}],
            [{"thread_id": "t", "quoted_text": "   "}],
            [{"thread_id": "t", "quoted_text": "x"}, {"thread_id": "t", "quoted_text": "y"}],
            [{"thread_id": 'a"b', "quoted_text": "x"}],
            [{"thread_id": "t", "quoted_text": "x", "prefix": 3}],
        ],
    )
    def test_rejects_malformed_targets(self, payload):
        with pytest.raises(MarkTargetError):
            parse_mark_targets(payload)

    def test_quoted_text_is_kept_verbatim(self):
        (target,) = parse_mark_targets([{"thread_id": "t", "quoted_text": " padded "}])
        assert target.quoted_text == " padded "


@pytest.mark.unit
class TestBuildMarkedHtml:
    def test_wraps_only_the_quoted_characters(self):
        marked = build_marked_html("<p>The release ships Friday at noon.</p>", [_mark("t-1", "Friday at noon")])

        assert marked == '<p>The release ships <mark data-comment-thread-id="t-1">Friday at noon</mark>.</p>'

    def test_leaves_the_rest_of_the_markup_byte_for_byte(self):
        html = (
            '<p class="lead">Intro <strong>bold</strong> text</p>'
            '<ul><li>first</li><li>second &amp; more</li></ul>'
        )
        marked = build_marked_html(html, [_mark("t", "second & more")])

        # Removing the wrapper gives back the original document.
        assert normalize_without_comment_marks(marked).replace(" ", "") == normalize_without_comment_marks(
            html
        ).replace(" ", "")

    def test_quote_inside_formatted_runs_is_wrapped_per_run(self):
        marked = build_marked_html("<p>before <strong>bold quote</strong> after</p>", [_mark("t", "bold quote")])

        assert '<mark data-comment-thread-id="t">bold quote</mark>' in marked

    def test_quote_spanning_runs_is_wrapped_piece_by_piece(self):
        marked = build_marked_html("<p>one <em>two</em> three</p>", [_mark("t", "one two")])

        assert marked.count('data-comment-thread-id="t"') == 2

    def test_repeated_quote_uses_context_to_pick_the_right_one(self):
        html = "<p>Friday at noon is when the train ships every Friday at noon and rolls out.</p>"
        marked = build_marked_html(html, [_mark("t", "Friday at noon", "the train ships every ", " and rolls out.")])

        assert '<mark data-comment-thread-id="t">Friday at noon</mark> and rolls out' in marked
        assert "ships every Friday at noon</" not in marked

    def test_quote_that_is_not_present_leaves_the_document_unchanged(self):
        html = "<p>Hello world</p>"
        assert build_marked_html(html, [_mark("t", "goodbye")]) == html

    def test_repeated_request_is_idempotent(self):
        once = build_marked_html("<p>Hello world</p>", [_mark("t", "world")])
        twice = build_marked_html(once, [_mark("t", "world")])

        assert twice == once

    def test_second_thread_inside_an_existing_mark_is_left_alone(self):
        # The visible text offered for wrapping ends at the mark's boundary, so
        # a quote that starts inside an existing mark is not re-anchored. This
        # keeps a retried request harmless and never nests marks.
        existing = build_marked_html("<p>Hello world</p>", [_mark("a", "Hello wo")])
        both = build_marked_html(existing, [_mark("b", "lo world")])

        assert both == existing
        assert normalize_without_comment_marks(both).count("Hello world") == 1

    def test_second_thread_anchors_its_own_range(self):
        existing = build_marked_html("<p>Hello world again</p>", [_mark("a", "Hello wo")])
        both = build_marked_html(existing, [_mark("b", "again")])

        assert 'data-comment-thread-id="a"' in both
        assert 'data-comment-thread-id="b"' in both
        assert normalize_without_comment_marks(both).count("Hello world again") == 1

    def test_text_inside_an_existing_mark_is_not_wrapped_again(self):
        existing = build_marked_html("<p>Hello world</p>", [_mark("a", "world")])
        again = build_marked_html(existing, [_mark("a", "world")])

        assert again == existing


@pytest.mark.unit
class TestResolveMarkUpdate:
    STORED = "<p>Hello world from Plane</p>"

    def test_whole_document_with_marks_is_accepted(self):
        result = resolve_mark_update(
            self.STORED,
            {"description_html": '<p>Hello <mark data-comment-thread-id="t">world</mark> from Plane</p>'},
        )

        assert not result.is_error
        assert '<mark data-comment-thread-id="t">world</mark>' in result.html

    def test_whole_document_cannot_change_content(self):
        result = resolve_mark_update(self.STORED, {"description_html": "<p>Rewritten</p>"})

        assert result.is_error
        assert "cannot change the document content" in result.error_message

    def test_ranges_are_placed_into_the_stored_body(self):
        result = resolve_mark_update(self.STORED, {"marks": [{"thread_id": "t", "quoted_text": "world"}]})

        assert not result.is_error
        assert result.placed == ["t"]
        assert result.unplaced == []

    def test_unfindable_range_is_reported(self):
        result = resolve_mark_update(self.STORED, {"marks": [{"thread_id": "t", "quoted_text": "gone"}]})

        assert not result.is_error
        assert result.placed == []
        assert result.unplaced == ["t"]
        assert result.html == self.STORED

    def test_neither_shape_is_an_error(self):
        result = resolve_mark_update(self.STORED, {})
        assert result.is_error
        assert "description_html or marks" in result.error_message

    def test_non_string_html_is_an_error(self):
        result = resolve_mark_update(self.STORED, {"description_html": None})
        assert result.is_error
        assert result.error_field == "description_html"
