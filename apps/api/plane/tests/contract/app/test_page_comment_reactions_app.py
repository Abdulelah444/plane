# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Emoji reactions on page comments.

The same reaction contract the issue-comment reaction has (list, add, remove
your own), scoped to a page comment and gated by the page-comment permission:
a project GUEST who can see a public page may react, a non-member cannot, and
a comment that belongs to another page is invisible.
"""

import uuid
from unittest import mock

import pytest
from rest_framework import status
from rest_framework.test import APIClient

from plane.db.models import (
    Page,
    PageComment,
    PageCommentReaction,
    Project,
    ProjectMember,
    ProjectPage,
    User,
    WorkspaceMember,
)

BODY = "<p>The release train ships every Friday at noon and rolls out to canary first.</p>"


def comments_url(slug, project_id, page_id):
    return f"/api/workspaces/{slug}/projects/{project_id}/pages/{page_id}/comments/"


def reactions_url(slug, project_id, page_id, comment_id):
    return f"/api/workspaces/{slug}/projects/{project_id}/pages/{page_id}/comments/{comment_id}/reactions/"


def reaction_url(slug, project_id, page_id, comment_id, reaction_code):
    return (
        f"/api/workspaces/{slug}/projects/{project_id}/pages/{page_id}"
        f"/comments/{comment_id}/reactions/{reaction_code}/"
    )


def _client_for(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


@pytest.fixture(autouse=True)
def _quiet_tasks():
    with (
        mock.patch("plane.app.views.page.base.track_page_version"),
        mock.patch("plane.app.views.page.base.page_transaction"),
        mock.patch("plane.app.views.page.comment.page_comment_notifications.delay"),
        mock.patch("plane.app.views.page.comment.page_comment_resolved_notifications.delay"),
    ):
        yield


@pytest.fixture
def project(workspace, create_user):
    project = Project.objects.create(
        name="Page comment reactions",
        identifier="PCR",
        workspace=workspace,
        created_by=create_user,
        guest_view_all_features=True,
    )
    ProjectMember.objects.create(project=project, member=create_user, workspace=workspace, role=20)
    return project


@pytest.fixture
def page(project, workspace, create_user):
    page = Page.objects.create(
        workspace=workspace,
        owned_by=create_user,
        access=Page.PUBLIC_ACCESS,
        name="Release notes",
        description_html=BODY,
    )
    ProjectPage.objects.create(workspace=workspace, project=project, page=page)
    return page


@pytest.fixture
def other_page(project, workspace, create_user):
    page = Page.objects.create(
        workspace=workspace,
        owned_by=create_user,
        access=Page.PUBLIC_ACCESS,
        name="Other page",
        description_html="<p>Another document.</p>",
    )
    ProjectPage.objects.create(workspace=workspace, project=project, page=page)
    return page


@pytest.fixture
def comment(page, create_user):
    return PageComment.objects.create(
        page=page,
        actor=create_user,
        comment_html="<p>Owner note</p>",
        anchor_kind="range",
        thread_id=str(uuid.uuid4()),
        quoted_text="Friday at noon",
        created_by=create_user,
    )


@pytest.fixture
def guest(workspace, project):
    suffix = uuid.uuid4().hex[:8]
    user = User.objects.create(
        email=f"guest-{suffix}@plane.so",
        username=f"guest_{suffix}",
        display_name="Guest Commenter",
    )
    WorkspaceMember.objects.create(workspace=workspace, member=user, role=15)
    ProjectMember.objects.create(project=project, member=user, workspace=workspace, role=5, is_active=True)
    return user


@pytest.fixture
def owner_client(create_user):
    return _client_for(create_user)


@pytest.fixture
def guest_client(guest):
    return _client_for(guest)


@pytest.mark.contract
@pytest.mark.django_db
class TestPageCommentReactions:
    def test_add_list_and_remove(self, owner_client, create_user, workspace, project, page, comment):
        url = reactions_url(workspace.slug, project.id, page.id, comment.id)
        added = owner_client.post(url, {"reaction": "128077"}, format="json")
        assert added.status_code == status.HTTP_201_CREATED, added.data
        assert added.data["reaction"] == "128077"
        assert added.data["actor"] == create_user.id
        assert PageCommentReaction.objects.filter(comment=comment, actor=create_user, reaction="128077").exists()

        listed = owner_client.get(url)
        assert listed.status_code == status.HTTP_200_OK, listed.data
        assert [row["reaction"] for row in listed.data] == ["128077"]

        # The comment payload carries its reactions too.
        comments = owner_client.get(comments_url(workspace.slug, project.id, page.id))
        assert comments.status_code == status.HTTP_200_OK, comments.data
        assert [row["reaction"] for row in comments.data[0]["reactions"]] == ["128077"]

        removed = owner_client.delete(reaction_url(workspace.slug, project.id, page.id, comment.id, "128077"))
        assert removed.status_code == status.HTTP_204_NO_CONTENT, removed.data
        assert not PageCommentReaction.objects.filter(comment=comment, reaction="128077").exists()

    def test_duplicate_reaction_is_refused(self, owner_client, workspace, project, page, comment):
        url = reactions_url(workspace.slug, project.id, page.id, comment.id)
        first = owner_client.post(url, {"reaction": "128077"}, format="json")
        assert first.status_code == status.HTTP_201_CREATED, first.data
        duplicate = owner_client.post(url, {"reaction": "128077"}, format="json")
        assert duplicate.status_code == status.HTTP_400_BAD_REQUEST
        assert PageCommentReaction.objects.filter(comment=comment, reaction="128077").count() == 1

    def test_invalid_reaction_is_refused(self, owner_client, workspace, project, page, comment):
        url = reactions_url(workspace.slug, project.id, page.id, comment.id)
        response = owner_client.post(url, {"reaction": "not-an-emoji"}, format="json")
        assert response.status_code == status.HTTP_400_BAD_REQUEST

    def test_removing_another_users_reaction_is_refused(
        self, owner_client, guest_client, workspace, project, page, comment
    ):
        url = reactions_url(workspace.slug, project.id, page.id, comment.id)
        assert owner_client.post(url, {"reaction": "128077"}, format="json").status_code == status.HTTP_201_CREATED
        response = guest_client.delete(reaction_url(workspace.slug, project.id, page.id, comment.id, "128077"))
        assert response.status_code == status.HTTP_404_NOT_FOUND
        assert PageCommentReaction.objects.filter(comment=comment, reaction="128077").exists()

    def test_comment_from_another_page_is_404(self, owner_client, workspace, project, page, other_page, comment):
        url = reactions_url(workspace.slug, project.id, other_page.id, comment.id)
        assert owner_client.get(url).status_code == status.HTTP_404_NOT_FOUND
        assert owner_client.post(url, {"reaction": "128077"}, format="json").status_code == status.HTTP_404_NOT_FOUND

    def test_reactions_are_shared_across_projects_linking_the_page(
        self, owner_client, workspace, project, page, comment
    ):
        # A page can be linked to more than one project; the same comment's
        # reactions are visible and removable from either.
        second = Project.objects.create(
            name="Second project", identifier="PCR2", workspace=workspace, created_by=comment.actor
        )
        ProjectMember.objects.create(project=second, member=comment.actor, workspace=workspace, role=20)
        ProjectPage.objects.create(workspace=workspace, project=second, page=page)

        reacted = owner_client.post(
            reactions_url(workspace.slug, project.id, page.id, comment.id), {"reaction": "128077"}, format="json"
        )
        assert reacted.status_code == status.HTTP_201_CREATED, reacted.data

        listed = owner_client.get(reactions_url(workspace.slug, second.id, page.id, comment.id))
        assert listed.status_code == status.HTTP_200_OK, listed.data
        assert [row["reaction"] for row in listed.data] == ["128077"]

        removed = owner_client.delete(reaction_url(workspace.slug, second.id, page.id, comment.id, "128077"))
        assert removed.status_code == status.HTTP_204_NO_CONTENT, removed.data

    def test_page_from_another_project_is_denied(self, owner_client, workspace, project, page, comment):
        other_project = Project.objects.create(
            name="Other project", identifier="PCRX", workspace=workspace, created_by=comment.actor
        )
        ProjectMember.objects.create(project=other_project, member=comment.actor, workspace=workspace, role=20)
        url = reactions_url(workspace.slug, other_project.id, page.id, comment.id)
        # The page is not linked to that project, so the permission class denies.
        assert owner_client.post(url, {"reaction": "128077"}, format="json").status_code == status.HTTP_403_FORBIDDEN
        assert not PageCommentReaction.objects.filter(comment=comment).exists()


@pytest.mark.contract
@pytest.mark.django_db
class TestPageCommentReactionPermissions:
    def test_guest_commenter_can_react_and_remove(self, guest_client, guest, workspace, project, page, comment):
        url = reactions_url(workspace.slug, project.id, page.id, comment.id)
        added = guest_client.post(url, {"reaction": "128512"}, format="json")
        assert added.status_code == status.HTTP_201_CREATED, added.data
        assert PageCommentReaction.objects.filter(comment=comment, actor=guest, reaction="128512").exists()

        listed = guest_client.get(url)
        assert listed.status_code == status.HTTP_200_OK, listed.data
        assert [row["reaction"] for row in listed.data] == ["128512"]

        removed = guest_client.delete(reaction_url(workspace.slug, project.id, page.id, comment.id, "128512"))
        assert removed.status_code == status.HTTP_204_NO_CONTENT, removed.data
        assert not PageCommentReaction.objects.filter(comment=comment, actor=guest).exists()

    def test_non_member_cannot_list_add_or_remove(self, workspace, project, page, comment):
        suffix = uuid.uuid4().hex[:8]
        stranger = User.objects.create(
            email=f"stranger-{suffix}@plane.so", username=f"stranger_{suffix}", display_name="Stranger"
        )
        client = _client_for(stranger)
        url = reactions_url(workspace.slug, project.id, page.id, comment.id)
        assert client.get(url).status_code == status.HTTP_403_FORBIDDEN
        assert client.post(url, {"reaction": "128077"}, format="json").status_code == status.HTTP_403_FORBIDDEN
        assert (
            client.delete(reaction_url(workspace.slug, project.id, page.id, comment.id, "128077")).status_code
            == status.HTTP_403_FORBIDDEN
        )
        assert not PageCommentReaction.objects.filter(comment=comment).exists()

    def test_locked_page_accepts_no_new_reaction(self, owner_client, workspace, project, page, comment):
        page.is_locked = True
        page.save(update_fields=["is_locked"])
        url = reactions_url(workspace.slug, project.id, page.id, comment.id)
        response = owner_client.post(url, {"reaction": "128077"}, format="json")
        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert not PageCommentReaction.objects.filter(comment=comment).exists()
