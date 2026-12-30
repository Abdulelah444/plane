# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Anchored comments on work item descriptions (the page comment contract).

A work item description comment is a ``PageComment`` with ``issue`` set
instead of ``page``: the same one-comment model (anchor_kind range/spot,
thread_id, resolve, tombstone, extra anchors) so the page components work on
the description unchanged. These tests cover:

* range and spot comments store their anchor kind and return it
* creating the comment places the mark in the description (a ``<mark>`` for a
  range, a ``<comment-spot>`` for a spot) without touching the content
* replies share the thread id; resolve/reopen and the tombstone rule apply
* a spot thread id belonging to another document is refused
* edit/delete are the author's or an admin's (not the page owner rule)
* cross-project and restricted-guest rules hold
* the serializer reports the issue target
"""

from unittest import mock
from uuid import uuid4

import pytest
from rest_framework import status
from rest_framework.test import APIClient

from plane.db.models import (
    Issue,
    Page,
    PageComment,
    Project,
    ProjectMember,
    User,
    WorkspaceMember,
)

BODY = "<p>The release train ships every Friday at noon and rolls out to canary first.</p>"


def comments_url(slug, project_id, issue_id):
    return f"/api/workspaces/{slug}/projects/{project_id}/issues/{issue_id}/description-comments/"


def comment_url(slug, project_id, issue_id, pk):
    return f"/api/workspaces/{slug}/projects/{project_id}/issues/{issue_id}/description-comments/{pk}/"


def thread_url(slug, project_id, issue_id, thread_id, action="resolve"):
    return (
        f"/api/workspaces/{slug}/projects/{project_id}/issues/{issue_id}"
        f"/description-comments/threads/{thread_id}/{action}/"
    )


def thread_delete_url(slug, project_id, issue_id, thread_id):
    return f"/api/workspaces/{slug}/projects/{project_id}/issues/{issue_id}/description-comments/threads/{thread_id}/"


def _make_user(prefix):
    unique_id = uuid4().hex[:8]
    user = User.objects.create(
        email=f"{prefix}-{unique_id}@plane.so",
        username=f"{prefix}_{unique_id}",
        first_name=prefix.title(),
        last_name="User",
    )
    user.set_password("test-password")
    user.save()
    return user


def _client_for(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def _make_issue(name, project, workspace, author, description_html=BODY):
    issue = Issue(name=name, project=project, workspace=workspace, description_html=description_html)
    issue.save(created_by_id=author.id)
    return issue


@pytest.fixture(autouse=True)
def _quiet_tasks():
    with mock.patch("plane.app.views.page.comment.page_comment_notifications.delay"):
        yield


@pytest.fixture
def project(workspace, create_user):
    project = Project.objects.create(
        name="Description comments", identifier="IDC", workspace=workspace, created_by=create_user
    )
    ProjectMember.objects.create(project=project, member=create_user, workspace=workspace, role=20)
    return project


@pytest.fixture
def issue(workspace, project, create_user):
    return _make_issue("Release train", project, workspace, create_user)


@pytest.fixture
def client(create_user):
    return _client_for(create_user)


@pytest.mark.contract
@pytest.mark.django_db
class TestIssueDescriptionCommentCreate:
    def test_range_comment_stores_anchor_and_places_the_mark(self, client, workspace, project, issue):
        thread_id = str(uuid4())
        response = client.post(
            comments_url(workspace.slug, project.id, issue.id),
            {
                "comment_html": "<p>Which noon?</p>",
                "anchor": {
                    "thread_id": thread_id,
                    "quoted_text": "Friday at noon",
                    "prefix": "ships every ",
                    "suffix": " and rolls",
                },
            },
            format="json",
        )
        assert response.status_code == status.HTTP_201_CREATED, response.data
        assert str(response.data["issue"]) == str(issue.id)
        assert response.data["page"] is None
        anchor = response.data["anchors"][0]
        assert anchor["kind"] == "range"
        assert anchor["thread_id"] == thread_id
        assert anchor["quoted_text"] == "Friday at noon"

        comment = PageComment.objects.get(id=response.data["id"])
        assert comment.issue_id == issue.id
        assert comment.page_id is None
        assert comment.anchor_kind == "range"

        issue.refresh_from_db()
        assert f'<mark data-comment-thread-id="{thread_id}">Friday at noon</mark>' in issue.description_html
        # The content itself is untouched.
        assert "The release train ships every " in issue.description_html

    def test_spot_comment_places_a_spot_marker(self, client, workspace, project, issue):
        thread_id = str(uuid4())
        response = client.post(
            comments_url(workspace.slug, project.id, issue.id),
            {
                "comment_html": "<p>A caret note</p>",
                "anchor": {
                    "kind": "spot",
                    "thread_id": thread_id,
                    "prefix": "ships every ",
                    "suffix": " and rolls",
                },
            },
            format="json",
        )
        assert response.status_code == status.HTTP_201_CREATED, response.data
        anchor = response.data["anchors"][0]
        assert anchor["kind"] == "spot"
        assert anchor["quoted_text"] == ""

        comment = PageComment.objects.get(id=response.data["id"])
        assert comment.anchor_kind == "spot"
        issue.refresh_from_db()
        assert f'<comment-spot data-comment-thread-id="{thread_id}"></comment-spot>' in issue.description_html

    def test_reply_reuses_the_thread_and_its_anchor(self, client, workspace, project, issue):
        thread_id = str(uuid4())
        root = client.post(
            comments_url(workspace.slug, project.id, issue.id),
            {
                "comment_html": "<p>Root</p>",
                "anchor": {"thread_id": thread_id, "quoted_text": "Friday at noon"},
            },
            format="json",
        )
        assert root.status_code == status.HTTP_201_CREATED, root.data

        reply = client.post(
            comments_url(workspace.slug, project.id, issue.id),
            {"comment_html": "<p>Reply</p>", "thread_id": thread_id},
            format="json",
        )
        assert reply.status_code == status.HTTP_201_CREATED, reply.data
        assert reply.data["thread_id"] == thread_id
        assert reply.data["anchors"][0]["quoted_text"] == "Friday at noon"
        assert PageComment.objects.filter(issue_id=issue.id, thread_id=thread_id).count() == 2

        issue.refresh_from_db()
        # The reply never writes a second marker.
        assert issue.description_html.count(f'data-comment-thread-id="{thread_id}"') == 1

    def test_idempotent_create_returns_the_existing_comment(self, client, workspace, project, issue):
        thread_id = str(uuid4())
        payload = {
            "comment_html": "<p>Once</p>",
            "anchor": {"thread_id": thread_id, "quoted_text": "Friday at noon"},
            "idempotency_key": "double-click-1",
        }
        first = client.post(comments_url(workspace.slug, project.id, issue.id), payload, format="json")
        second = client.post(comments_url(workspace.slug, project.id, issue.id), payload, format="json")
        assert first.status_code == status.HTTP_201_CREATED, first.data
        assert second.status_code == status.HTTP_200_OK
        assert second.data["id"] == first.data["id"]
        assert PageComment.objects.filter(issue_id=issue.id).count() == 1

    def test_spot_thread_from_another_document_is_refused(self, client, workspace, project, create_user, issue):
        other_issue = _make_issue("Another work item", project, workspace, create_user)
        thread_id = str(uuid4())
        first = client.post(
            comments_url(workspace.slug, project.id, other_issue.id),
            {
                "comment_html": "<p>Spot on the other item</p>",
                "anchor": {"kind": "spot", "thread_id": thread_id, "prefix": "ships every ", "suffix": " and rolls"},
            },
            format="json",
        )
        assert first.status_code == status.HTTP_201_CREATED, first.data

        conflict = client.post(
            comments_url(workspace.slug, project.id, issue.id),
            {
                "comment_html": "<p>Same id here</p>",
                "anchor": {"kind": "spot", "thread_id": thread_id, "prefix": "ships every ", "suffix": " and rolls"},
            },
            format="json",
        )
        assert conflict.status_code == status.HTTP_400_BAD_REQUEST

        # A page's spot thread is refused on a description too.
        page = Page.objects.create(workspace=workspace, owned_by=create_user, access=Page.PUBLIC_ACCESS, name="P")
        page_thread = str(uuid4())
        PageComment.objects.create(
            page=page, actor=create_user, comment_html="<p>x</p>", thread_id=page_thread, anchor_kind="spot"
        )
        page_conflict = client.post(
            comments_url(workspace.slug, project.id, issue.id),
            {
                "comment_html": "<p>Same id as a page thread</p>",
                "anchor": {"kind": "spot", "thread_id": page_thread, "prefix": "a ", "suffix": " b"},
            },
            format="json",
        )
        assert page_conflict.status_code == status.HTTP_400_BAD_REQUEST


@pytest.mark.contract
@pytest.mark.django_db
class TestIssueDescriptionCommentThread:
    @pytest.fixture
    def thread(self, client, workspace, project, issue):
        thread_id = str(uuid4())
        root = client.post(
            comments_url(workspace.slug, project.id, issue.id),
            {
                "comment_html": "<p>Root</p>",
                "anchor": {"thread_id": thread_id, "quoted_text": "Friday at noon"},
            },
            format="json",
        )
        assert root.status_code == status.HTTP_201_CREATED, root.data
        reply = client.post(
            comments_url(workspace.slug, project.id, issue.id),
            {"comment_html": "<p>Reply</p>", "thread_id": thread_id},
            format="json",
        )
        assert reply.status_code == status.HTTP_201_CREATED, reply.data
        return thread_id, root.data, reply.data

    def test_list_returns_the_issue_comments_oldest_first(self, client, workspace, project, issue, thread):
        response = client.get(comments_url(workspace.slug, project.id, issue.id))
        assert response.status_code == status.HTTP_200_OK
        assert [row["id"] for row in response.data] == [thread[1]["id"], thread[2]["id"]]
        assert all(str(row["issue"]) == str(issue.id) for row in response.data)

    def test_resolve_and_reopen_apply_to_every_comment_in_the_thread(self, client, workspace, project, issue, thread):
        thread_id = thread[0]
        resolved = client.post(thread_url(workspace.slug, project.id, issue.id, thread_id, "resolve"))
        assert resolved.status_code == status.HTTP_200_OK, resolved.data
        assert all(row["anchors"][0]["resolved_at"] for row in resolved.data)

        reopened = client.post(thread_url(workspace.slug, project.id, issue.id, thread_id, "reopen"))
        assert reopened.status_code == status.HTTP_200_OK
        assert all(row["anchors"][0]["resolved_at"] is None for row in reopened.data)

    def test_edit_and_remove_are_the_authors_or_an_admins(self, workspace, project, issue, thread):
        thread_id, root, reply = thread
        other = _make_user("other")
        ProjectMember.objects.create(project=project, member=other, workspace=workspace, role=15)
        other_client = _client_for(other)

        forbidden = other_client.patch(
            comment_url(workspace.slug, project.id, issue.id, root["id"]),
            {"comment_html": "<p>Hijacked</p>"},
            format="json",
        )
        assert forbidden.status_code == status.HTTP_403_FORBIDDEN

        author = _client_for(User.objects.get(id=root["actor"]))
        edited = author.patch(
            comment_url(workspace.slug, project.id, issue.id, root["id"]),
            {"comment_html": "<p>Edited root</p>"},
            format="json",
        )
        assert edited.status_code == status.HTTP_200_OK, edited.data
        assert edited.data["edited_at"] is not None

        # Deleting the starter with replies leaves a tombstone.
        removed = author.delete(comment_url(workspace.slug, project.id, issue.id, root["id"]))
        assert removed.status_code == status.HTTP_200_OK
        tombstone = PageComment.objects.get(id=root["id"])
        assert tombstone.is_deleted is True
        assert tombstone.thread_id == thread_id

    def test_delete_thread_removes_every_comment(self, client, workspace, project, issue, thread):
        thread_id = thread[0]
        response = client.delete(thread_delete_url(workspace.slug, project.id, issue.id, thread_id))
        assert response.status_code == status.HTTP_204_NO_CONTENT
        assert not PageComment.objects.filter(issue_id=issue.id, thread_id=thread_id, deleted_at__isnull=True).exists()

    def test_another_member_cannot_delete_the_thread(self, workspace, project, issue, thread):
        thread_id = thread[0]
        other = _make_user("peer")
        ProjectMember.objects.create(project=project, member=other, workspace=workspace, role=15)
        response = _client_for(other).delete(thread_delete_url(workspace.slug, project.id, issue.id, thread_id))
        assert response.status_code == status.HTTP_403_FORBIDDEN


@pytest.mark.contract
@pytest.mark.django_db
class TestIssueDescriptionCommentPermissions:
    def test_cross_project_issue_is_not_found(self, client, workspace, project):
        owner = _make_user("other-owner")
        other_project = Project.objects.create(
            name="Other", identifier="OTH", workspace=workspace, created_by=owner
        )
        ProjectMember.objects.create(project=other_project, member=owner, workspace=workspace, role=20)
        other_issue = _make_issue("Elsewhere", other_project, workspace, owner)

        response = client.get(comments_url(workspace.slug, project.id, other_issue.id))
        assert response.status_code == status.HTTP_404_NOT_FOUND

        created = client.post(
            comments_url(workspace.slug, project.id, other_issue.id),
            {
                "comment_html": "<p>nope</p>",
                "anchor": {"thread_id": str(uuid4()), "quoted_text": "Friday"},
            },
            format="json",
        )
        assert created.status_code == status.HTTP_404_NOT_FOUND

    def test_restricted_guest_cannot_comment_on_a_foreign_issue(self, workspace, project, issue):
        project.guest_view_all_features = False
        project.save(update_fields=["guest_view_all_features"])
        guest = _make_user("restricted")
        WorkspaceMember.objects.create(workspace=workspace, member=guest, role=5)
        ProjectMember.objects.create(project=project, member=guest, workspace=workspace, role=5)

        listed = _client_for(guest).get(comments_url(workspace.slug, project.id, issue.id))
        assert listed.status_code == status.HTTP_404_NOT_FOUND
        created = _client_for(guest).post(
            comments_url(workspace.slug, project.id, issue.id),
            {
                "comment_html": "<p>nope</p>",
                "anchor": {"thread_id": str(uuid4()), "quoted_text": "Friday"},
            },
            format="json",
        )
        assert created.status_code == status.HTTP_404_NOT_FOUND

    def test_guest_who_owns_the_issue_can_comment(self, workspace, project, create_user):
        project.guest_view_all_features = False
        project.save(update_fields=["guest_view_all_features"])
        guest = _make_user("owning")
        WorkspaceMember.objects.create(workspace=workspace, member=guest, role=5)
        ProjectMember.objects.create(project=project, member=guest, workspace=workspace, role=5)
        own_issue = _make_issue("Guest's own", project, workspace, guest)

        response = _client_for(guest).post(
            comments_url(workspace.slug, project.id, own_issue.id),
            {
                "comment_html": "<p>Mine</p>",
                "anchor": {"thread_id": str(uuid4()), "quoted_text": "Friday at noon"},
            },
            format="json",
        )
        assert response.status_code == status.HTTP_201_CREATED, response.data
