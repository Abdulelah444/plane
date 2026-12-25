# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Repeating the OWNIT-132 conversation says what the document actually holds.

The conversation is the one that went wrong: "this does not follow our design
document template" on an item that had text, a fill, and then "what went wrong?".
The model is stubbed with the OWNIT-132 answer — typed tables, request and record
cards — whose card values are all blank. Whatever the model claims, the answer
the person reads must name the sections that are not complete.

Append-only: this file grows new cases as later cards surface them.
"""

import pytest

from plane.utils import copilot_template

from plane.tests.contract.app import test_copilot_template_preflight_app as preflight
from plane.tests.contract.app.test_copilot_template_preflight_app import (  # noqa: F401
    BLANK,
    _issue,
    _stub_model,
    project,
    task_template,
)

__all__ = ["BLANK", "_issue", "_stub_model", "preflight", "project", "task_template"]


def _conversation(create_user, project, task_template):
    """The OWNIT-132 sequence: the item gets the template, then the fill is asked for."""
    issue = _issue(project, description_html="<p>Billing owns invoices. Workers report usage.</p>", user=create_user)
    applied = copilot_template.apply_template(
        create_user,
        project.workspace.slug,
        project,
        {"target_id": str(issue.id), "template_id": str(task_template.id)},
    )
    return issue, applied


@pytest.mark.contract
class TestOwnit132Conversation:
    def test_the_fill_result_names_the_blank_sections(self, project, create_user, task_template, monkeypatch):
        _stub_model(monkeypatch, BLANK)

        _issue_row, applied = _conversation(create_user, project, task_template)
        assert "error" not in applied, applied

        # The second turn: the user asks for the fill, and the answer is the
        # OWNIT-132 kind — the model says the cards landed.
        filled = copilot_template.fill_empty_sections(
            create_user,
            project.workspace.slug,
            project,
            {
                "generation_id": applied["generation_id"],
                "text": "Billing owns invoices. Workers report usage.",
            },
        )
        assert "error" not in filled, filled

        # The evidence a single-sentence answer can be built from.
        assert "Requests" in filled["verified"]["blank_values"]
        assert "Requests" not in filled["filled"]
        assert any(item["heading"] == "Requests" for item in filled["partial"])
        assert "Requests" in filled["summary"] or "partly filled" in filled["summary"]

    def test_the_card_for_a_fill_that_must_fail_is_never_offered(self, project, create_user, task_template):
        from plane.utils.ai_copilot import _proposal_problem

        issue = _issue(project, description_html="<p>Billing owns invoices.</p>", user=create_user)
        reason = _proposal_problem(
            create_user,
            project.workspace.slug,
            "fill_empty_sections",
            {"project_id": str(project.id), "target_kind": "issue", "target_id": str(issue.id), "text": "src"},
        )
        assert reason
        assert "convert_to_template" in reason
