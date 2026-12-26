# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The saved timeline a reloaded chat draws: one entry per step, with its result."""

import pytest

from plane.bgtasks.copilot_turn_task import _append_thinking, _attach_result


@pytest.mark.unit
class TestTimelineEntries:
    def test_each_step_is_its_own_entry_keeping_its_call_id(self):
        timeline: list[dict] = []
        _append_thinking(timeline, "step", "Listing projects", call_id="c1")
        _append_thinking(timeline, "step", 'Reading vault file "Ownit"', call_id="c2")

        assert timeline == [
            {"kind": "step", "text": "Listing projects", "call_id": "c1"},
            {"kind": "step", "text": 'Reading vault file "Ownit"', "call_id": "c2"},
        ]

    def test_a_thought_still_grows_in_place(self):
        timeline: list[dict] = []
        _append_thinking(timeline, "thought", "The user wants ")
        _append_thinking(timeline, "thought", "a summary.")

        assert timeline == [{"kind": "thought", "text": "The user wants a summary."}]

    def test_a_result_lands_on_the_line_that_named_the_call(self):
        timeline: list[dict] = []
        _append_thinking(timeline, "step", "Listing projects", call_id="c1")
        _append_thinking(timeline, "step", 'Reading vault file "Ownit"', call_id="c2")
        _attach_result(timeline, "c2", "vault_read_file", {"path_id": "p1"}, {"name": "Ownit"})

        assert timeline[0] == {"kind": "step", "text": "Listing projects", "call_id": "c1"}
        assert timeline[1]["result"] == {"name": "Ownit"}
        assert timeline[1]["tool"] == "vault_read_file"
        assert timeline[1]["arguments"] == {"path_id": "p1"}

    def test_a_result_with_no_line_is_ignored(self):
        timeline: list[dict] = []
        _append_thinking(timeline, "thought", "thinking it over")
        _attach_result(timeline, "missing", "vault_list_files", {}, {"files": []})

        assert timeline == [{"kind": "thought", "text": "thinking it over"}]
