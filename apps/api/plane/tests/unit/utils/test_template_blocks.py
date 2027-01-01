# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The typed-block renderer/validator that replaces model-authored Markdown."""

import pytest

from plane.utils.content_validator import validate_html_content
from plane.utils.template_blocks import (
    collect_open_items,
    collect_open_items_across,
    normalize_blocks_data,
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

    def test_checklist_skips_a_blank_fixed_item(self):
        # An old template's stray blank first item must not render as an empty
        # checkbox.
        html = render_blocks(
            [{"type": "checklist", "fixed_items": ["", "present"]}],
            {"0": {"items": ["extra"]}},
        )
        assert html.count('data-type="taskItem"') == 2
        assert "present" in html
        assert "extra" in html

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

    def test_open_marker_keeps_its_attribute_through_a_save(self):
        # The OPEN marker is identified by ``data-open``; a save must not turn it
        # into plain text (nh3 strips any attribute it does not know by name).
        html = render_blocks([{"type": "list"}], {"0": {"items": [{"open": "who decides?"}]}})
        valid, message, clean = validate_html_content(html)
        assert valid, message
        assert 'data-open="true"' in clean
        assert "OPEN" in clean
        assert "who decides?" in clean

    def test_open_answer_inside_a_card_survives_a_save(self):
        html = render_blocks(
            [REQUESTS_BLOCK],
            {"0": {"cards": [{"title": "X", "who": {"open": "who calls?"}}]}},
        )
        valid, message, clean = validate_html_content(html)
        assert valid, message
        assert 'data-open="true"' in clean
        # A second round-trip is stable: the attribute is not lost on later saves.
        _valid, _message, again = validate_html_content(clean)
        assert 'data-open="true"' in again

    def test_inline_emphasis_only(self):
        html = render_blocks(
            [{"type": "prose"}], {"0": {"paragraphs": ["**bold** and `code` and [x](https://e.com)"]}}
        )
        assert "<strong>bold</strong>" in html
        assert "<code>code</code>" in html
        assert '<a href="https://e.com">x</a>' in html

    def test_checks_block_renders_no_flags_when_empty(self):
        # A code-built Checks section with no problems must never render empty:
        # it says "No flags." so the document never shows an empty section.
        html = render_blocks([{"type": "checks", "title": "Checks"}], {"0": {"problems": []}})
        assert "No flags." in html

    def test_checks_block_renders_each_problem(self):
        html = render_blocks(
            [{"type": "checks", "title": "Checks"}],
            {"0": {"problems": [{"section": "Tests", "message": "a ref is missing"}]}},
        )
        assert "Tests" in html
        assert "a ref is missing" in html

    def test_open_items_block_renders_none_when_empty(self):
        html = render_blocks([{"type": "open_items"}], {"0": {"rows": []}})
        assert "None." in html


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
class TestValidateBlankValues:
    """A blank required value must not count as done (card 3)."""

    CARDS = {
        "type": "cards",
        "id_prefix": "R",
        "title_label": "Name",
        "fields": [
            {"key": "who", "label": "Who may call", "kind": "text"},
            {"key": "refused_when", "label": "Refused when", "kind": "list"},
        ],
    }

    def test_an_empty_cards_list_fails(self):
        errors = validate_blocks([self.CARDS], {"0": {"cards": []}})
        assert any("at least 1 card" in e for e in errors)

    def test_a_card_with_only_open_values_passes(self):
        data = {"0": {"cards": [{"title": "Create", "who": {"open": "who?"}, "refused_when": [{"open": "when?"}]}]}}
        assert validate_blocks([self.CARDS], data) == []

    def test_a_blank_field_is_named_with_id_key_and_label(self):
        data = {"0": {"cards": [{"title": "Signal a remove", "who": "Admin", "refused_when": []}]}}
        errors = validate_blocks([self.CARDS], data)
        assert any(
            'Card R1 ("Signal a remove") is missing "refused_when" (Refused when)' in e for e in errors
        ), errors

    def test_an_open_empty_question_is_blank(self):
        data = {"0": {"cards": [{"title": "Create", "who": {"open": ""}, "refused_when": ["x"]}]}}
        errors = validate_blocks([self.CARDS], data)
        assert any('missing "who"' in e for e in errors)

    def test_an_optional_field_may_be_blank(self):
        block = {
            "type": "cards",
            "id_prefix": "R",
            "fields": [
                {"key": "who", "label": "Who may call", "kind": "text"},
                {"key": "refused_when", "label": "Refused when", "kind": "list", "optional": True},
            ],
        }
        data = {"0": {"cards": [{"title": "Create", "who": "Admin"}]}}
        assert validate_blocks([block], data) == []

    def test_min_items_on_a_list_field_is_enforced(self):
        block = {
            "type": "cards",
            "id_prefix": "R",
            "fields": [{"key": "refused_when", "label": "Refused when", "kind": "list", "min_items": 2}],
        }
        data = {"0": {"cards": [{"title": "Create", "refused_when": ["one"]}]}}
        errors = validate_blocks([block], data)
        assert any("at least 2 item" in e for e in errors)

    def test_min_cards_is_enforced(self):
        block = {**self.CARDS, "min_cards": 2}
        data = {"0": {"cards": [{"title": "Create", "who": "A", "refused_when": ["x"]}]}}
        errors = validate_blocks([block], data)
        assert any("at least 2 card" in e for e in errors)

    def test_a_missing_column_fails(self):
        block = {"type": "table", "columns": [{"key": "job", "label": "Job"}, {"key": "owner", "label": "Owner"}]}
        data = {"0": {"rows": [{"job": "billing"}]}}
        errors = validate_blocks([block], data)
        assert any('missing "owner" (Owner)' in e for e in errors)

    def test_an_optional_column_may_be_blank(self):
        block = {
            "type": "table",
            "columns": [{"key": "job", "label": "Job"}, {"key": "owner", "label": "Owner", "optional": True}],
        }
        data = {"0": {"rows": [{"job": "billing"}]}}
        assert validate_blocks([block], data) == []

    def test_a_row_id_column_is_filled_by_code_not_failed(self):
        block = {
            "type": "table",
            "row_id_prefix": "J",
            "columns": [{"key": "num", "label": "J#"}, {"key": "name", "label": "Name"}],
        }
        data = {"0": {"rows": [{"name": "First"}]}}
        assert validate_blocks([block], data) == []
        html = render_blocks([block], data)
        assert "<td>J1</td>" in html

    def test_min_items_on_a_list_block_is_enforced(self):
        errors = validate_blocks([{"type": "list", "min_items": 2}], {"0": {"items": ["one"]}})
        assert any("min_items 2" in e for e in errors)

    def test_exact_lines_on_prose_is_enforced(self):
        errors = validate_blocks([{"type": "prose", "exact_lines": 3}], {"0": {"paragraphs": ["one", "two"]}})
        assert any("exactly 3" in e for e in errors)

    def test_fixed_first_rows_appear_first_exactly_once(self):
        block = {
            "type": "table",
            "row_id_prefix": "T",
            "fixed_first_rows": [{"task": "Create the module folder", "depends_on": "", "done_when": ""}],
            "columns": [
                {"key": "task", "label": "Task"},
                {"key": "depends_on", "label": "Depends on"},
                {"key": "done_when", "label": "Done when"},
            ],
        }
        # The model repeats the fixed row; it must be dropped so it appears once.
        data = {
            "0": {
                "rows": [
                    {"task": "Create the module folder", "depends_on": "", "done_when": ""},
                    {"task": "Store memberships", "depends_on": "T1", "done_when": "t_x"},
                ]
            }
        }
        html = render_blocks([block], data)
        assert html.count("Create the module folder") == 1
        assert html.index("Create the module folder") < html.index("Store memberships")
        # The fixed row is first (T1), the model's row follows (T2).
        assert '<tr data-row-id="T1">' in html
        assert '<tr data-row-id="T2">' in html


REQUESTS_BLOCK = {
    "type": "cards",
    "id_prefix": "R",
    "title_label": "Name",
    "fields": [
        {"key": "who", "label": "Who may call", "kind": "text"},
        {"key": "refused_when", "label": "Refused when", "kind": "list"},
    ],
}

RECORDS_BLOCK = {
    "type": "cards",
    "id_prefix": "D",
    "title_label": "Record",
    "fields": [
        {
            "key": "fields",
            "label": "Fields",
            "kind": "table",
            "columns": [
                {"key": "field", "label": "Field"},
                {"key": "meaning", "label": "Meaning"},
            ],
        },
        {"key": "states", "label": "States", "kind": "list"},
    ],
}

CORRECT_CARD = {"0": {"cards": [{"title": "Signal a create", "who": "Provisioning", "refused_when": [{"open": "?"}]}]}}


@pytest.mark.unit
class TestNormalizeCards:
    """A model's slightly different layout is converted, never left blank."""

    def test_every_layout_normalises_to_the_same_data_and_html(self):
        layouts = [
            CORRECT_CARD,
            # 1. ``fields`` as an object of key -> value.
            {
                "0": {
                    "cards": [
                        {
                            "title": "Signal a create",
                            "fields": {"who": "Provisioning", "refused_when": [{"open": "?"}]},
                        }
                    ]
                }
            },
            # 2. ``fields`` as a list of {key, value} entries.
            {
                "0": {
                    "cards": [
                        {
                            "title": "Signal a create",
                            "fields": [
                                {"key": "who", "value": "Provisioning"},
                                {"key": "refused_when", "value": [{"open": "?"}]},
                            ],
                        }
                    ]
                }
            },
            # 3. labels (and their relaxed forms) as keys on the card itself.
            {
                "0": {
                    "cards": [
                        {
                            "title": "Signal a create",
                            "Who may call": "Provisioning",
                            "Refused when": [{"open": "?"}],
                        }
                    ]
                }
            },
            # 4. the title as ``Name`` (the block's title_label), entries spelled
            # {name, text} / {label, content}.
            {
                "0": {
                    "cards": [
                        {
                            "Name": "Signal a create",
                            "fields": [
                                {"name": "Who may call", "text": "Provisioning"},
                                {"label": "refused-when", "content": [{"open": "?"}]},
                            ],
                        }
                    ]
                }
            },
        ]
        normalised = [normalize_blocks_data([REQUESTS_BLOCK], layout) for layout in layouts]
        first_data, first_leftover = normalised[0]
        assert first_leftover == []
        for data, leftover in normalised:
            assert leftover == []
            assert data == first_data
        html = render_blocks([REQUESTS_BLOCK], first_data)
        for data, _ in normalised:
            assert render_blocks([REQUESTS_BLOCK], data) == html
        # Nothing blank: the values are drawn.
        assert "<td>Provisioning</td>" in html
        assert "OPEN" in html
        # And the block validates, so the model is not asked again.
        assert validate_blocks([REQUESTS_BLOCK], first_data) == []

    def test_the_reported_ownit_132_layout_draws_its_values(self):
        """OWNIT-132's layout: values go into their fields, not into blank cells."""
        data, leftover = normalize_blocks_data(
            [REQUESTS_BLOCK],
            {
                "0": {
                    "cards": [
                        {
                            "title": "Signal a create",
                            "fields": {"Who may call": "Provisioning", "Refused when": [{"open": "?"}]},
                        }
                    ]
                }
            },
        )
        assert leftover == []
        html = render_blocks([REQUESTS_BLOCK], data)
        assert "<td>Provisioning</td>" in html
        assert data["0"]["cards"][0]["title"] == "Signal a create"

    def test_an_unindexed_wrapper_of_a_one_block_section_is_placed(self):
        """With one block there is nothing to be ambiguous about: ``{"cards": [...]}``
        is that block's value."""
        data, leftover = normalize_blocks_data(
            [REQUESTS_BLOCK], {"cards": [{"title": "Signal a create", "who": "Provisioning", "refused_when": []}]}
        )
        assert leftover == []
        assert data["0"]["cards"][0]["who"] == "Provisioning"

    def test_card_title_from_title_label_or_name(self):
        data, _ = normalize_blocks_data(
            [REQUESTS_BLOCK],
            {"0": {"cards": [{"Name": "Signal a create", "who": "Provisioning"}]}},
        )
        assert data["0"]["cards"][0]["title"] == "Signal a create"

    def test_bare_card_list_is_accepted(self):
        data, _ = normalize_blocks_data(
            [REQUESTS_BLOCK],
            {"0": [{"title": "Signal a create", "who": "Provisioning", "refused_when": [{"open": "?"}]}]},
        )
        assert data["0"]["cards"][0]["who"] == "Provisioning"
        assert validate_blocks([REQUESTS_BLOCK], data) == []

    def test_a_filled_value_is_never_overwritten_by_an_empty_one(self):
        data, _ = normalize_blocks_data(
            [REQUESTS_BLOCK],
            {"0": {"cards": [{"title": "X", "who": "Provisioning", "Who may call": ""}]}},
        )
        assert data["0"]["cards"][0]["who"] == "Provisioning"

    def test_an_exact_key_wins_over_a_relaxed_label(self):
        block = {
            "type": "cards",
            "fields": [
                {"key": "who", "label": "Caller"},
                {"key": "caller", "label": "Who may call"},
            ],
        }
        data, leftover = normalize_blocks_data(
            [block], {"0": {"cards": [{"title": "X", "who": "exact", "Who may call": "relaxed"}]}}
        )
        assert data["0"]["cards"][0]["who"] == "exact"
        assert data["0"]["cards"][0]["caller"] == "relaxed"
        assert leftover == []


@pytest.mark.unit
class TestNormalizeRecordsFields:
    """``fields`` is a real field of the Records block, not always a wrapper."""

    def test_a_real_fields_table_is_left_alone(self):
        layout = {
            "0": {
                "cards": [
                    {
                        "title": "Tenancy",
                        "fields": [{"field": "id", "meaning": "the tenant"}],
                        "states": ["active"],
                    }
                ]
            }
        }
        data, leftover = normalize_blocks_data([RECORDS_BLOCK], layout)
        assert leftover == []
        assert data["0"]["cards"][0]["fields"] == [{"field": "id", "meaning": "the tenant"}]
        html = render_blocks([RECORDS_BLOCK], data)
        assert "<th>Field</th>" in html and "<td>id</td>" in html and "<td>the tenant</td>" in html

    def test_the_wrapped_records_layout_is_unwrapped(self):
        lucid = {
            "0": {
                "cards": [
                    {
                        "name": "Tenancy",
                        "fields": {
                            "fields": [{"Field": "id", "Meaning": "the tenant"}],
                            "states": ["active", "locked"],
                        },
                    }
                ]
            }
        }
        data, leftover = normalize_blocks_data([RECORDS_BLOCK], lucid)
        assert leftover == []
        card = data["0"]["cards"][0]
        assert card["title"] == "Tenancy"
        assert card["fields"] == [{"field": "id", "meaning": "the tenant"}]
        assert card["states"] == ["active", "locked"]
        html = render_blocks([RECORDS_BLOCK], data)
        assert "<td>id</td>" in html
        assert "<li>active</li>" in html

    def test_the_wrapped_list_form_is_unwrapped_too(self):
        wrapped = {
            "0": {
                "cards": [
                    {
                        "title": "Tenancy",
                        "fields": [
                            {"key": "fields", "value": [{"field": "id", "meaning": "the tenant"}]},
                            {"key": "states", "value": ["active"]},
                        ],
                    }
                ]
            }
        }
        data, leftover = normalize_blocks_data([RECORDS_BLOCK], wrapped)
        assert leftover == []
        assert data["0"]["cards"][0]["fields"] == [{"field": "id", "meaning": "the tenant"}]
        assert data["0"]["cards"][0]["states"] == ["active"]


@pytest.mark.unit
class TestNormalizeTables:
    TABLE = {
        "type": "table",
        "columns": [
            {"key": "job", "label": "It does not"},
            {"key": "owner", "label": "Which module does"},
        ],
    }

    def test_rows_by_label(self):
        data, leftover = normalize_blocks_data(
            [self.TABLE], {"0": {"rows": [{"It does not": "billing", "which_module_does": "Ledger"}]}}
        )
        assert leftover == []
        assert data["0"]["rows"] == [{"job": "billing", "owner": "Ledger"}]

    def test_rows_as_plain_lists(self):
        data, leftover = normalize_blocks_data([self.TABLE], {"0": {"rows": [["billing", "Ledger"]]}})
        assert leftover == []
        assert data["0"]["rows"] == [{"job": "billing", "owner": "Ledger"}]

    def test_a_list_of_the_wrong_length_is_reported_not_placed(self):
        data, leftover = normalize_blocks_data([self.TABLE], {"0": {"rows": [["billing"]]}})
        assert leftover
        assert "1 values" in " ".join(leftover)
        # Not placed — a shifted row would read as wrong data.
        assert data["0"]["rows"] == []

    def test_a_bare_row_list_is_accepted(self):
        data, _ = normalize_blocks_data([self.TABLE], {"0": [{"job": "billing", "owner": "Ledger"}]})
        assert data["0"]["rows"] == [{"job": "billing", "owner": "Ledger"}]

    def test_a_cards_table_field_takes_rows_or_a_bare_list(self):
        rows = normalize_blocks_data(
            [RECORDS_BLOCK], {"0": {"cards": [{"title": "T", "fields": {"fields": {"rows": [["id", "the tenant"]]}}}]}}
        )[0]
        bare = normalize_blocks_data(
            [RECORDS_BLOCK], {"0": {"cards": [{"title": "T", "fields": {"fields": [["id", "the tenant"]]}}]}}
        )[0]
        assert rows == bare
        assert rows["0"]["cards"][0]["fields"] == [{"field": "id", "meaning": "the tenant"}]


@pytest.mark.unit
class TestNormalizeReportsAndRoundTrips:
    # "DONE" is no exact key or label, but its relaxed form fits both fields.
    AMBIGUOUS = {
        "type": "cards",
        "fields": [
            {"key": "done-when", "label": "Finished", "kind": "text"},
            {"key": "doneby", "label": "Finished by", "kind": "text"},
        ],
    }

    def test_a_label_match_finds_its_field(self):
        block = {
            "type": "cards",
            "fields": [{"key": "changes", "label": "Changes (records, or nothing)", "kind": "text"}],
        }
        data, leftover = normalize_blocks_data([block], {"0": {"cards": [{"title": "X", "changes": "none"}]}})
        assert data["0"]["cards"][0]["changes"] == "none"
        assert leftover == []

    def test_an_ambiguous_relaxed_match_is_reported_not_guessed(self):
        data, leftover = normalize_blocks_data([self.AMBIGUOUS], {"0": {"cards": [{"title": "X", "DONE": "yes"}]}})
        assert leftover
        card = data["0"]["cards"][0]
        assert "done-when" not in card and "doneby" not in card
        assert card["DONE"] == "yes"  # reported (above) and kept, never guessed

    def test_an_unknown_key_is_reported_and_kept(self):
        data, leftover = normalize_blocks_data(
            [REQUESTS_BLOCK], {"0": {"cards": [{"title": "X", "who": "A", "Refused by": "nobody"}]}}
        )
        assert leftover
        assert data["0"]["cards"][0]["Refused by"] == "nobody"
        assert data["0"]["cards"][0]["who"] == "A"

    def test_open_values_survive_and_draw_as_an_open_marker(self):
        data, _ = normalize_blocks_data(
            [REQUESTS_BLOCK],
            {"0": {"cards": [{"title": "X", "fields": [{"key": "who", "value": {"open": "who calls?"}}]}]}},
        )
        assert data["0"]["cards"][0]["who"] == {"open": "who calls?"}
        assert collect_open_items(data) == ["who calls?"]
        assert "OPEN" in render_blocks([REQUESTS_BLOCK], data)
        assert 'data-open="true"' in render_blocks([REQUESTS_BLOCK], data)

    def test_blocks_wrapper_is_unwrapped_and_ids_are_optional(self):
        data, _ = normalize_blocks_data(
            [REQUESTS_BLOCK], {"blocks": [{"cards": [{"title": "X", "who": "A", "refused_when": []}]}]}
        )
        assert data["0"]["cards"][0]["who"] == "A"

    def test_normalising_twice_equals_once_and_the_input_is_untouched(self):
        import copy
        import json

        original = {"0": {"cards": [{"title": "X", "fields": {"who": "A", "Refused when": [{"open": "?"}]}}]}}
        snapshot = copy.deepcopy(original)
        once, leftover_once = normalize_blocks_data([REQUESTS_BLOCK], original)
        twice, leftover_twice = normalize_blocks_data([REQUESTS_BLOCK], once)
        assert once == twice
        assert sorted(map(str, leftover_once)) == sorted(map(str, leftover_twice))
        assert json.dumps(original, sort_keys=True) == json.dumps(snapshot, sort_keys=True)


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
