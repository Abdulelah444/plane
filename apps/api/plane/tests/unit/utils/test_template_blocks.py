# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The typed-block renderer/validator that replaces model-authored Markdown."""

import pytest

from plane.utils.template_blocks import (
    collect_open_items,
    collect_open_items_across,
    parse_model_json,
    render_blocks,
    resolve_ref,
    validate_blocks,
)


@pytest.mark.unit
class TestParseModelJson:
    def test_plain_and_fenced(self):
        assert parse_model_json('{"a": 1}') == {"a": 1}
        assert parse_model_json('```json\n{"a": 1}\n```') == {"a": 1}

    def test_trailing_comma(self):
        assert parse_model_json('{"a": 1,}') == {"a": 1}

    def test_garbage_returns_none(self):
        assert parse_model_json("") is None
        assert parse_model_json("not json at all") is None


@pytest.mark.unit
class TestRenderBlocks:
    def test_prose_and_list(self):
        html = render_blocks(
            [{"type": "prose", "exact_lines": 3}, {"type": "list"}],
            {"0": {"paragraphs": ["one", "two"]}, "1": {"items": ["a", "b"]}},
        )
        assert "<p>one</p>" in html
        assert "<p>two</p>" in html
        assert "<ul><li>a</li><li>b</li></ul>" in html

    def test_checklist_prepends_fixed_items(self):
        html = render_blocks(
            [{"type": "checklist", "fixed_items": ["always", "present"]}],
            {"0": {"items": ["extra"]}},
        )
        assert html.count('data-type="taskItem"') == 3
        assert html.index("always") < html.index("extra")
        assert '<input type="checkbox">' in html

    def test_table_has_header_and_rows(self):
        html = render_blocks(
            [{"type": "table", "columns": [{"key": "job", "label": "It does not"}]}],
            {"0": {"rows": [{"job": "X"}]}},
        )
        assert "<table><thead><tr><th>It does not</th></tr></thead><tbody><tr><td>X</td></tr></tbody></table>" in html

    def test_table_row_id_prefix(self):
        html = render_blocks(
            [{"type": "table", "row_id_prefix": "T", "columns": [{"key": "task", "label": "Task"}]}],
            {"0": {"rows": [{"task": "A"}, {"task": "B"}]}},
        )
        assert "<td>T1</td>" in html
        assert "<td>T2</td>" in html
        # Each row carries its stable id as an anchorable attribute.
        assert '<tr data-row-id="T1">' in html
        assert '<tr data-row-id="T2">' in html

    def test_cards_assign_ids_and_render_fields(self):
        html = render_blocks(
            [
                {
                    "type": "cards",
                    "id_prefix": "R",
                    "title_label": "Name",
                    "fields": [{"key": "who", "label": "Who may call", "kind": "text"}],
                }
            ],
            {"0": {"cards": [{"title": "Create", "who": "Admin"}]}},
        )
        assert '<h3 data-card-id="R1">R1. Create</h3>' in html
        assert '<tr data-field-key="who">' in html
        assert "<th>Who may call</th>" in html
        assert "<td>Admin</td>" in html

    def test_open_marker_renders_inline(self):
        html = render_blocks([{"type": "list"}], {"0": {"items": [{"open": "who decides?"}]}})
        assert 'data-open="true"' in html
        assert "OPEN" in html
        assert "who decides?" in html

    def test_inline_emphasis_only(self):
        html = render_blocks(
            [{"type": "prose"}], {"0": {"paragraphs": ["**bold** and `code` and [x](https://e.com)"]}}
        )
        assert "<strong>bold</strong>" in html
        assert "<code>code</code>" in html
        assert '<a href="https://e.com">x</a>' in html


@pytest.mark.unit
class TestValidateBlocks:
    def test_missing_block_and_min_rows(self):
        errors = validate_blocks([{"type": "table", "min_rows": 2, "columns": []}], {"1": []})
        assert any("missing output" in e for e in errors)

        errors = validate_blocks(
            [{"type": "table", "min_rows": 5, "columns": []}], {"0": {"rows": [{"a": 1}]}}
        )
        assert any("min_rows 5" in e for e in errors)


@pytest.mark.unit
class TestOpenItems:
    def test_collect_across_sections(self):
        sections = [{"key": "requests", "heading": "Requests"}, {"key": "tests", "heading": "Tests"}]
        data = {
            "requests": {"0": {"cards": [{"title": "R", "out": {"open": "which status?"}}]}},
            "tests": {},
        }
        rows = collect_open_items_across(sections, data)
        assert [r["question"] for r in rows] == ["which status?"]
        assert rows[0]["section"] == "Requests"

    def test_prose_open_normalised(self):
        assert collect_open_items({"0": {"paragraphs": ["the answer is OPEN: needs review"]}}) == [
            "needs review"
        ]


@pytest.mark.unit
class TestResolveRef:
    def test_resolve(self):
        data = {"requests": {"0": {"cards": [{"id": "R1", "title": "Create"}]}}}
        result = resolve_ref("requests.id", data, {})
        assert result["values"] == ["R1"]

    def test_missing_section(self):
        result = resolve_ref("missing.name", {}, {})
        assert result["missing"] == ["missing.name"]


@pytest.mark.unit
class TestCheckSections:
    def test_bad_ref_is_reported(self):
        from plane.utils.template_blocks import check_sections

        sections = [
            {
                "key": "tests",
                "heading": "Tests",
                "blocks": [
                    {
                        "type": "table",
                        "columns": [{"key": "request", "label": "Request", "ref": "requests.id"}],
                    }
                ],
            }
        ]
        data_by_key = {"tests": {"0": {"rows": [{"request": "R1"}]}}}

        problems = check_sections(sections, data_by_key)
        assert any('"requests.id"' in p["message"] for p in problems)

    def test_valid_doc_has_no_problems(self):
        from plane.utils.template_blocks import check_sections

        sections = [
            {"key": "requests", "heading": "Requests", "blocks": [{"type": "cards", "id_prefix": "R", "fields": []}]},
            {
                "key": "tests",
                "heading": "Tests",
                "blocks": [{"type": "table", "columns": [{"key": "request", "ref": "requests.id"}]}],
            },
        ]
        data_by_key = {
            "requests": {"0": {"cards": [{"title": "Create", "id": "R1"}]}},
            "tests": {"0": {"rows": [{"request": "R1"}]}},
        }

        assert check_sections(sections, data_by_key) == []

    def test_min_rows_reported(self):
        from plane.utils.template_blocks import check_sections

        sections = [{"key": "not", "heading": "Not", "blocks": [{"type": "table", "min_rows": 5, "columns": []}]}]
        data_by_key = {"not": {"0": {"rows": [{"job": "x"}]}}}

        problems = check_sections(sections, data_by_key)
        assert any("min_rows 5" in p["message"] for p in problems)
