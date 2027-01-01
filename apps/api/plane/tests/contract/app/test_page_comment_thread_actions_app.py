# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Page comment thread actions: deleting a comment and deleting a thread.

* deleting the first comment of a thread that still has replies leaves a
  tombstone in place (``is_deleted`` with an empty body) so the thread keeps
  its anchor and the reader sees "comment deleted";
* deleting any other comment (or a thread's only comment) removes it;
* a tombstone cannot be edited;
* a whole thread can be deleted by its starter or a page/project admin, not
  by another member.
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


def comment_url(slug, project_id, page_id, pk):
    return f"/api/workspaces/{slug}/projects/{project_id}/pages/{page_id}/comments/{pk}/"


def thread_delete_url(slug, project_id, page_id, thread_id):
    return f"/api/workspaces/{slug}/projects/{project_id}/pages/{page_id}/comment-threads/{thread_id}/"


def _client(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def _member(workspace, project, role=15):
    unique = uuid.uuid4().hex[:8]
    user = User.objects.create(
        email=f"member-{unique}@plane.so",
        username=f"member_{unique}",
        display_name="Member",
    )
    WorkspaceMember.objects.create(workspace=workspace, member=user, role=15)
    ProjectMember.objects.create(project=project, member=user, role=role, is_active=True)
    return user


@pytest.fixture(autouse=True)
def _quiet_tasks():
    with (
        mock.patch("plane.app.views.page.base.track_page_version"),
        mock.patch("plane.app.views.page.base.page_transaction"),
        mock.patch("plane.app.views.page.comment.page_comment_notifications.delay"),
    ):
        yield


@pytest.fixture
def project(workspace, create_user):
    project = Project.objects.create(
        name="Thread actions", identifier="PTA", workspace=workspace, created_by=create_user
    )
    ProjectMember.objects.create(project=project, member=create_user, workspace=workspace, role=20, is_active=True)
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


def _thread_with_two(client, workspace, project, page):
    thread_id = str(uuid.uuid4())
    root = client.post(
        comments_url(workspace.slug, project.id, page.id),
        {
            "comment_html": "<p>First</p>",
            "anchor": {
                "thread_id": thread_id,
                "quoted_text": "Friday at noon",
                "prefix": "ships every ",
                "suffix": " and rolls",
            },
        },
        format="json",
    )
    reply = client.post(
        comments_url(workspace.slug, project.id, page.id),
        {"comment_html": "<p>Reply</p>", "thread_id": thread_id},
        format="json",
    )
    assert root.status_code == status.HTTP_201_CREATED, getattr(root, "data", None)
    assert reply.status_code == status.HTTP_201_CREATED, getattr(reply, "data", None)
    return thread_id, root.data["id"], reply.data["id"]


@pytest.mark.contract
@pytest.mark.django_db
class TestPageCommentDelete:
    def test_deleting_the_first_comment_with_replies_leaves_a_tombstone(self, workspace, project, page, create_user):
        client = _client(create_user)
        thread_id, root_id, reply_id = _thread_with_two(client, workspace, project, page)

        deleted = client.delete(comment_url(workspace.slug, project.id, page.id, root_id))
        assert deleted.status_code == status.HTTP_200_OK, getattr(deleted, "data", None)
        assert deleted.data["is_deleted"] is True
        assert deleted.data["comment_html"] == ""
        # The reply is untouched and the tombstone still carries the anchor.
        assert PageComment.objects.get(id=reply_id).is_deleted is False
        tombstone = PageComment.objects.get(id=root_id)
        assert tombstone.is_deleted is True
        assert tombstone.thread_id == thread_id
        assert tombstone.quoted_text == "Friday at noon"

        listed = client.get(comments_url(workspace.slug, project.id, page.id)).data
        assert [c["id"] for c in listed] == [root_id, reply_id]
        assert listed[0]["is_deleted"] is True
        assert listed[1]["anchor_kind"] == "range"

    def test_deleting_the_first_comment_of_a_sole_comment_thread_removes_it(
        self, workspace, project, page, create_user
    ):
        client = _client(create_user)
        thread_id = str(uuid.uuid4())
        root = client.post(
            comments_url(workspace.slug, project.id, page.id),
            {
                "comment_html": "<p>Only</p>",
                "anchor": {"thread_id": thread_id, "quoted_text": "Friday at noon", "prefix": "ships every "},
            },
            format="json",
        )
        deleted = client.delete(comment_url(workspace.slug, project.id, page.id, root.data["id"]))
        assert deleted.status_code == status.HTTP_204_NO_CONTENT
        assert not PageComment.objects.filter(id=root.data["id"], deleted_at__isnull=True).exists()

    def test_deleting_a_reply_removes_it(self, workspace, project, page, create_user):
        client = _client(create_user)
        thread_id, root_id, reply_id = _thread_with_two(client, workspace, project, page)
        deleted = client.delete(comment_url(workspace.slug, project.id, page.id, reply_id))
        assert deleted.status_code == status.HTTP_204_NO_CONTENT
        assert not PageComment.objects.filter(id=reply_id, deleted_at__isnull=True).exists()
        assert PageComment.objects.get(id=root_id).is_deleted is False

    def test_a_tombstone_cannot_be_edited(self, workspace, project, page, create_user):
        client = _client(create_user)
        _, root_id, _ = _thread_with_two(client, workspace, project, page)
        client.delete(comment_url(workspace.slug, project.id, page.id, root_id))

        patched = client.patch(
            comment_url(workspace.slug, project.id, page.id, root_id),
            {"comment_html": "<p>Back</p>"},
            format="json",
        )
        assert patched.status_code == status.HTTP_400_BAD_REQUEST
        assert PageComment.objects.get(id=root_id).comment_html == ""

    def test_a_replying_user_can_delete_a_tombstone_starter_thread_they_own(
        self, workspace, project, page, create_user
    ):
        client = _client(create_user)
        thread_id = str(uuid.uuid4())
        root = client.post(
            comments_url(workspace.slug, project.id, page.id),
            {
                "comment_html": "<p>First</p>",
                "anchor": {"thread_id": thread_id, "quoted_text": "Friday at noon", "prefix": "ships every "},
            },
            format="json",
        )
        assert root.status_code == status.HTTP_201_CREATED
        other = _member(workspace, project)
        reply = _client(other).post(
            comments_url(workspace.slug, project.id, page.id),
            {"comment_html": "<p>Mine now</p>", "thread_id": thread_id},
            format="json",
        )
        assert reply.status_code == status.HTTP_201_CREATED

        # The starter's reply can be deleted by its author, the root must be
        # removed by the starter (or an admin), and the tombstone rules hold.
        removed = _client(other).delete(comment_url(workspace.slug, project.id, page.id, reply.data["id"]))
        assert removed.status_code == status.HTTP_204_NO_CONTENT


@pytest.mark.contract
@pytest.mark.django_db
class TestPageCommentThreadDelete:
    def test_the_starter_can_delete_the_whole_thread(self, workspace, project, page, create_user):
        client = _client(create_user)
        thread_id, root_id, reply_id = _thread_with_two(client, workspace, project, page)

        deleted = client.delete(thread_delete_url(workspace.slug, project.id, page.id, thread_id))
        assert deleted.status_code == status.HTTP_204_NO_CONTENT
        assert not PageComment.objects.filter(id__in=[root_id, reply_id], deleted_at__isnull=True).exists()

    def test_another_member_cannot_delete_the_thread(self, workspace, project, page, create_user):
        client = _client(create_user)
        thread_id, _, _ = _thread_with_two(client, workspace, project, page)
        member = _member(workspace, project)

        deleted = _client(member).delete(thread_delete_url(workspace.slug, project.id, page.id, thread_id))
        assert deleted.status_code == status.HTTP_403_FORBIDDEN
        assert PageComment.objects.filter(page=page, thread_id=thread_id, deleted_at__isnull=True).count() == 2

    def test_a_project_admin_can_delete_someone_elses_thread(self, workspace, project, page, create_user):
        author = _member(workspace, project)
        client = _client(author)
        thread_id, _, _ = _thread_with_two(client, workspace, project, page)
        admin = _member(workspace, project, role=20)

        deleted = _client(admin).delete(thread_delete_url(workspace.slug, project.id, page.id, thread_id))
        assert deleted.status_code == status.HTTP_204_NO_CONTENT
        assert PageComment.objects.filter(page=page, thread_id=thread_id, deleted_at__isnull=True).count() == 0

    def test_deleting_a_thread_removes_its_mark_from_the_stored_body(
        self, workspace, project, page, create_user
    ):
        client = _client(create_user)
        thread_id, _, _ = _thread_with_two(client, workspace, project, page)
        # The anchor's mark was written into the stored body on create.
        page.refresh_from_db()
        assert f'data-comment-thread-id="{thread_id}"' in page.description_html

        deleted = client.delete(thread_delete_url(workspace.slug, project.id, page.id, thread_id))
        assert deleted.status_code == status.HTTP_204_NO_CONTENT
        page.refresh_from_db()
        # The range mark is unwrapped but the quoted text stays; no spot remains.
        assert f'data-comment-thread-id="{thread_id}"' not in page.description_html
        assert "Friday at noon" in page.description_html

    def test_deleting_a_thread_that_is_an_extra_anchor_keeps_the_comment(self, workspace, project, page, create_user):
        client = _client(create_user)
        primary = str(uuid.uuid4())
        extra = str(uuid.uuid4())
        created = client.post(
            comments_url(workspace.slug, project.id, page.id),
            {
                "comment_html": "<p>Two anchors</p>",
                "anchors": [
                    {"thread_id": primary, "quoted_text": "Friday at noon", "prefix": "ships every "},
                    {"thread_id": extra, "quoted_text": "canary first", "prefix": "rolls out to "},
                ],
            },
            format="json",
        )
        assert created.status_code == status.HTTP_201_CREATED, getattr(created, "data", None)
        deleted = client.delete(thread_delete_url(workspace.slug, project.id, page.id, extra))
        assert deleted.status_code == status.HTTP_204_NO_CONTENT
        comment = PageComment.objects.get(id=created.data["id"])
        assert comment.deleted_at is None
        assert [a["thread_id"] for a in comment.extra_anchors] == []
        assert comment.thread_id == primary
