# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Comment threads: replies and resolve/reopen.

Covers:
* a reply reuses the root's ``thread_id`` (several anchors may share one thread)
* resolve writes ``resolved_at``/``resolved_by`` to every anchor of the thread
* reopen clears them
* a reply posted after resolve inherits the resolve state
* unknown threads return 404
"""

from unittest import mock
from uuid import uuid4

import pytest
from rest_framework import status
from rest_framework.test import APIClient

from plane.db.models import (
    Issue,
    IssueCommentAnchor,
    Project,
    ProjectMember,
    User,
)


def comments_url(slug, project_id, issue_id):
    return f"/api/workspaces/{slug}/projects/{project_id}/issues/{issue_id}/comments/"


def thread_url(slug, project_id, issue_id, thread_id, action=None):
    base = f"/api/workspaces/{slug}/projects/{project_id}/issues/{issue_id}/comment-threads/{thread_id}"
    return f"{base}/{action}/" if action else f"{base}/"


@pytest.fixture(autouse=True)
def _no_activity(db):
    with (
        mock.patch("plane.app.views.issue.comment.issue_activity"),
        mock.patch("plane.app.views.issue.comment.model_activity"),
        mock.patch("plane.app.views.issue.comment.base_host", return_value="http://testserver"),
    ):
        yield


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


def _make_issue(name, project, workspace, author):
    issue = Issue(name=name, project=project, workspace=workspace, description_html="<p>Hello world from Plane</p>")
    issue.save(created_by_id=author.id)
    return issue


def _client_for(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def _post_comment(client, slug, project_id, issue_id, thread_id, comment_html="<p>Comment</p>"):
    return client.post(
        comments_url(slug, project_id, issue_id),
        {"comment_html": comment_html, "anchor": {"thread_id": thread_id, "quoted_text": "world"}},
        format="json",
    )


@pytest.fixture
def project(workspace, create_user):
    project = Project.objects.create(
        name="Comment Threads", identifier="CTR", workspace=workspace, created_by=create_user
    )
    ProjectMember.objects.create(project=project, member=create_user, workspace=workspace, role=20)
    return project


@pytest.fixture
def admin_client(create_user):
    return _client_for(create_user)


@pytest.fixture
def issue(workspace, project, create_user):
    return _make_issue("Threaded doc", project, workspace, create_user)


@pytest.mark.contract
@pytest.mark.django_db
class TestCommentThreadReplies:
    def test_reply_reuses_thread_id(self, admin_client, workspace, project, issue):
        thread_id = str(uuid4())
        root = _post_comment(admin_client, workspace.slug, project.id, issue.id, thread_id)
        assert root.status_code == status.HTTP_201_CREATED, getattr(root, "data", None)

        reply = _post_comment(admin_client, workspace.slug, project.id, issue.id, thread_id, "<p>Reply</p>")
        assert reply.status_code == status.HTTP_201_CREATED, getattr(reply, "data", None)

        anchors = IssueCommentAnchor.objects.filter(issue=issue, thread_id=thread_id)
        assert anchors.count() == 2
        assert {str(a.thread_id) for a in anchors} == {thread_id}

    def test_reply_inherits_resolve_state(self, admin_client, workspace, project, issue):
        thread_id = str(uuid4())
        _post_comment(admin_client, workspace.slug, project.id, issue.id, thread_id)
        resolve = admin_client.post(thread_url(workspace.slug, project.id, issue.id, thread_id, "resolve"))
        assert resolve.status_code == status.HTTP_200_OK, getattr(resolve, "data", None)

        reply = _post_comment(admin_client, workspace.slug, project.id, issue.id, thread_id, "<p>Late reply</p>")
        assert reply.status_code == status.HTTP_201_CREATED
        reply_anchor = IssueCommentAnchor.objects.get(comment_id=reply.data["id"])
        assert reply_anchor.resolved_at is not None


@pytest.mark.contract
@pytest.mark.django_db
class TestCommentThreadResolve:
    def test_resolve_sets_every_anchor(self, admin_client, workspace, project, issue):
        thread_id = str(uuid4())
        _post_comment(admin_client, workspace.slug, project.id, issue.id, thread_id)
        _post_comment(admin_client, workspace.slug, project.id, issue.id, thread_id, "<p>Reply</p>")

        response = admin_client.post(thread_url(workspace.slug, project.id, issue.id, thread_id, "resolve"))
        assert response.status_code == status.HTTP_200_OK, getattr(response, "data", None)

        anchors = IssueCommentAnchor.objects.filter(issue=issue, thread_id=thread_id)
        assert anchors.count() == 2
        assert all(a.resolved_at is not None for a in anchors)
        assert len(response.data) == 2

    def test_reopen_clears_every_anchor(self, admin_client, workspace, project, issue):
        thread_id = str(uuid4())
        _post_comment(admin_client, workspace.slug, project.id, issue.id, thread_id)
        _post_comment(admin_client, workspace.slug, project.id, issue.id, thread_id, "<p>Reply</p>")
        admin_client.post(thread_url(workspace.slug, project.id, issue.id, thread_id, "resolve"))

        response = admin_client.post(thread_url(workspace.slug, project.id, issue.id, thread_id, "reopen"))
        assert response.status_code == status.HTTP_200_OK, getattr(response, "data", None)

        anchors = IssueCommentAnchor.objects.filter(issue=issue, thread_id=thread_id)
        assert all(a.resolved_at is None for a in anchors)
        assert all(a.resolved_by is None for a in anchors)

    def test_unknown_thread_returns_404(self, admin_client, workspace, project, issue):
        response = admin_client.post(thread_url(workspace.slug, project.id, issue.id, str(uuid4()), "resolve"))
        assert response.status_code == status.HTTP_404_NOT_FOUND