# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Undo for copilot changes, end to end.

Exercises the four guarantees the undo endpoint promises: an update is restored
to its before values, a create is archived, a bulk update reverses as one unit,
and a field changed after the copilot's edit is reported as a conflict (and can
still be undone with ``force``).
"""

import pytest
from django.urls import reverse
from django.utils import timezone
from rest_framework import status

from plane.db.models import CopilotProposal, CopilotSession, Issue, Project, ProjectMember
from plane.utils import ai_copilot
from plane.utils.copilot_undo import diff_snapshots


@pytest.fixture
def project(workspace, create_user):
    project = Project.objects.create(name="Cap", identifier="CAP", workspace=workspace)
    ProjectMember.objects.create(workspace=workspace, project=project, member=create_user, role=20, is_active=True)
    return project


def _make_item(project, create_user, name="Tenancy plan", priority="low"):
    return Issue.objects.create(
        project=project,
        workspace=project.workspace,
        name=name,
        priority=priority,
        created_by=create_user,
    )


def _propose(workspace, user, project, tool, arguments):
    session = CopilotSession.objects.create(workspace=workspace, user=user)
    return CopilotProposal.objects.create(
        session=session,
        user=user,
        workspace=workspace,
        tool=tool,
        arguments=arguments,
        expires_at=timezone.now() + ai_copilot.PROPOSAL_TTL,
    )


def _approve(user, workspace, proposal):
    return ai_copilot.decide_proposal(user, workspace, str(proposal.id), {"id": str(proposal.id), "approved": True})


@pytest.mark.contract
class TestUndoFlow:
    @pytest.mark.django_db
    def test_update_undo_restores_previous_values(self, workspace, create_user, project):
        item = _make_item(project, create_user, priority="low")
        proposal = _propose(
            workspace,
            create_user,
            project,
            "update_work_item",
            {"project_id": str(project.id), "identifier": str(item.id), "priority": "high"},
        )
        decided = _approve(create_user, workspace, proposal)
        assert decided["status"] == "applied"
        item.refresh_from_db()
        assert item.priority == "high"

        proposal.refresh_from_db()
        assert proposal.undo_plan.get("undoable") is True
        assert proposal.after_snapshot["items"][0]["fields"]["priority"] == "high"

        result = ai_copilot.undo_proposal(create_user, workspace, str(proposal.id))
        assert result["status"] == "undone"
        item.refresh_from_db()
        assert item.priority == "low"

    @pytest.mark.django_db
    def test_restoring_a_description_version_restores_it_and_is_undoable(
        self, workspace, create_user, project
    ):
        from plane.db.models import IssueDescriptionVersion

        item = _make_item(project, create_user)
        item.description_html = "<p>Current body</p>"
        item.description_stripped = "Current body"
        item.save()
        old = IssueDescriptionVersion.objects.create(
            project=project,
            workspace=project.workspace,
            issue=item,
            owned_by=create_user,
            description_html="<p>Older body</p>",
            description_stripped="Older body",
        )
        proposal = _propose(
            workspace,
            create_user,
            project,
            "restore_work_item_description",
            {"project_id": str(project.id), "identifier": str(item.id), "version_id": str(old.id)},
        )
        decided = _approve(create_user, workspace, proposal)
        assert decided["status"] == "applied", decided
        item.refresh_from_db()
        assert item.description_html == "<p>Older body</p>"
        assert item.description_stripped == "Older body"

        proposal.refresh_from_db()
        assert proposal.undo_plan.get("undoable") is True

        result = ai_copilot.undo_proposal(create_user, workspace, str(proposal.id))
        assert result["status"] == "undone", result
        item.refresh_from_db()
        assert item.description_html == "<p>Current body</p>"

    @pytest.mark.django_db
    def test_create_undo_archives_the_created_item(self, workspace, create_user, project):
        proposal = _propose(
            workspace,
            create_user,
            project,
            "create_work_item",
            {"project_id": str(project.id), "name": "Created by copilot"},
        )
        decided = _approve(create_user, workspace, proposal)
        assert decided["status"] == "applied"
        created_id = decided["result"]["id"]
        assert Issue.objects.filter(pk=created_id, archived_at__isnull=True).exists()

        result = ai_copilot.undo_proposal(create_user, workspace, str(proposal.id))
        assert result["status"] == "undone"
        archived = Issue.objects.get(pk=created_id)
        assert archived.archived_at is not None

    @pytest.mark.django_db
    def test_bulk_update_undo_as_one_unit(self, workspace, create_user, project):
        first = _make_item(project, create_user, "First", priority="low")
        second = _make_item(project, create_user, "Second", priority="low")
        proposal = _propose(
            workspace,
            create_user,
            project,
            "update_work_items",
            {
                "project_id": str(project.id),
                "identifiers": [str(first.id), str(second.id)],
                "priority": "high",
            },
        )
        decided = _approve(create_user, workspace, proposal)
        assert decided["status"] == "applied"
        first.refresh_from_db()
        second.refresh_from_db()
        assert first.priority == "high"
        assert second.priority == "high"

        result = ai_copilot.undo_proposal(create_user, workspace, str(proposal.id))
        assert result["status"] == "undone"
        first.refresh_from_db()
        second.refresh_from_db()
        assert first.priority == "low"
        assert second.priority == "low"

    @pytest.mark.django_db
    def test_conflict_detection_and_force(self, workspace, create_user, project):
        item = _make_item(project, create_user, priority="low")
        proposal = _propose(
            workspace,
            create_user,
            project,
            "update_work_item",
            {"project_id": str(project.id), "identifier": str(item.id), "priority": "high"},
        )
        _approve(create_user, workspace, proposal)

        # Someone edits the same field after the copilot's change.
        item.priority = "urgent"
        item.save(update_fields=["priority", "updated_at"])

        blocked = ai_copilot.undo_proposal(create_user, workspace, str(proposal.id), mode="default")
        assert blocked["status"] == "conflict"
        assert any("priority" in field for field in blocked["changed_fields"])
        item.refresh_from_db()
        assert item.priority == "urgent"  # unchanged by the refused undo

        forced = ai_copilot.undo_proposal(create_user, workspace, str(proposal.id), mode="force")
        assert forced["status"] == "undone"
        item.refresh_from_db()
        assert item.priority == "low"


@pytest.mark.contract
class TestUndoEndpoint:
    @pytest.mark.django_db
    def test_undo_returns_conflict_when_the_field_changed(self, session_client, workspace, create_user, project):
        item = _make_item(project, create_user, priority="low")
        proposal = _propose(
            workspace,
            create_user,
            project,
            "update_work_item",
            {"project_id": str(project.id), "identifier": str(item.id), "priority": "high"},
        )
        _approve(create_user, workspace, proposal)
        item.priority = "urgent"
        item.save(update_fields=["priority", "updated_at"])

        response = session_client.post(
            reverse("copilot-proposal-undo", kwargs={"slug": workspace.slug, "proposal_id": str(proposal.id)}),
            {},
            format="json",
        )
        assert response.status_code == status.HTTP_409_CONFLICT
        assert response.data["code"] == "conflict"
        assert any("priority" in field for field in response.data["changed_fields"])

    @pytest.mark.django_db
    def test_undo_endpoint_applies_the_inverse(self, session_client, workspace, create_user, project):
        item = _make_item(project, create_user, priority="low")
        proposal = _propose(
            workspace,
            create_user,
            project,
            "update_work_item",
            {"project_id": str(project.id), "identifier": str(item.id), "priority": "high"},
        )
        _approve(create_user, workspace, proposal)

        response = session_client.post(
            reverse("copilot-proposal-undo", kwargs={"slug": workspace.slug, "proposal_id": str(proposal.id)}),
            {},
            format="json",
        )
        assert response.status_code == status.HTTP_200_OK
        assert response.data["undone"] is True
        item.refresh_from_db()
        assert item.priority == "low"

    @pytest.mark.django_db
    def test_non_undoable_change_is_refused(self, session_client, workspace, create_user, project):
        item = _make_item(project, create_user)
        proposal = _propose(
            workspace,
            create_user,
            project,
            "delete_work_item",
            {"project_id": str(project.id), "identifier": str(item.id)},
        )
        _approve(create_user, workspace, proposal)

        response = session_client.post(
            reverse("copilot-proposal-undo", kwargs={"slug": workspace.slug, "proposal_id": str(proposal.id)}),
            {},
            format="json",
        )
        assert response.status_code == status.HTTP_409_CONFLICT
        assert response.data["code"] == "not_undoable"


@pytest.mark.contract
class TestDiff:
    def test_diff_snapshots_detects_a_conflict(self):
        after = {"items": [{"fields": {"priority": "high"}}]}
        current = {"items": [{"fields": {"priority": "low"}}]}
        assert diff_snapshots(after, current) == ["items.0.fields.priority"]
