# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""End-to-end page comment contract tying the API model to the copilot thread list.

Covers the card-4 acceptance path:

* a spot comment created through the comments API surfaces in ``list_threads``
  and resolves/reopens through the thread endpoint;
* a copilot ``add_page_comment`` with a quote still writes the highlight mark
  in the page body and queues a notification;
* a legacy general thread (no anchor) still reads through ``list_threads``.
"""

import uuid
from unittest import mock

import pytest
from rest_framework import status
from rest_framework.test import APIClient

from plane.bgtasks.page_notification_task import page_comment_notifications
from plane.db.models import Notification, Page, PageComment, Project, ProjectMember, ProjectPage
from plane.utils.ai_copilot import execute_action, run_read_tool

BODY = "<p>The release train ships every Friday at noon and rolls out to canary first.</p>"


def comments_url(slug, project_id, page_id):
    return f"/api/workspaces/{slug}/projects/{project_id}/pages/{page_id}/comments/"


def thread_url(slug, project_id, page_id, thread_id, action="resolve"):
    return (
        f"/api/workspaces/{slug}/projects/{project_id}/pages/{page_id}"
        f"/comment-threads/{thread_id}/{action}/"
    )


def _client(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def _mentionable(workspace, project):
    from plane.db.models import User, WorkspaceMember

    unique = uuid.uuid4().hex[:8]
    user = User.objects.create(
        email=f"reviewer-{unique}@plane.so",
        username=f"reviewer_{unique}",
        display_name="Reviewer",
    )
    WorkspaceMember.objects.create(workspace=workspace, member=user, role=15)
    ProjectMember.objects.create(project=project, member=user, role=15, is_active=True)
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
    project = Project.objects.create(name="Page e2e", identifier="PGE", workspace=workspace, created_by=create_user)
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


@pytest.mark.contract
@pytest.mark.django_db
class TestPageCommentEndToEnd:
    def test_spot_comment_surfaces_in_list_threads_and_resolves(self, workspace, project, page, create_user):
        client = _client(create_user)
        thread_id = str(uuid.uuid4())
        created = client.post(
            comments_url(workspace.slug, project.id, page.id),
            {
                "comment_html": "<p>Spot note</p>",
                "anchor": {
                    "kind": "spot",
                    "thread_id": thread_id,
                    "prefix": "ships every ",
                    "suffix": " and rolls",
                },
            },
            format="json",
        )
        assert created.status_code == status.HTTP_201_CREATED, getattr(created, "data", None)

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
        assert thread["resolved"] is False

        resolved = client.post(thread_url(workspace.slug, project.id, page.id, thread_id, "resolve"))
        assert resolved.status_code == status.HTTP_200_OK, getattr(resolved, "data", None)
        assert resolved.data[0]["resolved_at"] is not None

        after = run_read_tool(
            create_user,
            workspace.slug,
            "list_threads",
            {"project_id": str(project.id), "target_kind": "page", "page_id": str(page.id)},
        )
        thread = next(t for t in after["threads"] if t["thread_id"] == thread_id)
        assert thread["resolved"] is True

    def test_copilot_add_page_comment_with_a_quote_writes_the_mark_and_notifies(
        self, workspace, project, page, create_user
    ):
        mentioned = _mentionable(workspace, project)

        with mock.patch("plane.utils.copilot.tools.pages._sync_page_mark_with_live"):
            result = execute_action(
                create_user,
                workspace.slug,
                "add_page_comment",
                {
                    "project_id": str(project.id),
                    "page_id": str(page.id),
                    "comment_html": "<p>Which Friday?</p>",
                    "quoted_text": "Friday at noon",
                    "mentions": ["Reviewer"],
                },
            )
        assert "error" not in result, result
        assert result["anchored"] is True
        assert result["placed"] is True

        page.refresh_from_db()
        assert f'<mark data-comment-thread-id="{result["thread_id"]}">Friday at noon</mark>' in page.description_html

        comment = PageComment.objects.get(pk=result["id"])
        page_comment_notifications(
            page_id=str(page.id),
            project_id=str(project.id),
            comment_id=str(comment.id),
            thread_id=comment.thread_id,
            actor_id=str(create_user.id),
            comment_html=comment.comment_html,
            old_comment_html=None,
            is_edit=False,
        )
        assert Notification.objects.filter(
            receiver=mentioned,
            entity_name="page",
            entity_identifier=page.id,
            data__type="page_comment_mention",
        ).exists()

    def test_a_legacy_general_thread_cannot_be_created(self, workspace, project, page, create_user):
        # The legacy general kind (anchor_kind NULL) was removed by migration
        # 0194; the database now refuses a row that is neither range nor spot.
        from django.db import IntegrityError, transaction

        with pytest.raises(IntegrityError), transaction.atomic():
            PageComment.objects.create(
                page=page,
                actor=create_user,
                comment_html="<p>Legacy discussion</p>",
                thread_id=str(uuid.uuid4()),
                anchor_kind=None,
                quoted_text="",
            )

    def test_a_range_and_a_spot_thread_both_list(self, workspace, project, page, create_user):
        with mock.patch("plane.utils.copilot.tools.pages._sync_page_mark_with_live"):
            execute_action(
                create_user,
                workspace.slug,
                "add_page_comment",
                {
                    "project_id": str(project.id),
                    "page_id": str(page.id),
                    "comment_html": "<p>Range</p>",
                    "quoted_text": "Friday at noon",
                },
            )
            execute_action(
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
        listed = run_read_tool(
            create_user,
            workspace.slug,
            "list_threads",
            {"project_id": str(project.id), "target_kind": "page", "page_id": str(page.id)},
        )
        assert "error" not in listed, listed
        assert len(listed["threads"]) == 2
        assert all(t["anchored"] is True for t in listed["threads"])
        assert sorted(t["quoted_text"] for t in listed["threads"] if t["quoted_text"]) == ["Friday at noon"]
