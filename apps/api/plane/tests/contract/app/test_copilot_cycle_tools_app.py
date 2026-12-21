# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The copilot's cycle tools.

Cycles are the Copilot's planning and reporting surface over a time-boxed sprint:
create/update, add and remove work items, transfer unfinished work, archive and
restore, and read a cycle's progress. Every write resolves against the acting
user's project membership, exactly as the cycle endpoints do.
"""

import uuid
from datetime import timedelta

import pytest
from django.utils import timezone

from plane.db.models import Cycle, CycleIssue, Issue, Project, ProjectMember, User
from plane.utils.ai_copilot import (
    ALL_TOOLS,
    DESTRUCTIVE_TOOLS,
    MUTATING_TOOLS,
    READ_TOOLS,
    execute_action,
    run_read_tool,
)


@pytest.fixture
def project(workspace, create_user):
    project = Project.objects.create(name="Cap", identifier="CAP", workspace=workspace)
    ProjectMember.objects.create(workspace=workspace, project=project, member=create_user, role=20, is_active=True)
    return project


@pytest.fixture
def member(workspace):
    user = User.objects.create(email="cycle-member@example.com", username=f"cycle-member-{uuid.uuid4().hex[:6]}")
    from plane.db.models import WorkspaceMember

    WorkspaceMember.objects.create(workspace=workspace, member=user, role=15, is_active=True)
    return user


@pytest.fixture
def stranger():
    return User.objects.create(email="cycle-stranger@example.com", username=f"cycle-stranger-{uuid.uuid4().hex[:6]}")


def _cycle(project, user, name="Sprint 1", **kwargs):
    return Cycle.objects.create(
        name=name,
        project=project,
        workspace=project.workspace,
        owned_by=user,
        **kwargs,
    )


def _issue(project, user, name="Task"):
    return Issue.objects.create(project=project, workspace=project.workspace, name=name, created_by=user)


def _upcoming_dates():
    """Upcoming dated cycle kwargs: timezone-aware datetimes (for model create)."""
    return {
        "start_date": timezone.now() + timedelta(days=1),
        "end_date": timezone.now() + timedelta(days=7),
    }


def _past_dates():
    """Completed dated cycle kwargs (for model create)."""
    return {
        "start_date": timezone.now() - timedelta(days=14),
        "end_date": timezone.now() - timedelta(days=7),
    }


def _iso_dates(dates):
    """The same date window as ``YYYY-MM-DD`` strings, for write-tool args."""
    return {key: value.date().isoformat() for key, value in dates.items()}


@pytest.mark.unit
class TestToolRegistry:
    def test_cycle_writes_are_mutating(self):
        for tool in (
            "create_cycle",
            "update_cycle",
            "add_work_items_to_cycle",
            "remove_work_items_from_cycle",
            "transfer_unfinished_work",
            "restore_cycle",
        ):
            assert tool in MUTATING_TOOLS
            assert tool in ALL_TOOLS

    def test_archive_is_destructive(self):
        assert "archive_cycle" in DESTRUCTIVE_TOOLS
        assert "archive_cycle" not in MUTATING_TOOLS

    def test_progress_is_a_read_tool(self):
        assert "get_cycle_progress" in READ_TOOLS


@pytest.mark.contract
class TestCreateCycle:
    @pytest.mark.django_db
    def test_creates_a_draft_cycle(self, workspace, project, create_user):
        result = execute_action(
            create_user, workspace.slug, "create_cycle", {"project_id": str(project.id), "name": "Sprint 12"}
        )
        assert "error" not in result, result
        cycle = Cycle.objects.get(pk=result["id"])
        assert cycle.name == "Sprint 12"
        assert cycle.owned_by_id == create_user.id

    @pytest.mark.django_db
    def test_creates_a_dated_cycle(self, workspace, project, create_user):
        result = execute_action(
            create_user,
            workspace.slug,
            "create_cycle",
            {"project_id": str(project.id), "name": "Sprint 13", **_iso_dates(_upcoming_dates())},
        )
        assert "error" not in result, result
        cycle = Cycle.objects.get(pk=result["id"])
        assert cycle.start_date is not None
        assert cycle.end_date is not None

    @pytest.mark.django_db
    def test_refuses_a_name(self, workspace, project, create_user):
        result = execute_action(create_user, workspace.slug, "create_cycle", {"project_id": str(project.id)})
        assert "error" in result

    @pytest.mark.django_db
    def test_refuses_only_one_date(self, workspace, project, create_user):
        result = execute_action(
            create_user,
            workspace.slug,
            "create_cycle",
            {"project_id": str(project.id), "name": "Sprint 14", "start_date": "2026-01-01"},
        )
        assert "error" in result

    @pytest.mark.django_db
    def test_a_stranger_cannot_create(self, workspace, stranger):
        result = execute_action(stranger, workspace.slug, "create_cycle", {"project_id": str(uuid.uuid4()), "name": "X"})
        assert "error" in result


@pytest.mark.contract
class TestUpdateCycle:
    @pytest.mark.django_db
    def test_updates_name_and_description(self, workspace, project, create_user):
        cycle = _cycle(project, create_user)
        result = execute_action(
            create_user,
            workspace.slug,
            "update_cycle",
            {"project_id": str(project.id), "cycle_id": str(cycle.id), "name": "Sprint v2", "description": "scope"},
        )
        assert "error" not in result, result
        cycle.refresh_from_db()
        assert cycle.name == "Sprint v2"
        assert cycle.description == "scope"

    @pytest.mark.django_db
    def test_updates_dates(self, workspace, project, create_user):
        cycle = _cycle(project, create_user)
        result = execute_action(
            create_user,
            workspace.slug,
            "update_cycle",
            {"project_id": str(project.id), "cycle_id": str(cycle.id), **_iso_dates(_upcoming_dates())},
        )
        assert "error" not in result, result
        cycle.refresh_from_db()
        assert cycle.start_date is not None
        assert cycle.end_date is not None

    @pytest.mark.django_db
    def test_refuses_nothing_to_update(self, workspace, project, create_user):
        cycle = _cycle(project, create_user)
        result = execute_action(
            create_user, workspace.slug, "update_cycle", {"project_id": str(project.id), "cycle_id": str(cycle.id)}
        )
        assert "error" in result

    @pytest.mark.django_db
    def test_a_completed_cycle_is_read_only(self, workspace, project, create_user):
        cycle = _cycle(project, create_user, **_past_dates())
        result = execute_action(
            create_user,
            workspace.slug,
            "update_cycle",
            {"project_id": str(project.id), "cycle_id": str(cycle.id), "name": "Renamed"},
        )
        assert "error" in result


@pytest.mark.contract
class TestArchiveRestore:
    @pytest.mark.django_db
    def test_a_completed_cycle_can_be_archived_and_restored(self, workspace, project, create_user):
        cycle = _cycle(project, create_user, **_past_dates())
        archived = execute_action(
            create_user, workspace.slug, "archive_cycle", {"project_id": str(project.id), "cycle_id": str(cycle.id)}
        )
        assert "error" not in archived, archived
        cycle.refresh_from_db()
        assert cycle.archived_at is not None

        restored = execute_action(
            create_user, workspace.slug, "restore_cycle", {"project_id": str(project.id), "cycle_id": str(cycle.id)}
        )
        assert "error" not in restored, restored
        cycle.refresh_from_db()
        assert cycle.archived_at is None

    @pytest.mark.django_db
    def test_an_upcoming_cycle_cannot_be_archived(self, workspace, project, create_user):
        cycle = _cycle(project, create_user, **_upcoming_dates())
        result = execute_action(
            create_user, workspace.slug, "archive_cycle", {"project_id": str(project.id), "cycle_id": str(cycle.id)}
        )
        assert "error" in result

    @pytest.mark.django_db
    def test_a_missing_cycle_is_not_found(self, workspace, create_user):
        result = execute_action(
            create_user, workspace.slug, "archive_cycle", {"project_id": str(uuid.uuid4()), "cycle_id": str(uuid.uuid4())}
        )
        assert "error" in result


@pytest.mark.contract
class TestCycleIssueMembership:
    @pytest.mark.django_db
    def test_work_items_can_be_added_and_removed(self, workspace, project, create_user):
        cycle = _cycle(project, create_user)
        issue = _issue(project, create_user)
        added = execute_action(
            create_user,
            workspace.slug,
            "add_work_items_to_cycle",
            {"project_id": str(project.id), "cycle_id": str(cycle.id), "identifiers": [str(issue.id)]},
        )
        assert "error" not in added, added
        assert added["added"] == 1
        assert CycleIssue.objects.filter(cycle=cycle, issue=issue, deleted_at__isnull=True).exists()

        removed = execute_action(
            create_user,
            workspace.slug,
            "remove_work_items_from_cycle",
            {"project_id": str(project.id), "cycle_id": str(cycle.id), "identifiers": [str(issue.id)]},
        )
        assert "error" not in removed, removed
        assert not CycleIssue.objects.filter(cycle=cycle, issue=issue, deleted_at__isnull=True).exists()

    @pytest.mark.django_db
    def test_scope_targets_all_items_in_a_state(self, workspace, project, create_user):
        from plane.db.models import State

        cycle = _cycle(project, create_user)
        done = State.objects.create(
            project=project, workspace=project.workspace, name="In Progress", group="started", sequence=20
        )
        first = _issue(project, create_user, "One")
        second = _issue(project, create_user, "Two")
        first.state = done
        first.save()
        second.state = done
        second.save()
        result = execute_action(
            create_user,
            workspace.slug,
            "add_work_items_to_cycle",
            {"project_id": str(project.id), "cycle_id": str(cycle.id), "scope": {"state_ids": [str(done.id)]}},
        )
        assert "error" not in result, result
        assert result["added"] == 2


@pytest.mark.contract
class TestTransferUnfinishedWork:
    @pytest.mark.django_db
    def test_transfers_unfinished_work(self, workspace, project, create_user, mock_celery):
        from plane.db.models import State

        cycle = _cycle(project, create_user, **_past_dates())
        target = _cycle(project, create_user, "Sprint 2", **_upcoming_dates())
        unfinished = State.objects.create(
            project=project, workspace=project.workspace, name="In Progress", group="started", sequence=20
        )
        issue = _issue(project, create_user)
        issue.state = unfinished
        issue.save()
        CycleIssue.objects.create(
            cycle=cycle, issue=issue, project=project, workspace=project.workspace, created_by=create_user
        )
        result = execute_action(
            create_user,
            workspace.slug,
            "transfer_unfinished_work",
            {"project_id": str(project.id), "cycle_id": str(cycle.id), "new_cycle_id": str(target.id)},
        )
        assert "error" not in result, result
        cycle.refresh_from_db()
        assert CycleIssue.objects.filter(cycle=target, issue=issue, deleted_at__isnull=True).exists()
        assert not CycleIssue.objects.filter(cycle=cycle, issue=issue, deleted_at__isnull=True).exists()
        assert cycle.progress_snapshot


@pytest.mark.contract
class TestGetCycleProgress:
    @pytest.mark.django_db
    def test_reads_state_group_counts(self, workspace, project, create_user):
        from plane.db.models import State

        cycle = _cycle(project, create_user)
        started = State.objects.create(
            project=project, workspace=project.workspace, name="In Progress", group="started", sequence=20
        )
        done = State.objects.create(
            project=project, workspace=project.workspace, name="Done", group="completed", sequence=30
        )
        todo = _issue(project, create_user, "Open")
        todo.state = started
        todo.save()
        done_issue = _issue(project, create_user, "Done")
        done_issue.state = done
        done_issue.save()
        CycleIssue.objects.create(
            cycle=cycle, issue=todo, project=project, workspace=project.workspace, created_by=create_user
        )
        CycleIssue.objects.create(
            cycle=cycle, issue=done_issue, project=project, workspace=project.workspace, created_by=create_user
        )

        result = run_read_tool(
            create_user,
            workspace.slug,
            "get_cycle_progress",
            {"project_id": str(project.id), "cycle_id": str(cycle.id)},
        )
        assert "error" not in result, result
        assert result["counts"]["total"] == 2
        assert result["counts"]["completed"] == 1
        assert result["counts"]["started"] == 1

    @pytest.mark.django_db
    def test_a_missing_cycle_is_not_found(self, workspace, create_user):
        result = run_read_tool(
            create_user, workspace.slug, "get_cycle_progress", {"project_id": str(uuid.uuid4()), "cycle_id": str(uuid.uuid4())}
        )
        assert "error" in result


@pytest.mark.contract
class TestCycleEntityReads:
    @pytest.mark.django_db
    def test_list_and_get_by_entity(self, workspace, project, create_user):
        _cycle(project, create_user, "Alpha", **_upcoming_dates())
        _cycle(project, create_user, "Beta")

        listed = run_read_tool(
            create_user, workspace.slug, "list", {"entity": "cycle", "filters": {"project_id": str(project.id)}}
        )
        assert "error" not in listed, listed
        names = {row["name"] for row in listed["cycles"]}
        assert "Alpha" in names
        assert "Beta" in names

        got = run_read_tool(
            create_user, workspace.slug, "get", {"entity": "cycle", "id": "Alpha", "project_id": str(project.id)}
        )
        assert "error" not in got, got
        assert got["name"] == "Alpha"

    @pytest.mark.django_db
    def test_list_filters_by_status(self, workspace, project, create_user):
        _cycle(project, create_user, "Upcoming", **_upcoming_dates())
        _cycle(project, create_user, "Past", **_past_dates())

        upcoming = run_read_tool(
            create_user,
            workspace.slug,
            "list",
            {"entity": "cycle", "filters": {"project_id": str(project.id), "status": "upcoming"}},
        )
        names = {row["name"] for row in upcoming["cycles"]}
        assert "Upcoming" in names
        assert "Past" not in names