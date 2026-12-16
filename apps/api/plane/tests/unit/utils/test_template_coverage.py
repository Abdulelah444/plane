# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Coverage grids: built by code from refs, with gaps computed, never asked of the model."""

import pytest

from plane.utils import template_generation as tg
from plane.utils.template_blocks import render_blocks
from plane.utils.template_coverage import build_coverage, collect_ref_values, compute_gaps


@pytest.mark.unit
class TestCoverageMath:
    def test_fills_matching_pairs_and_lists_the_rest_as_gaps(self):
        payload = build_coverage(["R1", "R2"], ["t_a", "t_b"], [("R1", "t_a"), ("R2", "t_a")])

        assert payload["filled"] == ["0:0", "1:0"]
        assert payload["gaps"] == [
            {"row": "R1", "column": "t_b"},
            {"row": "R2", "column": "t_b"},
        ]

    def test_ignores_pairs_naming_an_unknown_row_or_column(self):
        payload = build_coverage(["R1"], ["t_a"], [("R9", "t_a"), ("R1", "nope")])
        assert payload["filled"] == []
        assert len(payload["gaps"]) == 1

    def test_deduplicates_repeated_pairs(self):
        payload = build_coverage(["R1"], ["t_a"], [("R1", "t_a"), ("R1", "t_a")])
        assert payload["filled"] == ["0:0"]

    def test_no_gaps_when_everything_is_covered(self):
        payload = build_coverage(["R1"], ["t_a"], [("R1", "t_a")])
        assert payload["gaps"] == []

    def test_gaps_are_derived_not_stored(self):
        # Recomputing from the same inputs always agrees with the payload.
        payload = build_coverage(["R1", "R2"], ["x"], [("R2", "x")])
        assert compute_gaps(payload["rows"], payload["columns"], payload["filled"]) == payload["gaps"]


@pytest.mark.unit
class TestRefCollection:
    def test_reads_a_field_from_cards_and_rows(self):
        data = {"0": {"rows": [{"request": "R1"}, {"request": "R2"}, {"request": "R1"}]}}
        assert collect_ref_values(data, "request") == ["R1", "R2"]

    def test_reads_nested_card_fields(self):
        data = {"0": {"cards": [{"fields": [{"request": "R3"}]}]}}
        assert collect_ref_values(data, "request") == ["R3"]

    def test_returns_nothing_when_the_field_is_absent(self):
        assert collect_ref_values({"0": {"rows": [{"other": "x"}]}}, "request") == []


@pytest.mark.unit
class TestCoverageBuiltFromGeneratedData:
    def _blocks(self):
        return [
            {"type": "table", "columns": [{"key": "request"}, {"key": "name"}]},
            {
                "type": "coverage",
                "source_block": 0,
                "from_column": "request",
                "to_column": "name",
                "rows_label": "Request",
                "columns_label": "Test",
            },
        ]

    def test_pairs_come_from_rows_carrying_both_values(self):
        data = {
            "0": {
                "rows": [
                    {"request": "R1", "name": "a_succeeds"},
                    {"request": "R1", "name": "a_refused"},
                    {"request": "R2", "name": "b_succeeds"},
                ]
            }
        }
        out = tg._attach_coverage(self._blocks(), data)

        coverage = out["1"]
        assert coverage["rows"] == ["R1", "R2"]
        assert coverage["columns"] == ["a_succeeds", "a_refused", "b_succeeds"]
        assert coverage["filled"] == ["0:0", "0:1", "1:2"]
        # R2 has no refused test: that is the gap the owner asked to see.
        assert {"row": "R2", "column": "a_refused"} in coverage["gaps"]

    def test_a_missing_source_block_yields_an_empty_grid(self):
        out = tg._attach_coverage(self._blocks(), {})
        assert out["1"]["rows"] == []
        assert out["1"]["gaps"] == []

    def test_the_grid_renders_as_a_real_table_with_gap_marks(self):
        # Two tests, only one of which R1 has: the other cell must read GAP.
        data = {"0": {"rows": [{"request": "R1", "name": "a"}, {"request": "R2", "name": "b"}]}}
        out = tg._attach_coverage(self._blocks(), data)
        html = render_blocks(self._blocks(), out)

        assert "<table>" in html
        assert "<th>Request</th>" in html
        assert html.count("yes") == 2
        assert "GAP" in html


@pytest.mark.unit
class TestCoverageRenderingFallback:
    def test_open_items_block_renders_none_when_empty(self):
        html = render_blocks([{"type": "open_items"}], {"0": {"rows": []}})
        assert "None." in html

    def test_open_items_block_lists_questions(self):
        html = render_blocks([{"type": "open_items"}], {"0": {"rows": [{"question": "who?", "section": "Requests"}]}})
        assert "who?" in html
        assert "Requests" in html


@pytest.mark.unit
class TestCodeBuiltBlocksAreNotModelOutput:
    def test_validation_ignores_coverage_and_relations(self):
        from plane.utils.template_blocks import validate_blocks

        blocks = [
            {"type": "table", "columns": [{"key": "a"}]},
            {"type": "coverage"},
            {"type": "relations"},
        ]
        # The model answered block 0 only; the code-built blocks must not fail it.
        assert validate_blocks(blocks, {"0": {"rows": [{"a": "x"}]}}) == []

    def test_the_schema_no_longer_asks_for_code_built_blocks(self):
        schema = tg._schema_for_model(
            {"heading": "Tests", "blocks": [{"type": "table"}, {"type": "coverage"}, {"type": "open_items"}]}
        )
        assert '"table"' in schema
        assert '"coverage"' not in schema
        assert '"open_items"' not in schema
