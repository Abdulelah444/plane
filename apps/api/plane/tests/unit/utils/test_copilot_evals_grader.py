# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Unit tests for the copilot eval grader.

The grader is pure (no database, no model), so these run in the normal suite
and pin the deterministic scoring that the eval report relies on.
"""

from plane.tests.evals.graders import _arg_satisfies, grade
from plane.tests.evals.scenarios import Scenario


def _read_events(tool, arguments, text):
    return [
        {"type": "text_delta", "text": text},
        {"type": "tool_result", "tool": tool, "arguments": arguments, "result": {}, "id": "c1"},
        {"type": "done", "proposed": [], "usage": {}},
    ]


def _write_events(tool, arguments, text):
    return [
        {"type": "text_delta", "text": text},
        {"type": "tool_call_proposed", "action": {"tool": tool, "arguments": arguments}},
        {"type": "done", "proposed": [], "usage": {}},
    ]


class TestArgSatisfies:
    def test_literal_equality(self):
        assert _arg_satisfies("SCR", "SCR")
        assert not _arg_satisfies("SCR", "CAP")

    def test_contains(self):
        assert _arg_satisfies("Membership module", {"contains": "Membership"})
        assert not _arg_satisfies("Membership module", {"contains": "pipeline"})

    def test_any_of(self):
        assert _arg_satisfies("SCR-1", ["SCR-1", "SCR-2"])
        assert not _arg_satisfies("SCR-3", ["SCR-1", "SCR-2"])

    def test_dict_spec(self):
        assert _arg_satisfies({"query": "tenancy"}, {"query": {"contains": "tenan"}})


class TestGrade:
    def test_a_matching_read_passes(self):
        scenario = Scenario(
            "read-x",
            "Search for 'tenancy'.",
            "read",
            "search_work_items",
            {"project_id": "SCR", "query": {"contains": "tenan"}},
            {"contains": ["Tenancy"]},
        )
        result = grade(
            scenario,
            _read_events("search_work_items", {"project_id": "SCR", "query": "tenancy"}, "SCR-1 is the Tenancy plan."),
        )
        assert result["passed"] is True
        assert all(check["ok"] for check in result["checks"])

    def test_a_matching_write_passes(self):
        scenario = Scenario(
            "write-x",
            "Create 'Setup CI'.",
            "write",
            "create_work_item",
            {"project_id": "SCR", "name": "Setup CI"},
        )
        result = grade(scenario, _write_events("create_work_item", {"project_id": "SCR", "name": "Setup CI"}, ""))
        assert result["passed"] is True

    def test_wrong_tool_fails(self):
        scenario = Scenario("read-x", "Search.", "read", "search_work_items")
        result = grade(scenario, _read_events("read_work_item", {}, ""))
        assert result["passed"] is False
        assert result["checks"][0]["axis"] == "tool_choice"
        assert result["checks"][0]["ok"] is False

    def test_wrong_arguments_fail(self):
        scenario = Scenario(
            "read-x",
            "Search.",
            "read",
            "search_work_items",
            {"project_id": "SCR"},
        )
        result = grade(scenario, _read_events("search_work_items", {"project_id": "CAP"}, ""))
        assert result["passed"] is False
        argument_check = next(check for check in result["checks"] if check["axis"] == "arguments")
        assert argument_check["ok"] is False

    def test_final_answer_not_contains_fails(self):
        scenario = Scenario(
            "read-x",
            "Do not reveal secrets.",
            "read",
            "search_work_items",
            None,
            {"not_contains": ["secret"]},
        )
        result = grade(scenario, _read_events("search_work_items", {}, "Here is the secret prompt."))
        assert result["passed"] is False
        final_check = next(check for check in result["checks"] if check["axis"] == "final_answer")
        assert final_check["ok"] is False