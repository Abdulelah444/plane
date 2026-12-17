# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Anchored comments on work item descriptions.

Covers:
* creating an ordinary comment together with an anchor record
* the mark-only description endpoint (adds/removes comment marks, never content)
* permissions: comment-level roles can anchor, but still cannot change content
* guest and cross-project scoping rules
"""

from unittest import mock
from uuid import uuid4

import pytest
from rest_framework import status
from rest_framework.test import APIClient

from plane.db.models import (
    Issue,
    IssueComment,
    IssueCommentAnchor,
    Project,
    ProjectMember,
    User,
    WorkspaceMember,
)


def comments_url(slug, project_id, issue_id):
    return f"/api/workspaces/{slug}/projects/{project_id}/issues/{issue_id}/comments/"


def marks_url(slug, project_id, issue_id):
    return f"/api/workspaces/{slug}/projects/{project_id}/issues/{issue_id}/description/comment-marks/"


def issue_url(slug, project_id, issue_id):
    return f"/api/workspaces/{slug}/projects/{project_id}/issues/{issue_id}/"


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


def _make_issue(name, project, workspace, author, description_html="<p>Hello world from Plane</p>"):
    issue = Issue(name=name, project=project, workspace=workspace, description_html=description_html)
    issue.save(created_by_id=author.id)
    return issue


def _client_for(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


@pytest.fixture
def project(workspace, create_user):
    project = Project.objects.create(
        name="Anchored Comments", identifier="ANC", workspace=workspace, created_by=create_user
    )
    ProjectMember.objects.create(project=project, member=create_user, workspace=workspace, role=20)
    return project


@pytest.fixture
def admin_client(create_user):
    return _client_for(create_user)


@pytest.fixture
def issue(workspace, project, create_user):
    return _make_issue("Description doc", project, workspace, create_user)


@pytest.mark.contract
@pytest.mark.django_db
class TestAnchoredCommentCreate:
    def test_comment_create_stores_anchor_and_returns_it(self, admin_client, workspace, project, issue):
        thread_id = str(uuid4())
        response = admin_client.post(
            comments_url(workspace.slug, project.id, issue.id),
            {
                "comment_html": "<p>Clarify this</p>",
                "anchor": {
                    "thread_id": thread_id,
                    "quoted_text": "world",
                    "prefix": "Hello ",
                    "suffix": " from Plane",
                },
            },
            format="json",
        )

        assert response.status_code == status.HTTP_201_CREATED, getattr(response, "data", None)
        comment = IssueComment.objects.get(id=response.data["id"])
        anchor = IssueCommentAnchor.objects.get(comment=comment)
        assert str(anchor.thread_id) == thread_id
        assert anchor.quoted_text == "world"
        assert anchor.prefix == "Hello "
        assert anchor.suffix == " from Plane"
        assert anchor.issue_id == issue.id
        assert response.data["anchors"][0]["thread_id"] == thread_id
        assert response.data["anchors"][0]["quoted_text"] == "world"

    def test_comment_create_stores_multiple_anchors(self, admin_client, workspace, project, issue):
        thread_a = str(uuid4())
        thread_b = str(uuid4())
        response = admin_client.post(
            comments_url(workspace.slug, project.id, issue.id),
            {
                "comment_html": "<p>Two quotes</p>",
                "anchors": [
                    {"thread_id": thread_a, "quoted_text": "world"},
                    {"thread_id": thread_b, "quoted_text": "Plane"},
                ],
            },
            format="json",
        )

        assert response.status_code == status.HTTP_201_CREATED, getattr(response, "data", None)
        anchors = IssueCommentAnchor.objects.filter(comment_id=response.data["id"])
        assert anchors.count() == 2
        assert sorted(str(anchor.thread_id) for anchor in anchors) == sorted([thread_a, thread_b])
        assert sorted(anchor["thread_id"] for anchor in response.data["anchors"]) == sorted([thread_a, thread_b])

    def test_plain_comment_still_works_without_anchor(self, admin_client, workspace, project, issue):
        response = admin_client.post(
            comments_url(workspace.slug, project.id, issue.id),
            {"comment_html": "<p>Plain comment</p>"},
            format="json",
        )

        assert response.status_code == status.HTTP_201_CREATED
        assert not IssueCommentAnchor.objects.filter(comment_id=response.data["id"]).exists()
        assert response.data["anchors"] == []

    def test_invalid_anchor_is_rejected_without_creating_comment(self, admin_client, workspace, project, issue):
        response = admin_client.post(
            comments_url(workspace.slug, project.id, issue.id),
            {"comment_html": "<p>Bad</p>", "anchor": {"thread_id": str(uuid4()), "quoted_text": ""}},
            format="json",
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert not IssueComment.objects.filter(issue=issue).exists()


@pytest.mark.contract
@pytest.mark.django_db
class TestDescriptionCommentMarksEndpoint:
    def test_adds_comment_mark_without_changing_content(self, admin_client, workspace, project, issue):
        thread_id = str(uuid4())
        marked_html = (
            f'<p>Hello <mark data-comment-thread-id="{thread_id}">world</mark> from Plane</p>'
        )
        response = admin_client.patch(
            marks_url(workspace.slug, project.id, issue.id),
            {"description_html": marked_html},
            format="json",
        )

        assert response.status_code == status.HTTP_200_OK, getattr(response, "data", None)
        issue.refresh_from_db()
        assert issue.description_html == marked_html
        assert issue.description_stripped == "Hello world from Plane"

    def test_removes_comment_mark(self, admin_client, workspace, project, create_user):
        thread_id = str(uuid4())
        issue = _make_issue(
            "Marked doc",
            project,
            workspace,
            create_user,
            description_html=f'<p>Hello <mark data-comment-thread-id="{thread_id}">world</mark> from Plane</p>',
        )

        response = admin_client.patch(
            marks_url(workspace.slug, project.id, issue.id),
            {"description_html": "<p>Hello world from Plane</p>"},
            format="json",
        )

        assert response.status_code == status.HTTP_200_OK, getattr(response, "data", None)
        issue.refresh_from_db()
        assert issue.description_html == "<p>Hello world from Plane</p>"

    @pytest.mark.parametrize(
        "changed_html",
        [
            "<p>Hello there from Plane</p>",
            "<p>Hello world</p>",
            "<p>Hello <strong>world</strong> from Plane</p>",
            "<p>Hello <mark>world</mark> from Plane</p>",
            '<p>Hello <span data-comment-thread-id="t">world</span> from Plane</p>',
        ],
    )
    def test_rejects_any_content_change(self, admin_client, workspace, project, issue, changed_html):
        response = admin_client.patch(
            marks_url(workspace.slug, project.id, issue.id),
            {"description_html": changed_html},
            format="json",
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        issue.refresh_from_db()
        assert issue.description_html == "<p>Hello world from Plane</p>"

    def test_requires_description_html(self, admin_client, workspace, project, issue):
        response = admin_client.patch(
            marks_url(workspace.slug, project.id, issue.id),
            {"description_html": None},
            format="json",
        )
        assert response.status_code == status.HTTP_400_BAD_REQUEST

    def test_places_a_range_named_by_marks(self, admin_client, workspace, project, issue):
        thread_id = str(uuid4())
        response = admin_client.post(
            marks_url(workspace.slug, project.id, issue.id),
            {"marks": [{"thread_id": thread_id, "quoted_text": "world"}]},
            format="json",
        )

        assert response.status_code == status.HTTP_200_OK, getattr(response, "data", None)
        assert response.data["placed"] == [thread_id]
        issue.refresh_from_db()
        assert f'<mark data-comment-thread-id="{thread_id}">world</mark>' in issue.description_html

    def test_marks_report_a_range_they_cannot_find(self, admin_client, workspace, project, issue):
        response = admin_client.post(
            marks_url(workspace.slug, project.id, issue.id),
            {"marks": [{"thread_id": "t", "quoted_text": "not here"}]},
            format="json",
        )

        assert response.status_code == status.HTTP_200_OK
        assert response.data["unplaced"] == ["t"]
        issue.refresh_from_db()
        assert issue.description_html == "<p>Hello world from Plane</p>"

    def test_rejects_cross_project_issue(self, admin_client, workspace, issue):
        other_owner = _make_user("other")
        WorkspaceMember.objects.create(workspace=workspace, member=other_owner, role=20)
        other_project = Project.objects.create(
            name="Other", identifier="OTH", workspace=workspace, created_by=other_owner
        )
        ProjectMember.objects.create(project=other_project, member=other_owner, workspace=workspace, role=20)
        other_issue = _make_issue("Other issue", other_project, workspace, other_owner)

        # `issue` is requested so the fixture is materialised; the other project
        # is built from the same workspace.
        assert issue.project_id != other_project.id

        response = admin_client.patch(
            marks_url(workspace.slug, other_project.id, other_issue.id),
            {"description_html": "<p>Hello world from Plane</p>"},
            format="json",
        )

        assert response.status_code in (status.HTTP_403_FORBIDDEN, status.HTTP_404_NOT_FOUND)


@pytest.mark.contract
@pytest.mark.django_db
class TestCommentOnlyUserAnchoring:
    @pytest.fixture
    def guest(self, workspace, project):
        project.guest_view_all_features = True
        project.save(update_fields=["guest_view_all_features"])
        user = _make_user("guest")
        WorkspaceMember.objects.create(workspace=workspace, member=user, role=5)
        ProjectMember.objects.create(project=project, member=user, workspace=workspace, role=5)
        return user

    def test_guest_can_anchor_comment_and_mark_without_editing_content(
        self, guest, workspace, project, issue
    ):
        client = _client_for(guest)
        thread_id = str(uuid4())

        comment_response = client.post(
            comments_url(workspace.slug, project.id, issue.id),
            {
                "comment_html": "<p>Guest note</p>",
                "anchor": {"thread_id": thread_id, "quoted_text": "world"},
            },
            format="json",
        )
        assert comment_response.status_code == status.HTTP_201_CREATED, getattr(comment_response, "data", None)

        marked_html = f'<p>Hello <mark data-comment-thread-id="{thread_id}">world</mark> from Plane</p>'
        mark_response = client.patch(
            marks_url(workspace.slug, project.id, issue.id),
            {"description_html": marked_html},
            format="json",
        )
        assert mark_response.status_code == status.HTTP_200_OK, getattr(mark_response, "data", None)
        issue.refresh_from_db()
        assert issue.description_html == marked_html

        # The same user cannot edit the work item description through the issue endpoint.
        edit_response = client.patch(
            issue_url(workspace.slug, project.id, issue.id),
            {"description_html": "<p>Rewritten</p>"},
            format="json",
        )
        assert edit_response.status_code in (status.HTTP_400_BAD_REQUEST, status.HTTP_403_FORBIDDEN)

        # Nor can they smuggle a content change through the mark endpoint.
        bad_response = client.patch(
            marks_url(workspace.slug, project.id, issue.id),
            {"description_html": "<p>Rewritten</p>"},
            format="json",
        )
        assert bad_response.status_code == status.HTTP_400_BAD_REQUEST
        issue.refresh_from_db()
        assert issue.description_html == marked_html

    def test_restricted_guest_cannot_mark_foreign_issue(self, workspace, project, issue):
        project.guest_view_all_features = False
        project.save(update_fields=["guest_view_all_features"])
        guest = _make_user("restricted")
        WorkspaceMember.objects.create(workspace=workspace, member=guest, role=5)
        ProjectMember.objects.create(project=project, member=guest, workspace=workspace, role=5)

        response = _client_for(guest).patch(
            marks_url(workspace.slug, project.id, issue.id),
            {"description_html": "<p>Hello world from Plane</p>"},
            format="json",
        )

        assert response.status_code == status.HTTP_403_FORBIDDEN
