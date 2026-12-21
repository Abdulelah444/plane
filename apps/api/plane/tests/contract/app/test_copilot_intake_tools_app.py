# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The copilot's intake triage tools.

An intake item is a submission to a project's inbox awaiting triage. These tools
let the Copilot accept a submission (optionally filing it under a priority,
labels, assignees, module or cycle), decline it with a reason, snooze it, or
mark it as a duplicate of an existing work item, plus read the inbox through the
``intake_item`` entity.
"""

import uuid

import pytest

from plane.db.models import (
    Cycle,
    Intake,
    IntakeIssue,
    Issue,
    IssueComment,
    Module,
    Project,
    ProjectMember,
    State,
)
from plane.utils.ai_copilot import (
    ALL_TOOLS,
    MUTATING_TOOLS,
    execute_action,
    run_read_tool,
)


@pytest.fixture
def project(workspace, create_user):
    project = Project.objects.create(name="Cap", identifier="CAP", workspace=workspace)
    ProjectMember.objects.create(workspace=workspace, project=project, member=create_user, role=20, is_active=True)
    return project


@pytest.fixture
def intake_issue(project, create_user):
    intake = Intake.objects.create(name="Intake", project=project, workspace=project.workspace, is_default=True)
    issue = Issue.objects.create(
        name="Incoming bug", project=project, workspace=project.workspace, created_by=create_user
    )
    return IntakeIssue.objects.create(
        intake=intake, issue=issue, project=project, workspace=project.workspace, created_by=create_user
    )


@pytest.fixture
def triage_state(project):
    return State.objects.create(
        name="Triage", group="triage", project=project, workspace=project.workspace, sequence=1, default=False
    )


@pytest.fixture
def default_state(project):
    return State.objects.create(
        name="Backlog", group="backlog", project=project, workspace=project.workspace, sequence=2, default=True
    )


def _triage_issue(intake_issue, triage_state):
    intake_issue.issue.state = triage_state
    intake_issue.issue.save()
    return intake_issue


@pytest.mark.unit
class TestToolRegistry:
    def test_intake_writes_are_mutating(self):
        for tool in (
            "accept_intake_item",
            "decline_intake_item",
            "snooze_intake_item",
            "mark_intake_duplicate",
        ):
            assert tool in MUTATING_TOOLS
            assert tool in ALL_TOOLS


@pytest.mark.contract
class TestAcceptIntakeItem:
    @pytest.mark.django_db
    def test_accepts_and_moves_out_of_triage(
        self, workspace, project, create_user, intake_issue, triage_state, default_state
    ):
        _triage_issue(intake_issue, triage_state)
        result = execute_action(
            create_user,
            workspace.slug,
            "accept_intake_item",
            {"project_id": str(project.id), "intake_item_id": str(intake_issue.id)},
        )
        assert "error" not in result, result
        intake_issue.refresh_from_db()
        intake_issue.issue.refresh_from_db()
        assert intake_issue.status == 1  # ACCEPTED
        assert intake_issue.issue.state_id == default_state.id

    @pytest.mark.django_db
    def test_sets_priority_labels_assignee_module_and_cycle(
        self, workspace, project, create_user, intake_issue, triage_state, default_state
    ):
        _triage_issue(intake_issue, triage_state)
        from plane.db.models import CycleIssue, Label, ModuleIssue

        label = Label.objects.create(name="urgent", project=project, workspace=project.workspace)
        module = Module.objects.create(name="API", project=project, workspace=project.workspace)
        cycle = Cycle.objects.create(
            name="Sprint 1", project=project, workspace=project.workspace, owned_by=create_user
        )

        result = execute_action(
            create_user,
            workspace.slug,
            "accept_intake_item",
            {
                "project_id": str(project.id),
                "intake_item_id": str(intake_issue.id),
                "priority": "high",
                "label_ids": [str(label.id)],
                "assignee_ids": [str(create_user.id)],
                "module_id": str(module.id),
                "cycle_id": str(cycle.id),
            },
        )
        assert "error" not in result, result
        intake_issue.issue.refresh_from_db()
        assert intake_issue.issue.priority == "high"
        assert intake_issue.issue.labels.filter(id=label.id).exists()
        assert intake_issue.issue.assignees.filter(id=create_user.id).exists()
        assert ModuleIssue.objects.filter(issue=intake_issue.issue, module=module, deleted_at__isnull=True).exists()
        assert CycleIssue.objects.filter(issue=intake_issue.issue, cycle=cycle, deleted_at__isnull=True).exists()

    @pytest.mark.django_db
    def test_refuses_an_already_accepted_item(self, workspace, project, create_user, intake_issue):
        intake_issue.status = 1
        intake_issue.save()
        result = execute_action(
            create_user,
            workspace.slug,
            "accept_intake_item",
            {"project_id": str(project.id), "intake_item_id": str(intake_issue.id)},
        )
        assert "error" in result

    @pytest.mark.django_db
    def test_a_stranger_cannot_accept(self, workspace, project, intake_issue):
        from plane.db.models import User

        stranger = User.objects.create(
            email="intake-stranger@example.com", username=f"intake-stranger-{uuid.uuid4().hex[:6]}"
        )
        result = execute_action(
            stranger,
            workspace.slug,
            "accept_intake_item",
            {"project_id": str(project.id), "intake_item_id": str(intake_issue.id)},
        )
        assert "error" in result


@pytest.mark.contract
class TestDeclineIntakeItem:
    @pytest.mark.django_db
    def test_declines_and_leaves_a_comment(self, workspace, project, create_user, intake_issue):
        result = execute_action(
            create_user,
            workspace.slug,
            "decline_intake_item",
            {"project_id": str(project.id), "intake_item_id": str(intake_issue.id), "comment": "Not in scope"},
        )
        assert "error" not in result, result
        intake_issue.refresh_from_db()
        assert intake_issue.status == -1  # REJECTED / DECLINED
        assert IssueComment.objects.filter(
            issue=intake_issue.issue, comment_stripped__icontains="Not in scope"
        ).exists()

    @pytest.mark.django_db
    def test_requires_a_reason(self, workspace, project, create_user, intake_issue):
        result = execute_action(
            create_user,
            workspace.slug,
            "decline_intake_item",
            {"project_id": str(project.id), "intake_item_id": str(intake_issue.id)},
        )
        assert "error" in result


@pytest.mark.contract
class TestSnoozeIntakeItem:
    @pytest.mark.django_db
    def test_snoozes_until_a_date(self, workspace, project, create_user, intake_issue):
        result = execute_action(
            create_user,
            workspace.slug,
            "snooze_intake_item",
            {"project_id": str(project.id), "intake_item_id": str(intake_issue.id), "until": "2026-01-15"},
        )
        assert "error" not in result, result
        intake_issue.refresh_from_db()
        assert intake_issue.status == 0  # SNOOZED
        assert intake_issue.snoozed_till is not None

    @pytest.mark.django_db
    def test_requires_a_date(self, workspace, project, create_user, intake_issue):
        result = execute_action(
            create_user,
            workspace.slug,
            "snooze_intake_item",
            {"project_id": str(project.id), "intake_item_id": str(intake_issue.id)},
        )
        assert "error" in result


@pytest.mark.contract
class TestMarkIntakeDuplicate:
    @pytest.mark.django_db
    def test_marks_as_a_duplicate(self, workspace, project, create_user, intake_issue):
        original = Issue.objects.create(
            name="Original", project=project, workspace=project.workspace, created_by=create_user
        )
        result = execute_action(
            create_user,
            workspace.slug,
            "mark_intake_duplicate",
            {"project_id": str(project.id), "intake_item_id": str(intake_issue.id), "duplicate_of": str(original.id)},
        )
        assert "error" not in result, result
        intake_issue.refresh_from_db()
        assert intake_issue.status == 2  # DUPLICATE
        assert intake_issue.duplicate_to_id == original.id

    @pytest.mark.django_db
    def test_refuses_a_missing_target(self, workspace, project, create_user, intake_issue):
        result = execute_action(
            create_user,
            workspace.slug,
            "mark_intake_duplicate",
            {"project_id": str(project.id), "intake_item_id": str(intake_issue.id), "duplicate_of": str(uuid.uuid4())},
        )
        assert "error" in result

    @pytest.mark.django_db
    def test_refuses_itself_as_the_original(self, workspace, project, create_user, intake_issue):
        result = execute_action(
            create_user,
            workspace.slug,
            "mark_intake_duplicate",
            {
                "project_id": str(project.id),
                "intake_item_id": str(intake_issue.id),
                "duplicate_of": str(intake_issue.issue_id),
            },
        )
        assert "error" in result


@pytest.mark.contract
class TestIntakeEntityReads:
    @pytest.mark.django_db
    def test_list_and_get_by_entity(self, workspace, project, create_user, intake_issue):
        listed = run_read_tool(
            create_user, workspace.slug, "list", {"entity": "intake_item", "filters": {"project_id": str(project.id)}}
        )
        assert "error" not in listed, listed
        assert listed["intake_items"][0]["status"] == "pending"
        assert listed["intake_items"][0]["issue_name"] == "Incoming bug"

        got = run_read_tool(
            create_user,
            workspace.slug,
            "get",
            {"entity": "intake_item", "id": str(intake_issue.id), "project_id": str(project.id)},
        )
        assert "error" not in got, got
        assert got["id"] == str(intake_issue.id)
        assert got["issue_name"] == "Incoming bug"

    @pytest.mark.django_db
    def test_get_by_work_item_identifier(self, workspace, project, create_user, intake_issue):
        identifier = f"{project.identifier}-{intake_issue.issue.sequence_id}"
        got = run_read_tool(
            create_user,
            workspace.slug,
            "get",
            {"entity": "intake_item", "id": identifier, "project_id": str(project.id)},
        )
        assert "error" not in got, got
        assert got["id"] == str(intake_issue.id)

    @pytest.mark.django_db
    def test_list_filters_by_status(self, workspace, project, create_user, intake_issue):
        intake_issue.status = 1
        intake_issue.save()
        pending = run_read_tool(
            create_user,
            workspace.slug,
            "list",
            {"entity": "intake_item", "filters": {"project_id": str(project.id), "status": "pending"}},
        )
        assert pending["intake_items"] == []
        accepted = run_read_tool(
            create_user,
            workspace.slug,
            "list",
            {"entity": "intake_item", "filters": {"project_id": str(project.id), "status": "accepted"}},
        )
        assert [row["id"] for row in accepted["intake_items"]] == [str(intake_issue.id)]
