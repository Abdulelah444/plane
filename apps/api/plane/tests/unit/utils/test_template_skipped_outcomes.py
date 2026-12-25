# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""A section nobody asked for is reported as skipped, never as failed.

A fill or conversion generates only the sections it was asked for; the rest are
deliberately left alone. They must never read as failures — neither in the stored
run nor in the tool result the copilot reports from.
"""

import pytest

from plane.db.models.template_generation import STATUS_SKIPPED

SKIP_REASON = "Not asked for in this run."


@pytest.mark.unit
class TestSkippedIsAStatusOfItsOwn:
    def test_skipped_is_distinct_from_done_partial_and_failed(self):
        from plane.db.models import template_generation as models

        assert STATUS_SKIPPED == "skipped"
        assert {
            models.STATUS_DONE,
            models.STATUS_PARTIAL,
            models.STATUS_FAILED,
            STATUS_SKIPPED,
        } == {"done", "partial", "failed", "skipped"}
        # A skipped section has no content, so it is never read as context.
        assert STATUS_SKIPPED not in models.STATUS_WITH_CONTENT

    def test_the_groups_name_skipped_apart_from_failed(self):
        from plane.utils.copilot_template import _three_groups

        rows = [
            {"key": "a", "heading": "A", "status": "done", "error": "", "missing": []},
            {"key": "b", "heading": "B", "status": "partial", "error": "one blank", "missing": []},
            {"key": "c", "heading": "C", "status": "failed", "error": "timed out", "missing": []},
            {"key": "d", "heading": "D", "status": "skipped", "error": "", "missing": []},
            {"key": "e", "heading": "E", "status": "skipped", "error": "", "missing": []},
        ]

        groups = _three_groups(rows, [])

        assert groups["filled"] == ["A"]
        assert [row["key"] for row in groups["partial"]] == ["b"]
        assert [row["key"] for row in groups["failed"]] == ["c"]
        # Backward compatible: only genuine failures, and only their keys.
        assert groups["failed_sections"] == ["c"]
        assert groups["skipped_sections"] == ["d", "e"]
        assert groups["skipped"] == [
            {"key": "d", "heading": "D", "reason": SKIP_REASON},
            {"key": "e", "heading": "E", "reason": SKIP_REASON},
        ]
        assert groups["summary"] == "1 of 5 sections filled, 1 partly filled, 1 failed, 2 skipped."

    def test_a_reason_kept_on_a_skipped_row_is_reported(self):
        from plane.utils.copilot_template import _three_groups

        rows = [{"key": "d", "heading": "D", "status": "skipped", "error": "No source text.", "missing": []}]

        groups = _three_groups(rows, [])

        assert groups["skipped"] == [{"key": "d", "heading": "D", "reason": "No source text."}]
        assert groups["failed"] == [] and groups["failed_sections"] == []

    def test_everything_skipped_is_not_a_failure(self):
        from plane.utils.copilot_template import _three_groups

        rows = [
            {"key": "a", "heading": "A", "status": "skipped", "error": "", "missing": []},
            {"key": "b", "heading": "B", "status": "skipped", "error": "", "missing": []},
        ]

        groups = _three_groups(rows, [])

        assert groups["summary"] == "0 of 2 sections filled, 2 skipped."
        assert "failed" not in groups["summary"]
