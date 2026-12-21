# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The Copilot's project-settings tools: labels, states and estimate points.

Labels and states are project-admin only, matching the settings UI; estimate
points are admin-or-member, matching the estimate endpoints. Deletes live on the
red card, and deleting a non-empty state moves its work items to a target state
first — the same rule the UI enforces before it will let a state be removed.
"""

import uuid

import pytest

from plane.db.models import (
    Estimate,
    EstimatePoint,
    Issue,
    Label,
    Project,
    ProjectMember,
    State,
    User,
    WorkspaceMember,
)
from plane.utils.ai_copilot import (
    ALL_TOOLS,
    DESTRUCTIVE_TOOLS,
    MUTATING_TOOLS,
    execute_action,
    is_destructive,
)
from plane.utils.copilot_undo import apply_plan, build_plan, capture


@pytest.fixture
def project(workspace, create_user):
    project = Project.objects.create(name="Cap", identifier="CAP", workspace=workspace)
    ProjectMember.objects.create(workspace=workspace, project=project, member=create_user, role=20, is_active=True)
    return project


@pytest.fixture
def member(workspace):
    user = User.objects.create(email="settings-member@example.com", username=f"settings-member-{uuid.uuid4().hex[:6]}")
    WorkspaceMember.objects.create(workspace=workspace, member=user, role=15, is_active=True)
    return user


@pytest.fixture
def project_member(project, member):
    ProjectMember.objects.create(workspace=project.workspace, project=project, member=member, role=15, is_active=True)
    return member


@pytest.fixture
def stranger():
    return User.objects.create(
        email="settings-stranger@example.com", username=f"settings-stranger-{uuid.uuid4().hex[:6]}"
    )


def _label(project, name="bug", **kwargs):
    return Label.objects.create(name=name, project=project, workspace=project.workspace, **kwargs)


def _state(project, name="Todo", **kwargs):
    defaults = {"color": "#000000", "group": "unstarted"}
    defaults.update(kwargs)
    return State.objects.create(name=name, project=project, workspace=project.workspace, **defaults)


def _points_estimate(project, name="Story points"):
    return Estimate.objects.create(name=name, project=project, workspace=project.workspace, type="points")


@pytest.mark.unit
class TestToolRegistry:
    def test_label_and_state_writes_are_registered(self):
        for tool in ("create_label", "update_label", "create_state", "update_state", "create_estimate_point",
                     "update_estimate_point"):
            assert tool in MUTATING_TOOLS
            assert tool in ALL_TOOLS

    def test_label_and_state_deletes_are_destructive(self):
        for tool in ("delete_label", "delete_state"):
            assert tool in DESTRUCTIVE_TOOLS
            assert is_destructive(tool)


@pytest.mark.contract
class TestLabels:
    @pytest.mark.django_db
    def test_a_project_admin_creates_edits_and_deletes_a_label(self, workspace, project, create_user):
        created = execute_action(
            create_user,
            workspace.slug,
            "create_label",
            {"project_id": str(project.id), "name": "bug", "color": "#ff0000"},
        )
        assert "error" not in created, created
        label = Label.objects.get(pk=created["id"])
        assert (label.name, label.color) == ("bug", "#ff0000")

        updated = execute_action(
            create_user,
            workspace.slug,
            "update_label",
            {"project_id": str(project.id), "label_id": str(label.id), "name": "bugfix", "color": "#00ff00"},
        )
        assert "error" not in updated, updated
        label.refresh_from_db()
        assert (label.name, label.color) == ("bugfix", "#00ff00")

        deleted = execute_action(
            create_user, workspace.slug, "delete_label", {"project_id": str(project.id), "label_id": str(label.id)}
        )
        assert "error" not in deleted, deleted
        assert not Label.objects.filter(pk=label.id, deleted_at__isnull=True).exists()

    @pytest.mark.django_db
    def test_a_label_can_be_nested_under_a_parent(self, workspace, project, create_user):
        parent = _label(project, "area")
        created = execute_action(
            create_user,
            workspace.slug,
            "create_label",
            {"project_id": str(project.id), "name": "bug", "parent": str(parent.id)},
        )
        assert "error" not in created, created
        assert created["parent_id"] == str(parent.id)

    @pytest.mark.django_db
    def test_a_duplicate_label_name_is_refused(self, workspace, project, create_user):
        _label(project, "bug")
        result = execute_action(
            create_user, workspace.slug, "create_label", {"project_id": str(project.id), "name": "bug"}
        )
        assert "error" in result

    @pytest.mark.django_db
    def test_a_member_cannot_manage_labels(self, workspace, project, project_member):
        label = _label(project, "bug")
        for tool, args in (
            ("create_label", {"project_id": str(project.id), "name": "new"}),
            ("update_label", {"project_id": str(project.id), "label_id": str(label.id), "name": "renamed"}),
            ("delete_label", {"project_id": str(project.id), "label_id": str(label.id)}),
        ):
            result = execute_action(project_member, workspace.slug, tool, args)
            assert "error" in result, f"{tool} should be refused for a project member"

    @pytest.mark.django_db
    def test_the_goal_flow_create_a_label_and_tag_an_issue(self, workspace, project, create_user):
        issue = Issue.objects.create(project=project, workspace=project.workspace, name="Login crashes")
        created = execute_action(
            create_user, workspace.slug, "create_label", {"project_id": str(project.id), "name": "bug"}
        )
        assert "error" not in created, created

        updated = execute_action(
            create_user,
            workspace.slug,
            "update_work_item",
            {"project_id": str(project.id), "identifier": str(issue.id), "label_ids": ["bug"]},
        )
        assert "error" not in updated, updated
        assert [lbl.name for lbl in issue.labels.all()] == ["bug"]


@pytest.mark.contract
class TestStates:
    @pytest.mark.django_db
    def test_a_project_admin_creates_edits_and_deletes_a_state(self, workspace, project, create_user):
        created = execute_action(
            create_user,
            workspace.slug,
            "create_state",
            {"project_id": str(project.id), "name": "In Review", "group": "started", "color": "#ffaa00", "order": 2},
        )
        assert "error" not in created, created
        state = State.objects.get(pk=created["id"])
        assert (state.name, state.group, state.color) == ("In Review", "started", "#ffaa00")

        updated = execute_action(
            create_user,
            workspace.slug,
            "update_state",
            {"project_id": str(project.id), "state_id": str(state.id), "name": "Review", "group": "completed"},
        )
        assert "error" not in updated, updated
        state.refresh_from_db()
        assert (state.name, state.group) == ("Review", "completed")

        deleted = execute_action(
            create_user, workspace.slug, "delete_state", {"project_id": str(project.id), "state_id": str(state.id)}
        )
        assert "error" not in deleted, deleted
        assert not State.objects.filter(pk=state.id, deleted_at__isnull=True).exists()

    @pytest.mark.django_db
    def test_a_triage_state_cannot_be_created(self, workspace, project, create_user):
        result = execute_action(
            create_user,
            workspace.slug,
            "create_state",
            {"project_id": str(project.id), "name": "Triage", "group": "triage"},
        )
        assert "error" in result

    @pytest.mark.django_db
    def test_the_default_state_cannot_be_deleted(self, workspace, project, create_user):
        state = _state(project, "Default", default=True)
        result = execute_action(
            create_user, workspace.slug, "delete_state", {"project_id": str(project.id), "state_id": str(state.id)}
        )
        assert "error" in result
        assert State.objects.filter(pk=state.id, deleted_at__isnull=True).exists()

    @pytest.mark.django_db
    def test_a_non_empty_state_requires_a_move_target(self, workspace, project, create_user):
        state = _state(project, "Doing")
        Issue.objects.create(project=project, workspace=project.workspace, name="One", state=state)

        refused = execute_action(
            create_user, workspace.slug, "delete_state", {"project_id": str(project.id), "state_id": str(state.id)}
        )
        assert "error" in refused
        assert State.objects.filter(pk=state.id, deleted_at__isnull=True).exists()

    @pytest.mark.django_db
    def test_deleting_a_state_moves_its_work_items_first(self, workspace, project, create_user):
        doing = _state(project, "Doing")
        done = _state(project, "Done", group="completed")
        issue = Issue.objects.create(project=project, workspace=project.workspace, name="One", state=doing)

        result = execute_action(
            create_user,
            workspace.slug,
            "delete_state",
            {"project_id": str(project.id), "state_id": str(doing.id), "move_to_state_id": str(done.id)},
        )
        assert "error" not in result, result
        assert result["moved_work_items"] == 1
        issue.refresh_from_db()
        assert issue.state_id == done.id
        assert not State.objects.filter(pk=doing.id, deleted_at__isnull=True).exists()

    @pytest.mark.django_db
    def test_a_member_cannot_manage_states(self, workspace, project, project_member):
        state = _state(project, "Doing")
        for tool, args in (
            ("create_state", {"project_id": str(project.id), "name": "New"}),
            ("update_state", {"project_id": str(project.id), "state_id": str(state.id), "name": "Renamed"}),
            ("delete_state", {"project_id": str(project.id), "state_id": str(state.id)}),
        ):
            result = execute_action(project_member, workspace.slug, tool, args)
            assert "error" in result, f"{tool} should be refused for a project member"


@pytest.mark.contract
class TestEstimatePoints:
    @pytest.mark.django_db
    def test_an_admin_adds_and_edits_a_point(self, workspace, project, create_user):
        estimate = _points_estimate(project)

        created = execute_action(
            create_user,
            workspace.slug,
            "create_estimate_point",
            {"project_id": str(project.id), "estimate_id": str(estimate.id), "key": 1, "value": "2"},
        )
        assert "error" not in created, created
        point = EstimatePoint.objects.get(pk=created["id"])
        assert (point.key, point.value) == (1, "2")

        updated = execute_action(
            create_user,
            workspace.slug,
            "update_estimate_point",
            {"project_id": str(project.id), "estimate_id": str(estimate.id), "estimate_point_id": str(point.id),
             "value": "3"},
        )
        assert "error" not in updated, updated
        point.refresh_from_db()
        assert point.value == "3"

    @pytest.mark.django_db
    def test_a_member_can_add_a_point(self, workspace, project, project_member):
        estimate = _points_estimate(project)
        result = execute_action(
            project_member,
            workspace.slug,
            "create_estimate_point",
            {"project_id": str(project.id), "estimate_id": str(estimate.id), "key": 1, "value": "2"},
        )
        assert "error" not in result, result

    @pytest.mark.django_db
    def test_a_non_numeric_point_value_is_refused(self, workspace, project, create_user):
        estimate = _points_estimate(project)
        result = execute_action(
            create_user,
            workspace.slug,
            "create_estimate_point",
            {"project_id": str(project.id), "estimate_id": str(estimate.id), "key": 1, "value": "large"},
        )
        assert "error" in result


@pytest.mark.contract
class TestUndo:
    @pytest.mark.django_db
    def test_create_label_can_be_undone(self, workspace, project, create_user):
        args = {"project_id": str(project.id), "name": "bug"}
        before = capture(create_user, workspace.slug, "create_label", args)
        created = execute_action(create_user, workspace.slug, "create_label", args)
        plan = build_plan("create_label", args, before, created)
        result = apply_plan(create_user, workspace.slug, plan)
        assert "error" not in result, result
        assert not Label.objects.filter(pk=created["id"], deleted_at__isnull=True).exists()

    @pytest.mark.django_db
    def test_update_label_can_be_undone(self, workspace, project, create_user):
        label = _label(project, "bug", color="#000000")
        args = {"project_id": str(project.id), "label_id": str(label.id), "name": "bugfix", "color": "#ffffff"}
        before = capture(create_user, workspace.slug, "update_label", args)
        assert before["items"][0]["fields"]["name"] == "bug"
        updated = execute_action(create_user, workspace.slug, "update_label", args)
        assert "error" not in updated, updated
        label.refresh_from_db()
        assert label.name == "bugfix"
        plan = build_plan("update_label", args, before, updated)
        result = apply_plan(create_user, workspace.slug, plan)
        assert "error" not in result, result
        label.refresh_from_db()
        assert label.name == "bug"
        assert label.color == "#000000"

    @pytest.mark.django_db
    def test_delete_label_can_be_undone(self, workspace, project, create_user):
        label = _label(project, "bug")
        args = {"project_id": str(project.id), "label_id": str(label.id)}
        before = capture(create_user, workspace.slug, "delete_label", args)
        done = execute_action(create_user, workspace.slug, "delete_label", args)
        assert "error" not in done, done
        plan = build_plan("delete_label", args, before, done)
        result = apply_plan(create_user, workspace.slug, plan)
        assert "error" not in result, result
        assert Label.objects.filter(pk=label.id, deleted_at__isnull=True).exists()

    @pytest.mark.django_db
    def test_delete_state_can_be_undone(self, workspace, project, create_user):
        doing = _state(project, "Doing")
        done = _state(project, "Done", group="completed")
        issue = Issue.objects.create(project=project, workspace=project.workspace, name="One", state=doing)
        args = {
            "project_id": str(project.id),
            "state_id": str(doing.id),
            "move_to_state_id": str(done.id),
        }
        before = capture(create_user, workspace.slug, "delete_state", args)
        executed = execute_action(create_user, workspace.slug, "delete_state", args)
        assert "error" not in executed, executed
        plan = build_plan("delete_state", args, before, executed)
        result = apply_plan(create_user, workspace.slug, plan)
        assert "error" not in result, result
        assert State.objects.filter(pk=doing.id, deleted_at__isnull=True).exists()
        issue.refresh_from_db()
        assert issue.state_id == doing.id
