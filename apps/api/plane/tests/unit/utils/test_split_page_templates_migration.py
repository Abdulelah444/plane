# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""0132 splits page-scoped sections out of the task template."""

import importlib

import pytest

_migration = importlib.import_module("plane.db.migrations.0132_split_page_templates")
_sections_by_target = _migration._sections_by_target
_section_pairs = _migration._section_pairs


@pytest.mark.unit
class TestSplitPageTemplates:
    def test_separates_task_and_page_sections(self):
        settings = {
            "sections": [
                {"name": "What it is", "prompt": "p1", "target": "task"},
                {"name": "API design", "prompt": "p2", "target": "page"},
                {"name": "Open questions", "prompt": "p3", "target": "task"},
                {"name": "Links", "prompt": "p4", "target": "page"},
            ]
        }

        task, page = _sections_by_target(settings)

        assert [s["name"] for s in task] == ["What it is", "Open questions"]
        assert [s["name"] for s in page] == ["API design", "Links"]

    def test_sections_without_target_go_to_task(self):
        settings = {"sections": [{"name": "Summary", "prompt": ""}]}

        task, page = _sections_by_target(settings)

        assert [s["name"] for s in task] == ["Summary"]
        assert page == []

    def test_missing_or_empty_sections(self):
        assert _sections_by_target({}) == ([], [])
        assert _sections_by_target({"sections": []}) == ([], [])
        assert _sections_by_target({"sections": "nonsense"}) == ([], [])

    def test_section_pairs_skip_non_dict_and_fallback_heading(self):
        pairs = _section_pairs([{"name": "A", "prompt": "pa"}, "not-a-dict", {"key": "k", "prompt": "pb"}])

        assert pairs == [("A", "pa"), ("k", "pb")]
