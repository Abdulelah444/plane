# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Dependants: which sections a regenerate makes "may be out of date"."""

import pytest

from plane.utils.template_dependants import dependants_of, regeneration_order


def _section(key, heading=None, blocks=None):
    return {"key": key, "heading": heading or key.title(), "blocks": blocks or []}


@pytest.mark.unit
class TestDependants:
    def test_a_table_column_ref_makes_a_dependant(self):
        sections = [
            _section("requests", blocks=[{"type": "cards", "id_prefix": "R"}]),
            _section("tests", blocks=[{"type": "table", "columns": [{"key": "request", "ref": "requests.id"}]}]),
        ]
        assert dependants_of("requests", sections) == [{"key": "tests", "heading": "Tests"}]

    def test_a_card_field_ref_makes_a_dependant(self):
        sections = [
            _section("tests"),
            _section(
                "tasks",
                blocks=[{"type": "table", "columns": [{"key": "done_when", "ref": "tests.name"}]}],
            ),
        ]
        assert [item["key"] for item in dependants_of("tests", sections)] == ["tasks"]

    def test_a_coverage_block_makes_its_source_section_a_dependant(self):
        # Tests builds a coverage grid from its first block (requests x tests).
        sections = [
            _section("requests"),
            _section(
                "tests",
                blocks=[
                    {"type": "table", "columns": [{"key": "request", "ref": "requests.id"}, {"key": "name"}]},
                    {"type": "coverage", "source_block": 0, "from_column": "request", "to_column": "name"},
                ],
            ),
        ]
        assert [item["key"] for item in dependants_of("requests", sections)] == ["tests"]

    def test_a_section_does_not_depend_on_itself(self):
        sections = [
            _section("tests", blocks=[{"type": "table", "columns": [{"key": "x", "ref": "tests.name"}]}]),
        ]
        assert dependants_of("tests", sections) == []

    def test_a_plain_section_has_no_dependants(self):
        sections = [_section("what"), _section("not")]
        assert dependants_of("what", sections) == []

    def test_dependants_are_not_repeated_and_keep_template_order(self):
        sections = [
            _section("requests"),
            _section("tests", blocks=[{"type": "table", "columns": [{"key": "a", "ref": "requests.id"}]}]),
            _section("tasks", blocks=[{"type": "table", "columns": [{"key": "b", "ref": "requests.id"}]}]),
            _section("tests2", blocks=[{"type": "table", "columns": [{"key": "c", "ref": "requests.id"}]}]),
        ]
        assert [item["key"] for item in dependants_of("requests", sections)] == ["tests", "tasks", "tests2"]

    def test_a_prefix_that_is_not_a_ref_is_ignored(self):
        # "requests_extra.id" must not count as a reference to "requests".
        sections = [
            _section("requests"),
            _section("other", blocks=[{"type": "table", "columns": [{"key": "a", "ref": "requests_extra.id"}]}]),
        ]
        assert dependants_of("requests", sections) == []

    def test_regeneration_order_puts_the_section_first(self):
        sections = [
            _section("requests"),
            _section("tests", blocks=[{"type": "table", "columns": [{"key": "a", "ref": "requests.id"}]}]),
        ]
        assert regeneration_order("requests", sections) == ["requests", "tests"]

    def test_malformed_blocks_do_not_raise(self):
        sections = [
            _section("requests"),
            _section("broken", blocks=[None, {"type": "table"}, {"columns": "nope"}, {"columns": [None, 5]}]),
        ]
        assert dependants_of("requests", sections) == []

    def test_it_accepts_model_objects_not_just_dicts(self):
        class Section:
            def __init__(self, key, blocks):
                self.key = key
                self.heading = key.title()
                self.blocks = blocks

        sections = [
            Section("requests", []),
            Section("tests", [{"type": "table", "columns": [{"key": "a", "ref": "requests.id"}]}]),
        ]
        assert dependants_of("requests", sections) == [{"key": "tests", "heading": "Tests"}]
