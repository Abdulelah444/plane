# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Spot comments on collaborative pages.

A spot comment anchors to the caret position (no selected text): the thread
carries ``anchor_kind="spot"`` with a bounded prefix/suffix context, and the
page body stores a zero-width ``<comment-spot data-comment-thread-id>`` marker
between prefix and suffix. These tests cover:

* a range comment and a spot comment both store their anchor kind and return it
  in the serializer's ``anchors``
* the spot marker lands between prefix and suffix, and a repeat is harmless
* a reply reuses the spot thread id (no second marker), and another page's
  spot thread is refused
* ``list_threads`` on a page reports range, spot and legacy general threads
* resolve/reopen works on a spot thread
* the mark endpoint accepts the spot mark shape and reports placed/unplaced
"""

import uuid
from unittest import mock

import pytest
from rest_framework import status
from rest_framework.test import APIClient

from plane.db.models import Page, PageComment, Project, ProjectMember, ProjectPage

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


def _client_for(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


@pytest.fixture(autouse=True)
def _quiet_tasks():
    with (
        mock.patch("plane.app.views.page.base.track_page_version"),
        mock.patch("plane.app.views.page.base.page_transaction"),
    ):
        yield


@pytest.fixture
def project(workspace, create_user):
    project = Project.objects.create(
        name="Page spots", identifier="PGS", workspace=workspace, created_by=create_user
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
class TestSpotCommentCreate:
    def test_range_and_spot_comments_store_their_kind(self, client, workspace, project, page):
        range_id = str(uuid.uuid4())
        spot_id = str(uuid.uuid4())

        range_response = client.post(
            comments_url(workspace.slug, project.id, page.id),
            {
                "comment_html": "<p>Range</p>",
                "anchor": {
                    "kind": "range",
                    "thread_id": range_id,
                    "quoted_text": "Friday at noon",
                    "prefix": "ships every ",
                    "suffix": " and rolls",
                },
            },
            format="json",
        )
        spot_response = client.post(
            comments_url(workspace.slug, project.id, page.id),
            {
                "comment_html": "<p>Spot</p>",
                "anchor": {
                    "kind": "spot",
                    "thread_id": spot_id,
                    "prefix": "ships every ",
                    "suffix": " and rolls",
                },
            },
            format="json",
        )

        assert range_response.status_code == status.HTTP_201_CREATED, range_response.data
        assert spot_response.status_code == status.HTTP_201_CREATED, spot_response.data

        range_comment = PageComment.objects.get(id=range_response.data["id"])
        assert range_comment.anchor_kind == "range"
        assert range_comment.quoted_text == "Friday at noon"

        spot_comment = PageComment.objects.get(id=spot_response.data["id"])
        assert spot_comment.anchor_kind == "spot"
        assert spot_comment.thread_id == spot_id
        assert spot_comment.quoted_text == ""
        assert spot_comment.anchor_prefix == "ships every "
        assert spot_comment.anchor_suffix == " and rolls"

        spot_anchor = spot_response.data["anchors"][0]
        assert spot_anchor["kind"] == "spot"
        assert spot_anchor["thread_id"] == spot_id
        assert spot_anchor["quoted_text"] == ""
        assert spot_anchor["prefix"] == "ships every "
        assert spot_anchor["suffix"] == " and rolls"
        assert spot_anchor["resolved_at"] is None

    def test_spot_anchor_without_context_is_refused(self, client, workspace, project, page):
        response = client.post(
            comments_url(workspace.slug, project.id, page.id),
            {"comment_html": "<p>Spot</p>", "anchor": {"kind": "spot", "thread_id": str(uuid.uuid4())}},
            format="json",
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert not PageComment.objects.exists()

    def test_spot_marker_lands_between_prefix_and_suffix(self, client, workspace, project, page):
        thread_id = str(uuid.uuid4())
        response = client.post(
            comments_url(workspace.slug, project.id, page.id),
            {
                "comment_html": "<p>Spot</p>",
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

        page.refresh_from_db()
        marker = f'<comment-spot data-comment-thread-id="{thread_id}"></comment-spot>'
        assert marker in page.description_html
        assert f"ships every {marker}Friday at noon and rolls" in page.description_html

    def test_spot_marker_repeat_is_harmless(self, client, workspace, project, page):
        thread_id = str(uuid.uuid4())
        payload = {
            "marks": [
                {
                    "thread_id": thread_id,
                    "kind": "spot",
                    "prefix": "ships every ",
                    "suffix": " and rolls",
                }
            ]
        }
        first = client.post(marks_url(workspace.slug, project.id, page.id), payload, format="json")
        second = client.post(marks_url(workspace.slug, project.id, page.id), payload, format="json")

        assert first.status_code == status.HTTP_200_OK, first.data
        assert second.status_code == status.HTTP_200_OK, second.data
        assert first.data["description_html"] == second.data["description_html"]
        assert second.data["placed"] == [thread_id]
        assert first.data["description_html"].count(f'data-comment-thread-id="{thread_id}"') == 1

    def test_spot_mark_falls_back_to_end_when_context_is_gone(self, client, workspace, project, page):
        thread_id = "spot-gone"
        response = client.post(
            marks_url(workspace.slug, project.id, page.id),
            {"marks": [{"thread_id": thread_id, "kind": "spot", "prefix": "not in the page", "suffix": "either"}]},
            format="json",
        )

        assert response.status_code == status.HTTP_200_OK
        assert response.data["placed"] == [thread_id]
        assert f'<comment-spot data-comment-thread-id="{thread_id}"></comment-spot>' in response.data[
            "description_html"
        ]
        assert response.data["description_html"].endswith(
            f'<comment-spot data-comment-thread-id="{thread_id}"></comment-spot></p>'
        )

    def test_spot_mark_reports_unplaced_when_nothing_can_place_it(self, client, workspace, project, page):
        # A spot with neither prefix nor suffix is malformed and refused.
        response = client.post(
            marks_url(workspace.slug, project.id, page.id),
            {"marks": [{"thread_id": "bad", "kind": "spot"}]},
            format="json",
        )
        assert response.status_code == status.HTTP_400_BAD_REQUEST


@pytest.mark.contract
@pytest.mark.django_db
class TestSpotThreads:
    def _create_spot(self, client, workspace, project, page, thread_id, prefix="ships every ", suffix=" and rolls"):
        return client.post(
            comments_url(workspace.slug, project.id, page.id),
            {
                "comment_html": "<p>Spot</p>",
                "anchor": {
                    "kind": "spot",
                    "thread_id": thread_id,
                    "prefix": prefix,
                    "suffix": suffix,
                },
            },
            format="json",
        )

    def test_reply_reuses_the_spot_thread_id(self, client, workspace, project, page):
        thread_id = str(uuid.uuid4())
        root = self._create_spot(client, workspace, project, page, thread_id)
        assert root.status_code == status.HTTP_201_CREATED

        # The range rule: a reply names the same thread id and repeats the
        # anchor context; it reuses the thread_id and does not add a second
        # spot marker.
        reply = client.post(
            comments_url(workspace.slug, project.id, page.id),
            {
                "comment_html": "<p>Reply</p>",
                "anchor": {
                    "kind": "spot",
                    "thread_id": thread_id,
                    "prefix": "ships every ",
                    "suffix": " and rolls",
                },
            },
            format="json",
        )

        assert reply.status_code == status.HTTP_201_CREATED, getattr(reply, "data", None)
        reply_comment = PageComment.objects.get(id=reply.data["id"])
        assert reply_comment.thread_id == thread_id
        assert reply_comment.anchor_kind == "spot"
        assert reply_comment.anchor_prefix == "ships every "
        assert reply_comment.anchor_suffix == " and rolls"
        assert reply_comment.quoted_text == ""
        assert reply.data["anchors"][0]["kind"] == "spot"

        page.refresh_from_db()
        assert page.description_html.count(f'data-comment-thread-id="{thread_id}"') == 1

    def test_thread_id_only_reply_reuses_the_spot_anchor(self, client, workspace, project, page):
        thread_id = str(uuid.uuid4())
        root = self._create_spot(client, workspace, project, page, thread_id)
        assert root.status_code == status.HTTP_201_CREATED

        reply = client.post(
            comments_url(workspace.slug, project.id, page.id),
            {"comment_html": "<p>Reply</p>", "thread_id": thread_id},
            format="json",
        )
        assert reply.status_code == status.HTTP_201_CREATED, getattr(reply, "data", None)
        reply_comment = PageComment.objects.get(id=reply.data["id"])
        assert reply_comment.thread_id == thread_id
        assert reply_comment.anchor_kind == "spot"
        assert reply.data["anchors"][0]["kind"] == "spot"

    def test_reply_to_another_pages_spot_thread_is_refused(self, client, workspace, project, page, create_user):
        other_page = Page.objects.create(
            workspace=workspace,
            owned_by=create_user,
            access=Page.PUBLIC_ACCESS,
            name="Other notes",
            description_html=BODY,
        )
        ProjectPage.objects.create(workspace=workspace, project=project, page=other_page)
        thread_id = str(uuid.uuid4())
        root = self._create_spot(client, workspace, project, other_page, thread_id)
        assert root.status_code == status.HTTP_201_CREATED

        # A spot reply naming the other page's thread must be refused, not
        # silently create a new spot marker here.
        response = client.post(
            comments_url(workspace.slug, project.id, page.id),
            {
                "comment_html": "<p>Wrong page</p>",
                "anchor": {
                    "kind": "spot",
                    "thread_id": thread_id,
                    "prefix": "ships every ",
                    "suffix": " and rolls",
                },
            },
            format="json",
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert not PageComment.objects.filter(page=page).exists()

    def test_resolve_and_reopen_a_spot_thread(self, client, workspace, project, page):
        thread_id = str(uuid.uuid4())
        root = self._create_spot(client, workspace, project, page, thread_id)
        assert root.status_code == status.HTTP_201_CREATED

        resolved = client.post(thread_url(workspace.slug, project.id, page.id, thread_id, "resolve"))
        assert resolved.status_code == status.HTTP_200_OK, getattr(resolved, "data", None)
        assert resolved.data[0]["resolved_at"] is not None
        assert PageComment.objects.get(id=root.data["id"]).resolved_at is not None

        reopened = client.post(thread_url(workspace.slug, project.id, page.id, thread_id, "reopen"))
        assert reopened.status_code == status.HTTP_200_OK
        assert reopened.data[0]["resolved_at"] is None
        assert PageComment.objects.get(id=root.data["id"]).resolved_at is None


@pytest.mark.contract
@pytest.mark.django_db
class TestSpotThreadListing:
    def test_list_threads_shows_range_spot_and_legacy_general(self, workspace, project, page, create_user):
        from plane.utils.copilot.tools.comments import _page_thread_entries, _page_thread_summary

        range_id = str(uuid.uuid4())
        spot_id = str(uuid.uuid4())
        client = _client_for(create_user)
        range_root = client.post(
            comments_url(workspace.slug, project.id, page.id),
            {
                "comment_html": "<p>Range</p>",
                "anchor": {"thread_id": range_id, "quoted_text": "Friday at noon"},
            },
            format="json",
        )
        assert range_root.status_code == status.HTTP_201_CREATED
        spot_root = client.post(
            comments_url(workspace.slug, project.id, page.id),
            {
                "comment_html": "<p>Spot</p>",
                "anchor": {
                    "kind": "spot",
                    "thread_id": spot_id,
                    "prefix": "ships every ",
                    "suffix": " and rolls",
                },
            },
            format="json",
        )
        assert spot_root.status_code == status.HTTP_201_CREATED
        # A legacy general thread: created with no anchor / no context.
        legacy = PageComment.objects.create(
            page=page,
            actor=create_user,
            comment_html="<p>Legacy</p>",
            thread_id=str(uuid.uuid4()),
            anchor_kind=None,
            quoted_text="",
        )

        groups = _page_thread_entries(page)
        summaries = {
            tid: _page_thread_summary(tid, group) for tid, group in groups.items()
        }

        range_summary = summaries[range_id]
        assert range_summary["anchored"] is True
        assert range_summary["spot"] is False
        assert range_summary["quoted_text"] == "Friday at noon"
        assert range_summary["resolved"] is False
        assert range_summary["comment_count"] == 1

        spot_summary = summaries[spot_id]
        assert spot_summary["anchored"] is True
        assert spot_summary["spot"] is True
        assert spot_summary["quoted_text"] is None
        assert spot_summary["resolved"] is False
        assert spot_summary["comment_count"] == 1
        assert spot_summary["participants"]

        legacy_summary = summaries[legacy.thread_id]
        assert legacy_summary["anchored"] is False
        assert legacy_summary["spot"] is False
        assert legacy_summary["quoted_text"] is None
        assert legacy_summary["comment_count"] == 1

    def test_list_threads_tool_runs_for_page(self, workspace, project, page, create_user):
        from plane.utils.ai_copilot import execute_action, run_read_tool

        with mock.patch("plane.utils.copilot.tools.pages._sync_page_mark_with_live"):
            result = execute_action(
                create_user,
                workspace.slug,
                "add_page_comment",
                {
                    "project_id": str(project.id),
                    "page_id": str(page.id),
                    "comment_html": "<p>Spot</p>",
                    "kind": "spot",
                    "prefix": "ships every ",
                    "suffix": " and rolls",
                },
            )
        assert "error" not in result, result
        assert result["anchored"] is True
        assert result["anchor_kind"] == "spot"
        assert result["placed"] is True
        thread_id = result["thread_id"]
        page.refresh_from_db()
        assert f'<comment-spot data-comment-thread-id="{thread_id}"></comment-spot>' in page.description_html

        listed = run_read_tool(
            create_user,
            workspace.slug,
            "list_threads",
            {"project_id": str(project.id), "target_kind": "page", "page_id": str(page.id)},
        )
        assert "error" not in listed, listed
        thread = next(t for t in listed["threads"] if t["thread_id"] == thread_id)
        assert thread["anchored"] is True
        assert thread["spot"] is True
        assert thread["quoted_text"] is None

        reply = execute_action(
            create_user,
            workspace.slug,
            "reply_to_thread",
            {
                "project_id": str(project.id),
                "target_kind": "page",
                "page_id": str(page.id),
                "thread_id": thread_id,
                "comment_html": "<p>reply</p>",
            },
        )
        assert "error" not in reply, reply
        reply_comment = PageComment.objects.get(pk=reply["id"])
        assert reply_comment.anchor_kind == "spot"
        assert reply_comment.anchor_prefix == "ships every "
        assert reply_comment.anchor_suffix == " and rolls"


@pytest.mark.contract
@pytest.mark.django_db
class TestPageCommentEdit:
    def _create(self, client, workspace, project, page):
        response = client.post(
            comments_url(workspace.slug, project.id, page.id),
            {
                "comment_html": "<p>Original</p>",
                "anchor": {
                    "kind": "spot",
                    "thread_id": str(uuid.uuid4()),
                    "prefix": "ships every ",
                    "suffix": " and rolls",
                },
            },
            format="json",
        )
        assert response.status_code == status.HTTP_201_CREATED, getattr(response, "data", None)
        return response.data["id"]

    def test_author_edits_the_body_and_the_anchor_stays(self, client, workspace, project, page):
        comment_id = self._create(client, workspace, project, page)
        with mock.patch("plane.app.views.page.comment.page_comment_notifications.delay") as notify:
            response = client.patch(
                f"{comments_url(workspace.slug, project.id, page.id)}{comment_id}/",
                {"comment_html": "<p>Edited body</p>", "quoted_text": "ignored"},
                format="json",
            )
        assert response.status_code == status.HTTP_200_OK, getattr(response, "data", None)
        comment = PageComment.objects.get(id=comment_id)
        assert comment.comment_html == "<p>Edited body</p>"
        assert comment.comment_stripped == "Edited body"
        assert comment.edited_at is not None
        # The anchor was not touched by an edit.
        assert comment.anchor_kind == "spot"
        assert comment.anchor_prefix == "ships every "
        assert response.data["anchors"][0]["kind"] == "spot"
        notify.assert_called_once()
        assert notify.call_args.kwargs["is_edit"] is True

    def test_another_user_cannot_edit(self, client, workspace, project, page, create_user):
        from plane.db.models import User, WorkspaceMember

        comment_id = self._create(client, workspace, project, page)
        unique = uuid.uuid4().hex[:8]
        other = User.objects.create(email=f"other-{unique}@plane.so", username=f"other_{unique}", display_name="Other")
        WorkspaceMember.objects.create(workspace=workspace, member=other, role=15)
        ProjectMember.objects.create(project=project, member=other, role=15, is_active=True)
        other_client = _client_for(other)

        response = other_client.patch(
            f"{comments_url(workspace.slug, project.id, page.id)}{comment_id}/",
            {"comment_html": "<p>Hijack</p>"},
            format="json",
        )
        assert response.status_code == status.HTTP_403_FORBIDDEN
        assert PageComment.objects.get(id=comment_id).comment_html == "<p>Original</p>"

    def test_edit_does_not_change_a_comment_on_a_locked_page(self, client, workspace, project, page):
        comment_id = self._create(client, workspace, project, page)
        page.is_locked = True
        page.save(update_fields=["is_locked"])

        response = client.patch(
            f"{comments_url(workspace.slug, project.id, page.id)}{comment_id}/",
            {"comment_html": "<p>Nope</p>"},
            format="json",
        )
        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert PageComment.objects.get(id=comment_id).comment_html == "<p>Original</p>"
