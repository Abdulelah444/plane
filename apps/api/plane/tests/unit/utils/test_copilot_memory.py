# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Read memory: compacting, trimming and rendering prior read results."""

import pytest

from plane.utils.copilot_memory import (
    compact_result,
    memory_size,
    remember,
    render_memory,
    trim_memory,
)


@pytest.mark.unit
class TestCompact:
    def test_a_document_result_is_kept(self):
        result = {
            "identifier": "OWNIT-8",
            "name": "Plan",
            "outline": [{"id": "h1", "name": "Tasks", "size": 42, "empty": False}],
            "description_text": "Do it.",
        }
        record = compact_result(result)
        assert record["identifier"] == "OWNIT-8"
        assert record["outline"][0]["id"] == "h1"
        assert record["text"] == "Do it."

    def test_a_bare_list_is_not_remembered(self):
        assert compact_result({"work_items": []}) is None
        assert compact_result({"projects": [{"id": "x"}]}) is None

    def test_path_and_text_are_remembered(self):
        record = compact_result({"path": "/spec.md", "text": "hello", "outline": []})
        assert record["identifier"] == "/spec.md"
        assert record["text"] == "hello"

    def test_a_non_dict_is_none(self):
        assert compact_result("hello") is None


@pytest.mark.unit
class TestTrim:
    def _record(self, identifier, text=None, outline=None):
        record = {"identifier": identifier, "outline": outline or [], "name": ""}
        if text:
            record["text"] = text
        return record

    def test_under_budget_keeps_everything(self):
        memory = [self._record("A", "short")]
        assert trim_memory(memory, 10_000) == memory

    def test_text_is_dropped_before_outlines(self):
        memory = [
            self._record("Old", "z" * 5000),
            self._record("New", "y" * 5000, [{"id": "h1", "name": "Tasks", "size": 1, "empty": False}]),
        ]
        trimmed = trim_memory(memory, 4000)
        # Full text dropped oldest-first; the newest outline survives.
        assert trimmed[0].get("text") is None
        assert trimmed[0]["identifier"] == "Old"
        assert trimmed[1]["outline"]

    def test_oldest_records_are_dropped_last_resort(self):
        memory = [
            self._record("A"),
            self._record("B"),
            self._record("C"),
        ]
        # A budget that fits exactly one record keeps the newest only.
        fit_one = memory_size([memory[-1]])
        trimmed = trim_memory(memory, fit_one)
        assert [r["identifier"] for r in trimmed] == ["C"]

    def test_never_mutates_its_input(self):
        memory = [self._record("A", "text")]
        snapshot = [dict(r) for r in memory]
        trim_memory(memory, 10)
        assert memory == snapshot

    def test_size_is_stable_after_trim(self):
        memory = [self._record("A", "x" * 5000), self._record("B", "y" * 5000)]
        trimmed = trim_memory(memory, 3000)
        assert memory_size(trimmed) <= 3000


@pytest.mark.unit
class TestRemember:
    def test_append_and_trim(self):
        memory = remember([], {"identifier": "X", "text": "hello", "outline": []})
        assert [r["identifier"] for r in memory] == ["X"]

    def test_non_document_result_changes_nothing(self):
        assert remember([], {"work_items": []}) == []


@pytest.mark.unit
class TestRender:
    def test_names_items_and_empty_headings(self):
        memory = [
            {
                "identifier": "OWNIT-8",
                "name": "Plan",
                "outline": [
                    {"id": "h1", "name": "Tasks", "size": 0, "empty": True},
                    {"id": "h2", "name": "Tasks", "size": 120, "empty": False},
                ],
                "text": "- One",
            }
        ]
        rendered = render_memory(memory)
        assert "OWNIT-8" in rendered
        assert "empty" in rendered
        assert "- One" in rendered

    def test_empty_memory_renders_nothing(self):
        assert render_memory([]) == ""

    def test_a_record_without_identifier_still_renders_outline(self):
        rendered = render_memory(
            [
                {
                    "identifier": "",
                    "name": "Tasks",
                    "outline": [{"id": "h1", "name": "Tasks", "size": 3, "empty": False}],
                    "text": "",
                }
            ]
        )
        assert "h1" in rendered


@pytest.mark.unit
class TestTrimmedMemorySaysSo:
    def _record(self, identifier, text=None, outline=None):
        record = {"identifier": identifier, "outline": outline or [], "name": ""}
        if text:
            record["text"] = text
        return record

    def test_dropped_records_are_named_in_the_rendered_memory(self):
        memory = [
            self._record("OLD-1", "x" * 2_000),
            self._record("OLD-2", "y" * 2_000),
            self._record("NEW-3", "z" * 100),
        ]
        # A budget that fits the newest record only.
        fit_one = memory_size([memory[-1]])
        trimmed = trim_memory(memory, fit_one)
        rendered = render_memory(trimmed)
        assert "trimmed" in rendered.lower()
        assert "OLD-1" in rendered
        assert "OLD-2" in rendered
        assert "re-read" in rendered.lower()

    def test_omitted_text_is_named_in_the_rendered_memory(self):
        memory = [
            self._record("OWNIT-1", "a" * 2_000, [{"id": "h1", "name": "Tasks", "size": 9, "empty": False}]),
            self._record("OWNIT-2", "b" * 2_000, [{"id": "h2", "name": "Notes", "size": 9, "empty": False}]),
        ]
        trimmed = trim_memory(memory, 3_000)
        rendered = render_memory(trimmed)
        # Text was dropped for at least one record, and the memory says so.
        assert "omitted" in rendered.lower()
        assert "trimmed" in rendered.lower()

    def test_untrimmed_memory_has_no_trim_notice(self):
        memory = [self._record("OWNIT-1", "short text")]
        rendered = render_memory(memory)
        assert "trimmed" not in rendered.lower()


@pytest.mark.unit
class TestAllRecordsDroppedNotice:
    def test_when_every_record_is_dropped_the_memory_still_says_so(self):
        records = [
            {"identifier": f"A-{i}", "name": "n", "outline": [{"id": "h1", "name": "H", "size": 9, "empty": False}]}
            for i in range(3)
        ]
        # A budget of one character: nothing fits, but the notice must survive.
        trimmed = trim_memory(records, 1)
        assert trimmed
        rendered = render_memory(trimmed)
        assert "trimmed" in rendered.lower()
        for i in range(3):
            assert f"A-{i}" in rendered
        assert "re-read" in rendered.lower()
