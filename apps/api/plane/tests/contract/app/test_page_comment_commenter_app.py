# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""People who may comment on a page but not edit it.

A project GUEST who can see a public page may create a comment, reply in its
thread and resolve or reopen the thread — and change nothing else: the page
body, lock, access, comment bodies and threads stay out of reach.
"""

import uuid
from unittest import mock

import pytest
from rest_framework import status
from rest_framework.test import APIClient

from plane.db.models import Page, PageComment, Project, ProjectMember, ProjectPage, User, WorkspaceMember

BODY = "<p>The release train ships every Friday at noon and rolls out to canary first.</p>"


def comments_url(slug, project_id, page_id):
    return f"/api/workspaces/{slug}/projects/{project_id}/pages/{page_id}/comments/"


def page_url(slug, project_id, page_id):
    return f"/api/workspaces/{slug}/projects/{project_id}/pages/{page_id}/"


def description_url(slug, project_id, page_id):
    return f"/api/workspaces/{slug}/projects/{project_id}/pages/{page_id}/description/"


def marks_url(slug, project_id, page_id):
    return f"/api/workspaces/{slug}/projects/{project_id}/pages/{page_id}/comment-marks/"


def thread_url(slug, project_id, page_id, thread_id, action="resolve"):
    return (
        f"/api/workspaces/{slug}/projects/{project_id}/pages/{page_id}"
        f"/comment-threads/{thread_id}/{action}/"
    )


def thread_delete_url(slug, project_id, page_id, thread_id):
    return f"/api/workspaces/{slug}/projects/{project_id}/pages/{page_id}/comment-threads/{thread_id}/"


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
        name="Page commenters",
        identifier="PCC",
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
class TestCommenterPermissions:
    def test_guest_can_create_a_thread(self, guest_client, guest, workspace, project, page):
        thread_id = str(uuid.uuid4())
        response = guest_client.post(
            comments_url(workspace.slug, project.id, page.id),
            {
                "comment_html": "<p>Guest note</p>",
                "anchor": {"thread_id": thread_id, "quoted_text": "Friday at noon", "prefix": "ships every ", "suffix": " and rolls"},
            },
            format="json",
        )

        assert response.status_code == status.HTTP_201_CREATED, response.data
        comment = PageComment.objects.get(id=response.data["id"])
        assert comment.actor_id == guest.id
        assert comment.thread_id == thread_id

    def test_guest_can_reply_and_resolve(self, guest_client, owner_client, guest, workspace, project, page):
        thread_id = str(uuid.uuid4())
        root = owner_client.post(
            comments_url(workspace.slug, project.id, page.id),
            {
                "comment_html": "<p>Owner note</p>",
                "anchor": {"thread_id": thread_id, "quoted_text": "Friday at noon"},
            },
            format="json",
        )
        assert root.status_code == status.HTTP_201_CREATED, root.data

        reply = guest_client.post(
            comments_url(workspace.slug, project.id, page.id),
            {"comment_html": "<p>I think so too</p>", "thread_id": thread_id},
            format="json",
        )
        assert reply.status_code == status.HTTP_201_CREATED, reply.data
        assert PageComment.objects.get(id=reply.data["id"]).thread_id == thread_id

        resolved = guest_client.post(thread_url(workspace.slug, project.id, page.id, thread_id, "resolve"))
        assert resolved.status_code == status.HTTP_200_OK, resolved.data
        assert PageComment.objects.get(id=root.data["id"]).resolved_at is not None

        reopened = guest_client.post(thread_url(workspace.slug, project.id, page.id, thread_id, "reopen"))
        assert reopened.status_code == status.HTTP_200_OK, reopened.data
        assert PageComment.objects.get(id=root.data["id"]).resolved_at is None

    def test_guest_cannot_edit_the_page_body(self, guest_client, workspace, project, page, guest):
        edits = (
            guest_client.patch(page_url(workspace.slug, project.id, page.id), {"name": "Renamed"}, format="json"),
            guest_client.patch(
                description_url(workspace.slug, project.id, page.id),
                {"description_html": "<p>Rewritten</p>"},
                format="json",
            ),
        )
        for response in edits:
            assert response.status_code in (status.HTTP_403_FORBIDDEN, status.HTTP_400_BAD_REQUEST), response.data
        page.refresh_from_db()
        assert page.name == "Release notes"
        assert page.description_html == BODY

        lock = guest_client.post(f"{page_url(workspace.slug, project.id, page.id)}lock/")
        assert lock.status_code == status.HTTP_403_FORBIDDEN
        page.refresh_from_db()
        assert page.is_locked is False

        marks = guest_client.post(
            marks_url(workspace.slug, project.id, page.id),
            {"marks": [{"thread_id": "guest-mark", "quoted_text": "Friday at noon"}]},
            format="json",
        )
        assert marks.status_code == status.HTTP_403_FORBIDDEN
        page.refresh_from_db()
        assert "guest-mark" not in page.description_html

    def test_guest_can_edit_and_delete_their_own_comment_only(
        self, guest_client, owner_client, workspace, project, page
    ):
        thread_id = str(uuid.uuid4())
        mine = guest_client.post(
            comments_url(workspace.slug, project.id, page.id),
            {
                "comment_html": "<p>Guest note</p>",
                "anchor": {"thread_id": thread_id, "quoted_text": "Friday at noon"},
            },
            format="json",
        )
        assert mine.status_code == status.HTTP_201_CREATED, mine.data

        edited = guest_client.patch(
            f"{comments_url(workspace.slug, project.id, page.id)}{mine.data['id']}/",
            {"comment_html": "<p>Guest note, corrected</p>"},
            format="json",
        )
        assert edited.status_code == status.HTTP_200_OK, edited.data
        assert PageComment.objects.get(id=mine.data["id"]).comment_html == "<p>Guest note, corrected</p>"

        removed = guest_client.delete(f"{comments_url(workspace.slug, project.id, page.id)}{mine.data['id']}/")
        assert removed.status_code == status.HTTP_204_NO_CONTENT, removed.data

    def test_guest_cannot_edit_delete_or_delete_another_users_thread(
        self, guest_client, owner_client, workspace, project, page
    ):
        thread_id = str(uuid.uuid4())
        root = owner_client.post(
            comments_url(workspace.slug, project.id, page.id),
            {
                "comment_html": "<p>Owner note</p>",
                "anchor": {"thread_id": thread_id, "quoted_text": "Friday at noon"},
            },
            format="json",
        )
        assert root.status_code == status.HTTP_201_CREATED, root.data

        edit = guest_client.patch(
            f"{comments_url(workspace.slug, project.id, page.id)}{root.data['id']}/",
            {"comment_html": "<p>Hijack</p>"},
            format="json",
        )
        assert edit.status_code == status.HTTP_403_FORBIDDEN
        delete = guest_client.delete(f"{comments_url(workspace.slug, project.id, page.id)}{root.data['id']}/")
        assert delete.status_code == status.HTTP_403_FORBIDDEN
        thread_delete = guest_client.delete(thread_delete_url(workspace.slug, project.id, page.id, thread_id))
        assert thread_delete.status_code == status.HTTP_403_FORBIDDEN
        comment = PageComment.objects.get(id=root.data["id"])
        assert comment.comment_html == "<p>Owner note</p>"
