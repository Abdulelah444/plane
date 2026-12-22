# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Undo coverage and the pure inverse/conflict helpers.

Every write tool must either implement an ``inverse`` (undoable) or be marked
``undoable=False`` (with a reason). The inverse functions are pure — they map
``(args, before, result)`` to a plan of steps — so they are tested here without a
database, alongside the snapshot diff that powers conflict detection.
"""

import pytest

import plane.utils.ai_copilot  # noqa: F401 - runs the registry undo annotation
from plane.utils.copilot import registry
from plane.utils.copilot_undo import NOT_UNDOABLE, diff_snapshots


def _tool(name):
    for tool in registry:
        if tool.name == name:
            return tool
    raise AssertionError(f"Tool not registered: {name}")


@pytest.mark.unit
class TestUndoCoverage:
    def test_every_write_tool_has_inverse_or_is_not_undoable(self):
        """The invariant the plan calls for: no write tool may slip through."""
        uncovered = [
            tool.name for tool in registry if not tool.is_read and tool.inverse is None and tool.undoable is not False
        ]
        assert uncovered == [], "Write tools without an `inverse` and without `undoable=False`: " + ", ".join(
            sorted(uncovered)
        )

    def test_not_undoable_tools_registered_and_reasoned(self):
        for name, reason in NOT_UNDOABLE.items():
            tool = _tool(name)
            assert not tool.is_read, f"{name} should be a write tool, not a read"
            assert tool.undoable is False
            assert reason

    def test_every_inverse_has_a_snapshot(self):
        for tool in registry:
            if tool.is_read:
                continue
            if tool.inverse is not None:
                assert tool.snapshot is not None, f"{tool.name} has an inverse but no snapshot"


@pytest.mark.unit
class TestInversePlans:
    # -- create / bulk create -------------------------------------------------
    def test_create_work_item_undo_archives_the_created_item(self):
        tool = _tool("create_work_item")
        plan = tool.inverse({"name": "X"}, {"project_id": "p-1"}, {"id": "i-1", "identifier": "P-1"})
        assert plan["undoable"] is True
        assert plan["steps"] == [{"op": "archive_issues", "project_id": "p-1", "ids": ["i-1"]}]

    def test_create_work_items_undo_archives_every_created_item(self):
        tool = _tool("create_work_items")
        plan = tool.inverse({}, {"project_id": "p-1"}, {"created": [{"id": "i-1"}, {"id": "i-2"}]})
        assert [s["op"] for s in plan["steps"]] == ["archive_issues"]
        assert plan["steps"][0]["ids"] == ["i-1", "i-2"]

    def test_create_that_failed_is_not_undoable(self):
        plan = _tool("create_work_item").inverse({}, {}, {"error": "nope"})
        assert plan["undoable"] is False

    # -- update / bulk update -------------------------------------------------
    def test_update_work_item_undo_restores_before_fields(self):
        before = {
            "project_id": "p-1",
            "items": [
                {
                    "id": "i-1",
                    "fields": {"priority": "low", "name": "Old"},
                    "assignee_ids": ["a-1"],
                    "label_ids": ["l-1"],
                    "module_id": None,
                    "cycle_id": None,
                }
            ],
        }
        plan = _tool("update_work_item").inverse({"identifier": "P-1"}, before, {"updated": ["priority"]})
        assert plan["undoable"] is True
        assert plan["steps"][0]["op"] == "set_issues"
        assert plan["steps"][0]["items"] == before["items"]

    def test_bulk_update_undo_is_one_unit(self):
        before = {
            "project_id": "p-1",
            "items": [{"id": "i-1", "fields": {"priority": "low"}}, {"id": "i-2", "fields": {"priority": "low"}}],
        }
        plan = _tool("update_work_items").inverse({}, before, {"updated_count": 2})
        assert len(plan["steps"]) == 1
        assert plan["steps"][0]["op"] == "set_issues"
        assert len(plan["steps"][0]["items"]) == 2

    # -- archive / restore ----------------------------------------------------
    def test_archive_work_item_undo_restores(self):
        tool = _tool("archive_work_item")
        plan = tool.inverse({"identifier": "P-1"}, {"project_id": "p-1", "ids": ["i-1"]}, {"archived": True})
        assert plan["steps"][0]["op"] == "restore_issues"

    def test_restore_work_item_undo_archives_again(self):
        plan = _tool("restore_work_item").inverse(
            {"identifier": "P-1"}, {"project_id": "p-1", "ids": ["i-1"]}, {"restored": True}
        )
        assert plan["steps"][0]["op"] == "archive_issues"

    def test_delete_work_item_is_not_undoable(self):
        tool = _tool("delete_work_item")
        assert tool.inverse is None
        assert tool.undoable is False
        assert tool.no_undo_reason


@pytest.mark.unit
class TestProjectAndMoveInverses:
    def test_update_project_undo_restores_every_setting(self):
        before = {
            "project_id": "p-1",
            "items": [{"id": "p-1", "fields": {"identifier": "SRC", "timezone": "UTC", "module_view": False}}],
        }
        plan = _tool("update_project").inverse({"project_id": "p-1", "identifier": "NEW"}, before, {"updated": True})
        assert plan["undoable"] is True
        assert plan["steps"] == [{"op": "set_projects", "items": before["items"]}]

    def test_move_to_project_undo_moves_every_item_back(self):
        before = {
            "project_id": "p-1",
            "target_project_id": "p-2",
            "items": [
                {"id": "i-1", "project_id": "p-1", "sequence_id": 4, "state_id": "s-1"},
                {"id": "i-2", "project_id": "p-1", "sequence_id": 5, "state_id": "s-1"},
            ],
        }
        plan = _tool("move_work_items_to_project").inverse(
            {}, before, {"moved": [{"id": "i-1"}, {"id": "i-2"}], "count": 2}
        )
        assert plan["undoable"] is True
        assert plan["steps"] == [{"op": "move_items_to_project", "items": before["items"]}]

    def test_a_failed_move_is_not_undoable(self):
        plan = _tool("move_work_items_to_project").inverse({}, {"items": [{"id": "i-1"}]}, {"error": "nope"})
        assert plan["undoable"] is False

    def test_move_to_project_has_a_snapshot_and_an_inverse(self):
        tool = _tool("move_work_items_to_project")
        assert tool.snapshot is not None
        assert tool.undoable is True


@pytest.mark.unit
class TestMoveAfterSnapshotArgs:
    def test_only_the_move_carries_the_resolved_items(self):
        from plane.utils.ai_copilot import after_snapshot_args as _after_args

        args = {"project_id": "p-1", "target_project_id": "p-2", "identifiers": ["i-1"]}
        result = {"resolved": [{"id": "i-1", "identifier": "SRC-1"}], "moved": [{"id": "i-1"}]}
        assert _after_args("move_work_items_to_project", args, result)["_moved_entries"] == [
            {"id": "i-1", "identifier": "SRC-1"}
        ]
        assert _after_args("update_project", args, result) == args
        assert "_moved_entries" not in _after_args("move_work_items_to_project", args, {"error": "x"})


@pytest.mark.unit
class TestDiffSnapshots:
    def test_no_change_yields_no_conflict(self):
        after = {"project_id": "p-1", "items": [{"id": "i-1", "fields": {"priority": "high"}}]}
        assert diff_snapshots(after, dict(after)) == []

    def test_changed_field_is_reported(self):
        after = {"items": [{"id": "i-1", "fields": {"priority": "high"}}]}
        current = {"items": [{"id": "i-1", "fields": {"priority": "low"}}]}
        changed = diff_snapshots(after, current)
        assert "items.0.fields.priority" in changed

    def test_added_and_removed_keys_are_reported(self):
        assert "items.0.fields.name" in diff_snapshots(
            {"items": [{"fields": {"name": "a"}}]}, {"items": [{"fields": {}}]}
        )
        assert "items.0.fields.name" in diff_snapshots(
            {"items": [{"fields": {}}]}, {"items": [{"fields": {"name": "a"}}]}
        )
