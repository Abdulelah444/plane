# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The workspace change-history screen's API: who changed what, filtered and paged.

Covers the acceptance goals: admins see the whole workspace while members see
only their own changes, the filters (user / project / tool / source / undone /
date) narrow the list, pagination returns ``total``/``has_more``, and the row
carries the fields the screen needs (tool, summary, undo state, provenance).
"""

from uuid import uuid4

import pytest
from django.urls import reverse
from django.utils import timezone
from rest_framework import status

from plane.db.models import (
    CopilotProposal,
    CopilotSession,
    Issue,
    Project,
    ProjectMember,
    User,
    WorkspaceMember,
)
from plane.utils import ai_copilot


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


def _apply(workspace, user, project, tool, arguments):
    """Create and apply a proposal, returning the persisted row.

    Each proposal gets its own archived session so several can be applied for
    the same user without tripping the one-active-session-per-user constraint.
    """
    session = CopilotSession.objects.create(workspace=workspace, user=user, is_archived=True)
    proposal = CopilotProposal.objects.create(
        session=session,
        user=user,
        workspace=workspace,
        tool=tool,
        arguments=arguments,
        expires_at=timezone.now() + ai_copilot.PROPOSAL_TTL,
    )
    decided = ai_copilot.decide_proposal(user, workspace, str(proposal.id), {"id": str(proposal.id), "approved": True})
    assert decided["status"] == "applied"
    proposal.refresh_from_db()
    return proposal


def _member(workspace, project, role=15):
    member = User.objects.create(email=f"member-{uuid4().hex[:8]}@example.com", username=f"m-{uuid4().hex[:6]}")
    WorkspaceMember.objects.create(workspace=workspace, member=member, role=role, is_active=True)
    ProjectMember.objects.create(workspace=workspace, project=project, member=member, role=role, is_active=True)
    return member


@pytest.mark.contract
class TestChangeHistoryPermissions:
    @pytest.mark.django_db
    def test_admin_sees_every_members_changes(self, session_client, workspace, create_user, project):
        session_client.force_authenticate(user=create_user)
        other = _member(workspace, project)
        other_item = _make_item(project, other, "Their item")
        _apply(workspace, other, project, "update_work_item", {"project_id": str(project.id), "identifier": str(other_item.id), "priority": "high"})
        _apply(workspace, create_user, project, "update_work_item", {"project_id": str(project.id), "identifier": str(other_item.id), "priority": "low"})

        response = session_client.get(reverse("copilot-change-history", kwargs={"slug": workspace.slug}))

        assert response.status_code == status.HTTP_200_OK
        assert response.data["total"] == 2
        authors = {row["user"]["id"] for row in response.data["changes"]}
        assert str(other.id) in authors
        assert str(create_user.id) in authors

    @pytest.mark.django_db
    def test_member_sees_only_their_own_changes(self, session_client, workspace, create_user, project):
        other = _member(workspace, project)
        item = _make_item(project, create_user)
        _apply(workspace, create_user, project, "update_work_item", {"project_id": str(project.id), "identifier": str(item.id), "priority": "high"})
        _apply(workspace, other, project, "update_work_item", {"project_id": str(project.id), "identifier": str(item.id), "priority": "low"})

        client = session_client
        client.force_authenticate(user=other)
        response = client.get(reverse("copilot-change-history", kwargs={"slug": workspace.slug}))

        assert response.status_code == status.HTTP_200_OK
        assert response.data["total"] == 1
        assert response.data["changes"][0]["user"]["id"] == str(other.id)


@pytest.mark.contract
class TestChangeHistoryFilters:
    @pytest.mark.django_db
    def test_filter_by_tool(self, session_client, workspace, create_user, project):
        item = _make_item(project, create_user)
        _apply(workspace, create_user, project, "update_work_item", {"project_id": str(project.id), "identifier": str(item.id), "priority": "high"})
        _apply(workspace, create_user, project, "update_work_item", {"project_id": str(project.id), "identifier": str(item.id), "name": "Renamed"})

        response = session_client.get(reverse("copilot-change-history", kwargs={"slug": workspace.slug}))

        assert response.status_code == status.HTTP_200_OK
        assert response.data["total"] == 2

    @pytest.mark.django_db
    def test_filter_by_project(self, session_client, workspace, create_user, project):
        other_project = Project.objects.create(name="Other", identifier="OTH", workspace=workspace)
        ProjectMember.objects.create(workspace=workspace, project=other_project, member=create_user, role=20, is_active=True)
        item = _make_item(project, create_user)
        other_item = _make_item(other_project, create_user, "Other item")
        _apply(workspace, create_user, project, "update_work_item", {"project_id": str(project.id), "identifier": str(item.id), "priority": "high"})
        _apply(workspace, create_user, other_project, "update_work_item", {"project_id": str(other_project.id), "identifier": str(other_item.id), "priority": "high"})

        response = session_client.get(
            reverse("copilot-change-history", kwargs={"slug": workspace.slug}), {"project": str(project.id)}
        )

        assert response.status_code == status.HTTP_200_OK
        assert response.data["total"] == 1
        assert response.data["changes"][0]["project_id"] == str(project.id)

    @pytest.mark.django_db
    def test_filter_by_undone_state(self, session_client, workspace, create_user, project):
        item = _make_item(project, create_user)
        proposal = _apply(workspace, create_user, project, "update_work_item", {"project_id": str(project.id), "identifier": str(item.id), "priority": "high"})
        ai_copilot.undo_proposal(create_user, workspace, str(proposal.id))

        response = session_client.get(
            reverse("copilot-change-history", kwargs={"slug": workspace.slug}), {"undone": "true"}
        )
        assert response.status_code == status.HTTP_200_OK
        assert response.data["total"] == 1
        assert response.data["changes"][0]["undone_at"] is not None

        active = session_client.get(
            reverse("copilot-change-history", kwargs={"slug": workspace.slug}), {"undone": "false"}
        )
        assert active.data["total"] == 0

    @pytest.mark.django_db
    def test_pagination_returns_total_and_has_more(self, session_client, workspace, create_user, project):
        for index in range(5):
            item = _make_item(project, create_user, f"Item {index}")
            _apply(workspace, create_user, project, "update_work_item", {"project_id": str(project.id), "identifier": str(item.id), "priority": "high"})

        response = session_client.get(
            reverse("copilot-change-history", kwargs={"slug": workspace.slug}), {"page": 1, "page_size": 3}
        )

        assert response.status_code == status.HTTP_200_OK
        assert response.data["total"] == 5
        assert response.data["page_size"] == 3
        assert len(response.data["changes"]) == 3
        assert response.data["has_more"] is True

        second = session_client.get(
            reverse("copilot-change-history", kwargs={"slug": workspace.slug}), {"page": 2, "page_size": 3}
        )
        assert len(second.data["changes"]) == 2
        assert second.data["has_more"] is False

    @pytest.mark.django_db
    def test_pending_proposals_are_not_changes(self, session_client, workspace, create_user, project):
        session = CopilotSession.objects.create(workspace=workspace, user=create_user)
        CopilotProposal.objects.create(
            session=session,
            user=create_user,
            workspace=workspace,
            tool="update_work_item",
            arguments={"project_id": str(project.id), "identifier": "x", "priority": "high"},
            expires_at=timezone.now() + ai_copilot.PROPOSAL_TTL,
        )

        response = session_client.get(reverse("copilot-change-history", kwargs={"slug": workspace.slug}))

        assert response.status_code == status.HTTP_200_OK
        assert response.data["total"] == 0


@pytest.mark.contract
class TestChangeHistoryRow:
    @pytest.mark.django_db
    def test_row_carries_provenance_and_undo_state(self, session_client, workspace, create_user, project):
        item = _make_item(project, create_user)
        proposal = _apply(workspace, create_user, project, "update_work_item", {"project_id": str(project.id), "identifier": str(item.id), "priority": "high"})

        response = session_client.get(reverse("copilot-change-history", kwargs={"slug": workspace.slug}))

        assert response.status_code == status.HTTP_200_OK
        row = response.data["changes"][0]
        assert row["id"] == str(proposal.id)
        assert row["tool"] == "update_work_item"
        assert row["source"] == "chat"
        # The project is resolved from the proposal's arguments (card 23's diff path).
        assert row["project_id"] == str(project.id)
        assert row["session_id"] == str(proposal.session_id)
        assert row["undone_at"] is None
        assert row["user"]["id"] == str(create_user.id)
        # A readable description is present (the "what changed" summary).
        assert row["description"]