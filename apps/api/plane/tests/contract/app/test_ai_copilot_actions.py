# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""execute_action for work items.

The model often invents a state id for an optional field. Creating a work item
must fall back to the project default state instead of failing on a
hallucinated id.
"""

import uuid

import pytest

from plane.utils.ai_copilot import execute_action


@pytest.fixture
def action_project(workspace, create_user):
    from plane.db.models import Project, ProjectMember, State, StateGroup

    project = Project.objects.create(name="Ownit", identifier="OWNIT", workspace=workspace)
    ProjectMember.objects.create(workspace=workspace, project=project, member=create_user, role=20, is_active=True)
    backlog = State.objects.create(
        project=project, name="Backlog", group=StateGroup.BACKLOG.value, color="#000000", default=True
    )
    return workspace, project, backlog, create_user


@pytest.mark.contract
class TestCreateWorkItemAction:
    @pytest.mark.django_db
    def test_create_with_hallucinated_state_id_falls_back_to_default(self, action_project):
        """The model often invents a state id; creation must still succeed."""
        workspace, project, backlog, user = action_project

        result = execute_action(
            user,
            workspace.slug,
            "create_work_item",
            {
                "project_id": str(project.id),
                "name": "Environment Variables Encryption",
                "state_id": str(uuid.uuid4()),
            },
        )

        assert "error" not in result, result
        assert result["identifier"].startswith("OWNIT-")

        from plane.db.models import Issue

        issue = Issue.issue_objects.get(pk=result["id"])
        assert issue.state_id == backlog.id

    @pytest.mark.django_db
    def test_create_with_valid_state_id_uses_it(self, action_project):
        from plane.db.models import State, StateGroup

        workspace, project, backlog, user = action_project
        doing = State.objects.create(
            project=project, name="In Progress", group=StateGroup.STARTED.value, color="#111111"
        )

        result = execute_action(
            user,
            workspace.slug,
            "create_work_item",
            {"project_id": str(project.id), "name": "One", "state_id": str(doing.id)},
        )

        assert "error" not in result, result
        from plane.db.models import Issue

        issue = Issue.issue_objects.get(pk=result["id"])
        assert issue.state_id == doing.id

    @pytest.mark.django_db
    def test_create_without_state_id_uses_default(self, action_project):
        workspace, project, backlog, user = action_project

        result = execute_action(
            user,
            workspace.slug,
            "create_work_item",
            {"project_id": str(project.id), "name": "Two"},
        )

        assert "error" not in result, result
        assert result["identifier"].startswith("OWNIT-")

    @pytest.mark.django_db
    def test_create_in_unknown_project_is_refused(self, action_project):
        workspace, project, backlog, user = action_project

        result = execute_action(
            user, workspace.slug, "create_work_item", {"project_id": str(uuid.uuid4()), "name": "X"}
        )

        assert result["error"] == "Project not found or access denied"
