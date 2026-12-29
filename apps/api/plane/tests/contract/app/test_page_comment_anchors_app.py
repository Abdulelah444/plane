# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Anchored comments on collaborative pages.

A page body is a Yjs document the live server owns, so the mark endpoint never
accepts a whole document: it names ranges, and the server places the wrappers in
the stored HTML mirror. These tests cover that path plus page comments and their
threads:

* a comment stores its anchor (thread id, quote, context) and returns it
* a page comment thread resolves and reopens on every comment
* a mark request inserts wrappers without touching the body's markup
* an unfindable range is reported instead of guessed
* repeating a request is harmless
* a body can only be changed through ``marks``, never by sending HTML
* private pages and other projects stay invisible, locked pages accept nothing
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


def marks_url(slug, project_id, page_id):
    return f"/api/workspaces/{slug}/projects/{project_id}/pages/{page_id}/comment-marks/"


def thread_url(slug, project_id, page_id, thread_id, action="resolve"):
    return (
        f"/api/workspaces/{slug}/projects/{project_id}/pages/{page_id}"
        f"/comment-threads/{thread_id}/{action}/"
    )


def _make_user(prefix):
    unique_id = uuid4_hex()
    user = User.objects.create(
        email=f"{prefix}-{unique_id}@plane.so",
        username=f"{prefix}_{unique_id}",
        first_name=prefix.title(),
        last_name="User",
    )
    user.set_password("test-password")
    user.save()
    return user


def uuid4_hex():
    return uuid.uuid4().hex[:8]


def _client_for(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


@pytest.fixture(autouse=True)
def _quiet_tasks():
    # Comments do not queue work today, but page saves and version tracking do;
    # keep the test focused on the responses.
    with (
        mock.patch("plane.app.views.page.base.track_page_version"),
        mock.patch("plane.app.views.page.base.page_transaction"),
    ):
        yield


@pytest.fixture
def project(workspace, create_user):
    project = Project.objects.create(
        name="Page comments", identifier="PGC", workspace=workspace, created_by=create_user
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
def client(create_user):
    return _client_for(create_user)


@pytest.mark.contract
@pytest.mark.django_db
class TestPageCommentAnchor:
    def test_comment_stores_and_returns_its_anchor(self, client, workspace, project, page):
        thread_id = str(uuid.uuid4())
        response = client.post(
            comments_url(workspace.slug, project.id, page.id),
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

        assert response.status_code == status.HTTP_201_CREATED, getattr(response, "data", None)
        comment = PageComment.objects.get(id=response.data["id"])
        assert comment.thread_id == thread_id
        assert comment.quoted_text == "Friday at noon"
        assert response.data["anchors"][0]["thread_id"] == thread_id
        assert response.data["anchors"][0]["prefix"] == "ships every "
        assert response.data["anchors"][0]["resolved_at"] is None

    def test_comment_stores_multiple_anchors(self, client, workspace, project, page):
        thread_a = str(uuid.uuid4())
        thread_b = str(uuid.uuid4())
        response = client.post(
            comments_url(workspace.slug, project.id, page.id),
            {
                "comment_html": "<p>Two quotes</p>",
                "anchors": [
                    {"thread_id": thread_a, "quoted_text": "Friday at noon"},
                    {"thread_id": thread_b, "quoted_text": "canary first"},
                ],
            },
            format="json",
        )

        assert response.status_code == status.HTTP_201_CREATED, getattr(response, "data", None)
        comment = PageComment.objects.get(id=response.data["id"])
        assert comment.thread_id == thread_a
        assert {a["thread_id"] for a in response.data["anchors"]} == {thread_a, thread_b}

    def test_plain_page_comment_has_no_anchor(self, client, workspace, project, page):
        response = client.post(
            comments_url(workspace.slug, project.id, page.id),
            {"comment_html": "<p>A note</p>"},
            format="json",
        )

        assert response.status_code == status.HTTP_201_CREATED
        assert response.data["anchors"] == []

    def test_comment_body_keeps_its_own_comment_marks(self, client, workspace, project, page):
        # A comment can itself be quoted, so its body keeps the same marks a
        # description does instead of having them stripped on write.
        inner = '<p>See <mark data-comment-thread-id="inner-thread">the rollout plan</mark> please.</p>'
        response = client.post(
            comments_url(workspace.slug, project.id, page.id),
            {"comment_html": inner},
            format="json",
        )

        assert response.status_code == status.HTTP_201_CREATED, getattr(response, "data", None)
        assert 'data-comment-thread-id="inner-thread"' in response.data["comment_html"]

    def test_too_long_quote_is_rejected(self, client, workspace, project, page):
        response = client.post(
            comments_url(workspace.slug, project.id, page.id),
            {"comment_html": "<p>Big</p>", "anchor": {"thread_id": "t", "quoted_text": "x" * 6000}},
            format="json",
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert not PageComment.objects.exists()

    def test_comments_list_in_creation_order(self, client, workspace, project, page):
        thread_id = "page-thread-1"
        for body in ("<p>first</p>", "<p>second</p>"):
            client.post(
                comments_url(workspace.slug, project.id, page.id),
                {"comment_html": body, "anchor": {"thread_id": thread_id, "quoted_text": "Friday"}},
                format="json",
            )

        response = client.get(comments_url(workspace.slug, project.id, page.id))

        assert response.status_code == status.HTTP_200_OK
        assert [c["comment_html"] for c in response.data] == ["<p>first</p>", "<p>second</p>"]
        assert {c["anchors"][0]["thread_id"] for c in response.data} == {thread_id}

    def test_private_page_of_another_user_is_invisible(self, workspace, project):
        owner = _make_user("owner")
        stranger = _make_user("stranger")
        WorkspaceMember.objects.create(workspace=workspace, member=stranger, role=15)
        ProjectMember.objects.create(project=project, member=stranger, workspace=workspace, role=15)
        private = Page.objects.create(workspace=workspace, owned_by=owner, access=Page.PRIVATE_ACCESS, name="Secret")
        ProjectPage.objects.create(workspace=workspace, project=project, page=private)

        response = _client_for(stranger).post(
            comments_url(workspace.slug, project.id, private.id),
            {"comment_html": "<p>x</p>"},
            format="json",
        )

        # Denied by the page permission class before the view, the same way the
        # page body endpoints deny it.
        assert response.status_code == status.HTTP_403_FORBIDDEN
        assert not PageComment.objects.filter(page=private).exists()

    def test_page_from_another_project_is_invisible(self, client, workspace, page):
        user = client.handler._force_user
        other = Project.objects.create(name="Other", identifier="OTH", workspace=workspace, created_by=user)
        ProjectMember.objects.create(project=other, member=user, workspace=workspace, role=20)

        response = client.post(
            comments_url(workspace.slug, other.id, page.id),
            {"comment_html": "<p>x</p>"},
            format="json",
        )

        # The page is not linked to that project, so the permission class denies.
        assert response.status_code == status.HTTP_403_FORBIDDEN
        assert not PageComment.objects.filter(page=page).exists()

    def test_locked_page_accepts_no_comment(self, client, workspace, project, page):
        page.is_locked = True
        page.save()

        response = client.post(
            comments_url(workspace.slug, project.id, page.id),
            {"comment_html": "<p>x</p>"},
            format="json",
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST


@pytest.mark.contract
@pytest.mark.django_db
class TestPageCommentThreads:
    def _thread(self, client, workspace, project, page, thread_id="page-thread-1"):
        for body in ("<p>root</p>", "<p>reply</p>"):
            response = client.post(
                comments_url(workspace.slug, project.id, page.id),
                {"comment_html": body, "anchor": {"thread_id": thread_id, "quoted_text": "Friday at noon"}},
                format="json",
            )
            assert response.status_code == status.HTTP_201_CREATED

    def test_resolve_sets_every_comment_in_the_thread(self, client, workspace, project, page):
        self._thread(client, workspace, project, page)
        thread_id = "page-thread-1"

        response = client.post(thread_url(workspace.slug, project.id, page.id, thread_id, "resolve"))

        assert response.status_code == status.HTTP_200_OK
        assert all(comment["anchors"][0]["resolved_at"] for comment in response.data)
        assert PageComment.objects.filter(page=page, thread_id=thread_id, resolved_at__isnull=False).count() == 2

    def test_reopen_clears_the_state(self, client, workspace, project, page):
        self._thread(client, workspace, project, page)
        thread_id = "page-thread-1"
        client.post(thread_url(workspace.slug, project.id, page.id, thread_id, "resolve"))

        response = client.post(thread_url(workspace.slug, project.id, page.id, thread_id, "reopen"))

        assert response.status_code == status.HTTP_200_OK
        assert all(comment["anchors"][0]["resolved_at"] is None for comment in response.data)

    def test_reply_after_resolve_stays_resolved(self, client, workspace, project, page):
        self._thread(client, workspace, project, page)
        thread_id = "page-thread-1"
        client.post(thread_url(workspace.slug, project.id, page.id, thread_id, "resolve"))

        response = client.post(
            comments_url(workspace.slug, project.id, page.id),
            {"comment_html": "<p>late reply</p>", "anchor": {"thread_id": thread_id, "quoted_text": "Friday"}},
            format="json",
        )

        assert response.status_code == status.HTTP_201_CREATED
        assert response.data["anchors"][0]["resolved_at"] is not None

    def test_unknown_thread_is_404(self, client, workspace, project, page):
        response = client.post(thread_url(workspace.slug, project.id, page.id, "nope", "resolve"))
        assert response.status_code == status.HTTP_404_NOT_FOUND


@pytest.mark.contract
@pytest.mark.django_db
class TestPageCommentDiscussion:
    """General discussion threads: unanchored comments with a server thread id."""

    def test_unanchored_comment_starts_a_thread(self, client, workspace, project, page):
        response = client.post(
            comments_url(workspace.slug, project.id, page.id),
            {"comment_html": "<p>Let's talk about the rollout.</p>"},
            format="json",
        )

        assert response.status_code == status.HTTP_201_CREATED, getattr(response, "data", None)
        comment = PageComment.objects.get(id=response.data["id"])
        assert comment.thread_id
        assert response.data["thread_id"] == comment.thread_id
        assert comment.quoted_text in (None, "")
        assert comment.extra_anchors == []
        assert response.data["anchors"] == []

    def test_reply_to_unanchored_thread_works(self, client, workspace, project, page):
        root = client.post(
            comments_url(workspace.slug, project.id, page.id),
            {"comment_html": "<p>root</p>"},
            format="json",
        )
        assert root.status_code == status.HTTP_201_CREATED
        thread_id = root.data["thread_id"]

        reply = client.post(
            comments_url(workspace.slug, project.id, page.id),
            {"comment_html": "<p>reply</p>", "thread_id": thread_id},
            format="json",
        )

        assert reply.status_code == status.HTTP_201_CREATED, getattr(reply, "data", None)
        reply_comment = PageComment.objects.get(id=reply.data["id"])
        assert reply_comment.thread_id == thread_id
        assert reply_comment.quoted_text in (None, "")
        assert reply_comment.extra_anchors == []
        assert reply.data["anchors"] == []

    def test_reply_to_another_pages_thread_is_refused(self, client, workspace, project, page, create_user):
        other_page = Page.objects.create(
            workspace=workspace,
            owned_by=create_user,
            access=Page.PUBLIC_ACCESS,
            name="Other notes",
            description_html=BODY,
        )
        ProjectPage.objects.create(workspace=workspace, project=project, page=other_page)
        root = client.post(
            comments_url(workspace.slug, project.id, other_page.id),
            {"comment_html": "<p>elsewhere</p>"},
            format="json",
        )
        assert root.status_code == status.HTTP_201_CREATED
        other_thread_id = root.data["thread_id"]

        response = client.post(
            comments_url(workspace.slug, project.id, page.id),
            {"comment_html": "<p>wrong page</p>", "thread_id": other_thread_id},
            format="json",
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert not PageComment.objects.filter(page=page).exists()

    def test_thread_id_alone_cannot_reply_to_an_anchored_thread(self, client, workspace, project, page):
        thread_id = str(uuid.uuid4())
        root = client.post(
            comments_url(workspace.slug, project.id, page.id),
            {
                "comment_html": "<p>anchored</p>",
                "anchor": {"thread_id": thread_id, "quoted_text": "Friday at noon"},
            },
            format="json",
        )
        assert root.status_code == status.HTTP_201_CREATED

        response = client.post(
            comments_url(workspace.slug, project.id, page.id),
            {"comment_html": "<p>sneaky reply</p>", "thread_id": thread_id},
            format="json",
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST

    def test_unknown_thread_id_is_refused(self, client, workspace, project, page):
        response = client.post(
            comments_url(workspace.slug, project.id, page.id),
            {"comment_html": "<p>orphan reply</p>", "thread_id": str(uuid.uuid4())},
            format="json",
        )
        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert not PageComment.objects.filter(page=page).exists()

    def test_resolve_and_reopen_work_on_a_general_thread(self, client, workspace, project, page):
        root = client.post(
            comments_url(workspace.slug, project.id, page.id),
            {"comment_html": "<p>root</p>"},
            format="json",
        )
        thread_id = root.data["thread_id"]

        resolved = client.post(thread_url(workspace.slug, project.id, page.id, thread_id, "resolve"))
        assert resolved.status_code == status.HTTP_200_OK, getattr(resolved, "data", None)
        assert resolved.data[0]["resolved_at"] is not None
        assert PageComment.objects.get(id=root.data["id"]).resolved_at is not None

        reopened = client.post(thread_url(workspace.slug, project.id, page.id, thread_id, "reopen"))
        assert reopened.status_code == status.HTTP_200_OK
        assert reopened.data[0]["resolved_at"] is None
        assert PageComment.objects.get(id=root.data["id"]).resolved_at is None

    def test_mention_markup_survives_sanitising(self, client, workspace, project, page, create_user):
        html = (
            '<p>Hey <mention-component entity_identifier="'
            f'{create_user.id}" entity_name="user_mention"></mention-component>'
            ", please review.</p>"
        )
        response = client.post(
            comments_url(workspace.slug, project.id, page.id),
            {"comment_html": html},
            format="json",
        )

        assert response.status_code == status.HTTP_201_CREATED, getattr(response, "data", None)
        assert "<mention-component" in response.data["comment_html"]
        assert f'entity_identifier="{create_user.id}"' in response.data["comment_html"]
        assert 'entity_name="user_mention"' in response.data["comment_html"]


@pytest.mark.contract
@pytest.mark.django_db
class TestPageCommentMarks:
    def test_places_the_wrapper_without_touching_the_body(self, client, workspace, project, page):
        response = client.post(
            marks_url(workspace.slug, project.id, page.id),
            {"marks": [{"thread_id": "page-thread-1", "quoted_text": "Friday at noon"}]},
            format="json",
        )

        assert response.status_code == status.HTTP_200_OK, getattr(response, "data", None)
        page.refresh_from_db()
        assert (
            '<mark data-comment-thread-id="page-thread-1">Friday at noon</mark>' in page.description_html
        )
        # Nothing but the wrapper changed: removing it gives back the body.
        assert page.description_html.replace(
            '<mark data-comment-thread-id="page-thread-1">Friday at noon</mark>', "Friday at noon"
        ) == BODY
        assert response.data["placed"] == ["page-thread-1"]
        assert response.data["unplaced"] == []

    def test_reports_a_range_it_cannot_find(self, client, workspace, project, page):
        response = client.post(
            marks_url(workspace.slug, project.id, page.id),
            {"marks": [{"thread_id": "gone", "quoted_text": "not in the page"}]},
            format="json",
        )

        assert response.status_code == status.HTTP_200_OK
        assert response.data["unplaced"] == ["gone"]
        page.refresh_from_db()
        assert page.description_html == BODY

    def test_repeating_the_request_is_harmless(self, client, workspace, project, page):
        payload = {"marks": [{"thread_id": "page-thread-1", "quoted_text": "Friday at noon"}]}
        first = client.post(marks_url(workspace.slug, project.id, page.id), payload, format="json")
        second = client.post(marks_url(workspace.slug, project.id, page.id), payload, format="json")

        assert first.data["description_html"] == second.data["description_html"]
        page.refresh_from_db()
        assert page.description_html.count("data-comment-thread-id") == 1

    def test_two_threads_can_be_placed_in_one_request(self, client, workspace, project, page):
        response = client.post(
            marks_url(workspace.slug, project.id, page.id),
            {
                "marks": [
                    {"thread_id": "t-1", "quoted_text": "release train"},
                    {"thread_id": "t-2", "quoted_text": "canary first"},
                ]
            },
            format="json",
        )

        assert response.status_code == status.HTTP_200_OK
        assert sorted(response.data["placed"]) == ["t-1", "t-2"]

    def test_whole_html_is_refused_on_a_collaborative_body(self, client, workspace, project, page):
        response = client.patch(
            marks_url(workspace.slug, project.id, page.id),
            {"description_html": "<p>Rewritten</p>"},
            format="json",
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        page.refresh_from_db()
        assert page.description_html == BODY

    def test_marks_must_be_a_list(self, client, workspace, project, page):
        response = client.post(marks_url(workspace.slug, project.id, page.id), {"marks": "Friday"}, format="json")
        assert response.status_code == status.HTTP_400_BAD_REQUEST

    def test_a_thread_id_may_not_break_out_of_the_attribute(self, client, workspace, project, page):
        response = client.post(
            marks_url(workspace.slug, project.id, page.id),
            {"marks": [{"thread_id": 'a" onmouseover="x', "quoted_text": "Friday"}]},
            format="json",
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        page.refresh_from_db()
        assert "onmouseover" not in page.description_html

    def test_locked_page_refuses_marks(self, client, workspace, project, page):
        page.is_locked = True
        page.save()

        response = client.post(
            marks_url(workspace.slug, project.id, page.id),
            {"marks": [{"thread_id": "t", "quoted_text": "Friday"}]},
            format="json",
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        page.refresh_from_db()
        assert "data-comment-thread-id" not in page.description_html

    def test_private_page_of_another_user_is_invisible(self, workspace, project):
        owner = _make_user("marks-owner")
        stranger = _make_user("marks-stranger")
        WorkspaceMember.objects.create(workspace=workspace, member=stranger, role=15)
        ProjectMember.objects.create(project=project, member=stranger, workspace=workspace, role=15)
        private = Page.objects.create(
            workspace=workspace, owned_by=owner, access=Page.PRIVATE_ACCESS, name="Secret", description_html=BODY
        )
        ProjectPage.objects.create(workspace=workspace, project=project, page=private)

        response = _client_for(stranger).post(
            marks_url(workspace.slug, project.id, private.id),
            {"marks": [{"thread_id": "t", "quoted_text": "Friday"}]},
            format="json",
        )

        assert response.status_code == status.HTTP_403_FORBIDDEN
        private.refresh_from_db()
        assert private.description_html == BODY
