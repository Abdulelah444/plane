# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The copilot's analytics tools: accurate counts and trends from the database.

The model used to answer "how many open items?" by paging ``search_work_items``,
which is capped, so counts were wrong past a page. These tools run the
aggregates in the database, scoped to the acting user's membership, and return
chart-shaped data. The contract tests seed a known set of work items and assert
the aggregates match exactly — including a project larger than a page.
"""

import uuid
from datetime import timedelta

import pytest
from django.utils import timezone
from freezegun import freeze_time

from plane.db.models import (
    Cycle,
    CycleIssue,
    Estimate,
    EstimatePoint,
    Issue,
    Label,
    Module,
    ModuleIssue,
    Project,
    ProjectMember,
    State,
    User,
)
from plane.utils.ai_copilot import ALL_TOOLS, READ_TOOLS, run_read_tool


@pytest.fixture
def project(workspace, create_user):
    project = Project.objects.create(name="Cap", identifier="CAP", workspace=workspace)
    ProjectMember.objects.create(workspace=workspace, project=project, member=create_user, role=20, is_active=True)
    return project


@pytest.fixture
def states(project, create_user):
    """The default state groups as real states, so issues can be grouped."""
    return {
        group: State.objects.create(
            project=project,
            workspace=project.workspace,
            name=group.title(),
            group=group,
            sequence=idx,
            created_by=create_user,
        )
        for idx, group in enumerate(("backlog", "unstarted", "started", "completed", "cancelled"))
    }


def _issue(project, user, name, state=None, priority="none", assignees=None, labels=None, **kwargs):
    issue = Issue.objects.create(
        project=project,
        workspace=project.workspace,
        name=name,
        priority=priority,
        created_by=user,
        **kwargs,
    )
    if state is not None:
        issue.state = state
        issue.save()
    if assignees:
        from plane.db.models import IssueAssignee

        for assignee in assignees:
            IssueAssignee.objects.create(
                issue=issue,
                assignee=assignee,
                project=project,
                workspace=project.workspace,
                created_by=user,
                updated_by=user,
            )
    if labels:
        from plane.db.models import IssueLabel

        for label in labels:
            IssueLabel.objects.create(
                issue=issue,
                label=label,
                project=project,
                workspace=project.workspace,
                created_by=user,
                updated_by=user,
            )
    return issue


@pytest.mark.unit
class TestToolRegistry:
    def test_the_analytics_tools_are_registered(self):
        for tool in (
            "aggregate_work_items",
            "work_item_velocity",
            "cycle_burndown",
            "assignee_workload",
            "overdue_work_items",
            "work_item_trend",
        ):
            assert tool in ALL_TOOLS
            assert tool in READ_TOOLS


@pytest.mark.contract
class TestAggregateWorkItems:
    @pytest.mark.django_db
    def test_groups_by_state_group(self, workspace, project, create_user, states):
        _issue(project, create_user, "Open", state=states["started"])
        _issue(project, create_user, "Another", state=states["started"])
        _issue(project, create_user, "Done", state=states["completed"])

        result = run_read_tool(
            create_user,
            workspace.slug,
            "aggregate_work_items",
            {"project_id": str(project.id), "group_by": "state_group"},
        )
        assert "error" not in result, result
        by_name = {g["name"]: g["count"] for g in result["groups"]}
        assert by_name["started"] == 2
        assert by_name["completed"] == 1
        assert result["total"] == 3

    @pytest.mark.django_db
    def test_groups_by_assignee(self, workspace, project, create_user, states):
        alice = User.objects.create(email="alice@example.com", username=f"alice-{uuid.uuid4().hex[:6]}")
        bob = User.objects.create(email="bob@example.com", username=f"bob-{uuid.uuid4().hex[:6]}")
        _issue(project, create_user, "A", state=states["started"], assignees=[alice])
        _issue(project, create_user, "B", state=states["started"], assignees=[alice])
        _issue(project, create_user, "C", state=states["started"], assignees=[bob])

        result = run_read_tool(
            create_user,
            workspace.slug,
            "aggregate_work_items",
            {"project_id": str(project.id), "group_by": "assignee"},
        )
        assert "error" not in result, result
        by_name = {g["name"]: g["count"] for g in result["groups"]}
        assert by_name[alice.display_name] == 2
        assert by_name[bob.display_name] == 1

    @pytest.mark.django_db
    def test_groups_by_priority(self, workspace, project, create_user, states):
        _issue(project, create_user, "High", state=states["started"], priority="high")
        _issue(project, create_user, "High 2", state=states["started"], priority="high")
        _issue(project, create_user, "Low", state=states["started"], priority="low")

        result = run_read_tool(
            create_user,
            workspace.slug,
            "aggregate_work_items",
            {"project_id": str(project.id), "group_by": "priority"},
        )
        assert "error" not in result, result
        by_name = {g["name"]: g["count"] for g in result["groups"]}
        assert by_name["high"] == 2
        assert by_name["low"] == 1

    @pytest.mark.django_db
    def test_groups_by_label(self, workspace, project, create_user, states):
        bug = Label.objects.create(name="bug", project=project, workspace=project.workspace)
        feat = Label.objects.create(name="feature", project=project, workspace=project.workspace)
        _issue(project, create_user, "One", state=states["started"], labels=[bug])
        _issue(project, create_user, "Two", state=states["started"], labels=[bug, feat])

        result = run_read_tool(
            create_user,
            workspace.slug,
            "aggregate_work_items",
            {"project_id": str(project.id), "group_by": "label"},
        )
        assert "error" not in result, result
        by_name = {g["name"]: g["count"] for g in result["groups"]}
        assert by_name["bug"] == 2
        assert by_name["feature"] == 1

    @pytest.mark.django_db
    def test_groups_by_cycle(self, workspace, project, create_user, states):
        cycle = Cycle.objects.create(
            name="Sprint 1", project=project, workspace=project.workspace, owned_by=create_user
        )
        first = _issue(project, create_user, "One", state=states["started"])
        second = _issue(project, create_user, "Two", state=states["started"])
        CycleIssue.objects.create(cycle=cycle, issue=first, project=project, workspace=project.workspace)
        CycleIssue.objects.create(cycle=cycle, issue=second, project=project, workspace=project.workspace)
        _issue(project, create_user, "Outside", state=states["started"])

        result = run_read_tool(
            create_user,
            workspace.slug,
            "aggregate_work_items",
            {"project_id": str(project.id), "group_by": "cycle"},
        )
        assert "error" not in result, result
        by_name = {g["name"]: g["count"] for g in result["groups"]}
        assert by_name["Sprint 1"] == 2

    @pytest.mark.django_db
    def test_groups_by_module(self, workspace, project, create_user, states):
        module = Module.objects.create(name="API", project=project, workspace=project.workspace)
        first = _issue(project, create_user, "One", state=states["started"])
        second = _issue(project, create_user, "Two", state=states["started"])
        ModuleIssue.objects.create(module=module, issue=first, project=project, workspace=project.workspace)
        ModuleIssue.objects.create(module=module, issue=second, project=project, workspace=project.workspace)

        result = run_read_tool(
            create_user,
            workspace.slug,
            "aggregate_work_items",
            {"project_id": str(project.id), "group_by": "module"},
        )
        assert "error" not in result, result
        by_name = {g["name"]: g["count"] for g in result["groups"]}
        assert by_name["API"] == 2

    @pytest.mark.django_db
    def test_estimate_sum_metric(self, workspace, project, create_user, states):
        estimate = Estimate.objects.create(name="Points", project=project, workspace=project.workspace)
        small = EstimatePoint.objects.create(
            estimate=estimate, key=1, value="1", project=project, workspace=project.workspace
        )
        large = EstimatePoint.objects.create(
            estimate=estimate, key=5, value="5", project=project, workspace=project.workspace
        )
        _issue(project, create_user, "One", state=states["started"], estimate_point=small)
        _issue(project, create_user, "Two", state=states["started"], estimate_point=large)

        result = run_read_tool(
            create_user,
            workspace.slug,
            "aggregate_work_items",
            {"project_id": str(project.id), "group_by": "state_group", "metric": "estimate_sum"},
        )
        assert "error" not in result, result
        by_name = {g["name"]: g["count"] for g in result["groups"]}
        assert by_name["started"] == 6

    @pytest.mark.django_db
    def test_a_date_range_narrows_the_set(self, workspace, project, create_user, states):
        old = _issue(project, create_user, "Old", state=states["completed"])
        old.completed_at = timezone.now() - timedelta(days=60)
        old.save()
        recent = _issue(project, create_user, "Recent", state=states["completed"])
        recent.completed_at = timezone.now() - timedelta(days=1)
        recent.save()

        result = run_read_tool(
            create_user,
            workspace.slug,
            "aggregate_work_items",
            {
                "project_id": str(project.id),
                "group_by": "state_group",
                "date_field": "completed_at",
                "range": {"after": (timezone.now() - timedelta(days=30)).date().isoformat()},
            },
        )
        assert "error" not in result, result
        by_name = {g["name"]: g["count"] for g in result["groups"]}
        assert by_name["completed"] == 1

    @pytest.mark.django_db
    def test_a_time_series_buckets_by_interval(self, workspace, project, create_user, states):
        # "1 and 2 days ago" share a month only when today is past the 2nd, so
        # the clock is pinned mid-month: otherwise this fails on the 1st and 2nd.
        with freeze_time("2026-06-15T12:00:00Z"):
            for days_ago in (1, 2, 40):
                issue = _issue(project, create_user, f"Done {days_ago}", state=states["completed"])
                issue.completed_at = timezone.now() - timedelta(days=days_ago)
                issue.save()

            result = run_read_tool(
                create_user,
                workspace.slug,
                "aggregate_work_items",
                {
                    "project_id": str(project.id),
                    "group_by": "state_group",
                    "date_field": "completed_at",
                    "interval": "month",
                },
            )
        assert "error" not in result, result
        assert "series" in result
        # Two buckets: this month (1 and 2 days ago) and last month (40 days ago).
        assert len(result["series"]) == 2

    @pytest.mark.django_db
    def test_an_unknown_group_by_is_an_error(self, workspace, project, create_user):
        result = run_read_tool(
            create_user,
            workspace.slug,
            "aggregate_work_items",
            {"project_id": str(project.id), "group_by": "nonsense"},
        )
        assert "error" in result

    @pytest.mark.django_db
    def test_a_stranger_cannot_aggregate(self, workspace, project, create_user, states):
        _issue(project, create_user, "Secret", state=states["started"])
        stranger = User.objects.create(
            email="agg-stranger@example.com", username=f"agg-stranger-{uuid.uuid4().hex[:6]}"
        )
        result = run_read_tool(
            stranger,
            workspace.slug,
            "aggregate_work_items",
            {"project_id": str(project.id), "group_by": "state_group"},
        )
        assert "error" in result


@pytest.mark.contract
class TestPrebuiltAnalytics:
    @pytest.mark.django_db
    def test_velocity_counts_completed_per_cycle(self, workspace, project, create_user, states):
        cycle = Cycle.objects.create(
            name="Sprint 1", project=project, workspace=project.workspace, owned_by=create_user
        )
        done = _issue(project, create_user, "Done", state=states["completed"])
        open_ = _issue(project, create_user, "Open", state=states["started"])
        CycleIssue.objects.create(cycle=cycle, issue=done, project=project, workspace=project.workspace)
        CycleIssue.objects.create(cycle=cycle, issue=open_, project=project, workspace=project.workspace)

        result = run_read_tool(create_user, workspace.slug, "work_item_velocity", {"project_id": str(project.id)})
        assert "error" not in result, result
        by_name = {c["name"]: c["count"] for c in result["cycles"]}
        assert by_name["Sprint 1"] == 1

    @pytest.mark.django_db
    def test_burndown_reports_remaining(self, workspace, project, create_user, states):
        cycle = Cycle.objects.create(
            name="Sprint 1",
            project=project,
            workspace=project.workspace,
            owned_by=create_user,
            start_date=timezone.now() - timedelta(days=7),
            end_date=timezone.now() + timedelta(days=7),
        )
        done = _issue(project, create_user, "Done", state=states["completed"])
        open_ = _issue(project, create_user, "Open", state=states["started"])
        CycleIssue.objects.create(cycle=cycle, issue=done, project=project, workspace=project.workspace)
        CycleIssue.objects.create(cycle=cycle, issue=open_, project=project, workspace=project.workspace)

        result = run_read_tool(
            create_user,
            workspace.slug,
            "cycle_burndown",
            {"project_id": str(project.id), "cycle_id": str(cycle.id)},
        )
        assert "error" not in result, result
        assert result["total"] == 2
        assert result["completed"] == 1
        assert result["remaining"] == 1

    @pytest.mark.django_db
    def test_workload_counts_open_items_per_assignee(self, workspace, project, create_user, states):
        alice = User.objects.create(email="wl-alice@example.com", username=f"wl-alice-{uuid.uuid4().hex[:6]}")
        _issue(project, create_user, "A", state=states["started"], assignees=[alice])
        _issue(project, create_user, "B", state=states["started"], assignees=[alice])
        _issue(project, create_user, "Done", state=states["completed"], assignees=[alice])

        result = run_read_tool(create_user, workspace.slug, "assignee_workload", {"project_id": str(project.id)})
        assert "error" not in result, result
        by_name = {a["name"]: a["count"] for a in result["assignees"]}
        # The completed item is not "open", so it is not counted.
        assert by_name[alice.display_name] == 2

    @pytest.mark.django_db
    def test_overdue_counts_past_due_active_items(self, workspace, project, create_user, states):
        overdue = _issue(project, create_user, "Late", state=states["started"])
        overdue.target_date = timezone.now().date() - timedelta(days=3)
        overdue.save()
        on_time = _issue(project, create_user, "On time", state=states["started"])
        on_time.target_date = timezone.now().date() + timedelta(days=3)
        on_time.save()
        done = _issue(project, create_user, "Done late", state=states["completed"])
        done.target_date = timezone.now().date() - timedelta(days=3)
        done.save()

        result = run_read_tool(create_user, workspace.slug, "overdue_work_items", {"project_id": str(project.id)})
        assert "error" not in result, result
        # Only the active, past-due item counts; completed and future are excluded.
        assert result["total"] == 1

    @pytest.mark.django_db
    def test_trend_reports_created_and_completed(self, workspace, project, create_user, states):
        _issue(project, create_user, "Created", state=states["started"])
        done = _issue(project, create_user, "Done", state=states["completed"])
        done.completed_at = timezone.now()
        done.save()

        result = run_read_tool(
            create_user, workspace.slug, "work_item_trend", {"project_id": str(project.id), "interval": "day"}
        )
        assert "error" not in result, result
        assert result["points"]
        # The current bucket has at least one created and one completed.
        today = result["points"][-1]
        assert today["created"] >= 1
        assert today["completed"] >= 1


@pytest.mark.contract
class TestLargeProject:
    @pytest.mark.django_db
    def test_counts_are_correct_past_a_page(self, workspace, project, create_user, states):
        """A project larger than a page (500+ items) still aggregates exactly."""
        total = 520
        for i in range(total):
            state = states["completed"] if i % 2 == 0 else states["started"]
            _issue(project, create_user, f"Item {i}", state=state)

        result = run_read_tool(
            create_user,
            workspace.slug,
            "aggregate_work_items",
            {"project_id": str(project.id), "group_by": "state_group"},
        )
        assert "error" not in result, result
        by_name = {g["name"]: g["count"] for g in result["groups"]}
        assert by_name["completed"] == total // 2
        assert by_name["started"] == total - total // 2
        assert result["total"] == total
