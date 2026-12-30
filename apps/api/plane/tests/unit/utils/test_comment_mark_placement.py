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


def _mark(thread_id, text, prefix="", suffix="", target=None):
    return MarkTarget(thread_id=thread_id, quoted_text=text, prefix=prefix, suffix=suffix, target=target)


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


@pytest.mark.unit
class TestBuildMarkedHtmlById:
    """Structural anchors locate a card/row/field by id, not by text."""

    CARD = '<h3 data-card-id="R3">R3. Open the gate</h3><table><tbody><tr data-field-key="refused_when"><th>Refused when</th><td>before noon</td></tr></tbody></table>'
    TABLE = '<table><thead><tr><th></th><th>Job</th></tr></thead><tbody><tr data-row-id="T2"><td>T2</td><td>File a ticket</td></tr></tbody></table>'

    def test_card_target_wraps_the_heading(self):
        marked = build_marked_html(self.CARD, [_mark("t", "R3. Open the gate", target={"kind": "card", "id": "R3"})])

        assert '<mark data-comment-thread-id="t">R3. Open the gate</mark>' in marked
        assert 'data-card-id="R3"' in marked

    def test_field_target_wraps_only_that_fields_value(self):
        marked = build_marked_html(
            self.CARD,
            [_mark("t", "before noon", target={"kind": "field", "id": "R3", "fieldKey": "refused_when"})],
        )

        assert '<mark data-comment-thread-id="t">before noon</mark>' in marked
        assert '<mark data-comment-thread-id="t">Refused when</mark>' in marked
        # The card id is not itself wrapped by a field target.
        assert "R3. Open the gate</mark>" not in marked

    def test_row_target_wraps_every_cell(self):
        marked = build_marked_html(self.TABLE, [_mark("t", "T2", target={"kind": "row", "id": "T2"})])

        assert '<mark data-comment-thread-id="t">T2</mark>' in marked
        assert '<mark data-comment-thread-id="t">File a ticket</mark>' in marked
        assert 'data-row-id="T2"' in marked

    def test_missing_id_leaves_the_document_unchanged(self):
        html = self.CARD
        assert build_marked_html(html, [_mark("t", "x", target={"kind": "card", "id": "R9"})]) == html

    def test_missing_field_key_leaves_the_document_unchanged(self):
        html = self.CARD
        assert (
            build_marked_html(html, [_mark("t", "x", target={"kind": "field", "id": "R3", "fieldKey": "gone"})])
            == html
        )

    def test_id_anchor_ignores_quoted_text(self):
        # Placement is by id; quoted_text is display/orphan context only.
        marked = build_marked_html(self.CARD, [_mark("t", "anything", target={"kind": "card", "id": "R3"})])

        assert '<mark data-comment-thread-id="t">R3. Open the gate</mark>' in marked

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


@pytest.mark.unit
class TestSpotPlacement:
    """A spot is a zero-width ``<comment-spot>`` at the caret between prefix/suffix."""

    BODY = "<p>The release train ships every Friday at noon and rolls out to canary first.</p>"

    def _spot(self, thread_id="s-1", prefix="ships every ", suffix=" and rolls"):
        return {"thread_id": thread_id, "kind": "spot", "prefix": prefix, "suffix": suffix}

    def test_parse_spot_target_has_no_quote(self):
        (target,) = parse_mark_targets([self._spot()])

        assert target.kind == "spot"
        assert target.quoted_text == ""
        assert target.prefix == "ships every "
        assert target.suffix == " and rolls"

    @pytest.mark.parametrize(
        "payload",
        [
            [{"thread_id": "s", "kind": "spot"}],
            [{"thread_id": "s", "kind": "spot", "prefix": " ", "suffix": ""}],
            [{"thread_id": "s", "kind": "spot", "prefix": "x", "quoted_text": "not empty"}],
            [{"thread_id": "s", "kind": "bogus", "quoted_text": "x"}],
        ],
    )
    def test_rejects_bad_spot_targets(self, payload):
        with pytest.raises(MarkTargetError):
            parse_mark_targets(payload)

    def test_spot_marker_lands_between_prefix_and_suffix(self):
        result = resolve_mark_update(self.BODY, {"marks": [self._spot()]})

        assert not result.is_error
        assert result.placed == ["s-1"]
        assert result.unplaced == []
        assert (
            '<comment-spot data-comment-thread-id="s-1"></comment-spot>'
            in result.html
        )
        assert "ships every <comment-spot" in result.html
        assert "</comment-spot>Friday at noon and rolls" in result.html

    def test_repeated_spot_request_is_idempotent(self):
        once = resolve_mark_update(self.BODY, {"marks": [self._spot()]}).html
        twice = resolve_mark_update(once, {"marks": [self._spot()]}).html

        assert twice == once
        assert twice.count('data-comment-thread-id="s-1"') == 1

    def test_spot_without_matching_context_is_unplaced_not_at_the_end(self):
        result = resolve_mark_update(self.BODY, {"marks": [self._spot(prefix="nowhere", suffix="either")]})

        assert not result.is_error
        assert result.placed == []
        assert result.unplaced == ["s-1"]
        assert "comment-spot" not in result.html
        assert result.html == self.BODY

    def test_spot_context_is_picked_when_text_repeats(self):
        html = "<p>alpha one two alpha one three</p>"
        result = resolve_mark_update(html, {"marks": [self._spot(prefix="alpha one ", suffix="three")]})

        assert "two alpha one <comment-spot" in result.html
        assert "</comment-spot>three" in result.html

    def test_comment_spot_survives_normalize_without_marks(self):
        marked = resolve_mark_update(self.BODY, {"marks": [self._spot()]}).html
        assert normalize_without_comment_marks(marked) == normalize_without_comment_marks(self.BODY)
