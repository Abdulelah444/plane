# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The Copilot's page/work-item mentions, page threads and highlight marks.

``/module/8``: tagging people in comments and page bodies, comment-thread
parity between work items and pages (list / resolve / reply / general
discussion), the mark an anchored Copilot comment writes, and the notification
tools describing page notifications.
"""

import uuid
from unittest import mock

import pytest

from plane.bgtasks.page_notification_task import page_comment_notifications
from plane.db.models import (
    Issue,
    IssueComment,
    Notification,
    Page,
    PageComment,
    Project,
    ProjectMember,
    ProjectPage,
    User,
    WorkspaceMember,
)
from plane.utils.ai_copilot import ALL_TOOLS, MUTATING_TOOLS, READ_TOOLS, execute_action, run_read_tool
from plane.utils.copilot.mentions import append_mentions, resolve_mentions
from plane.utils.content_validator import validate_html_content

BODY = "<p>The release train ships every Friday at noon.</p>"


@pytest.fixture
def project(workspace, create_user):
    project = Project.objects.create(name="Mentions", identifier="MNT", workspace=workspace)
    ProjectMember.objects.create(workspace=workspace, project=project, member=create_user, role=20, is_active=True)
    return project


@pytest.fixture
def page(project, create_user):
    page = Page.objects.create(
        workspace=project.workspace,
        name="Release notes",
        owned_by=create_user,
        access=Page.PUBLIC_ACCESS,
        description_html=BODY,
    )
    ProjectPage.objects.create(project=project, page=page, workspace=project.workspace)
    return page


def _member(workspace, project, *, email=None, name=None):
    unique = uuid.uuid4().hex[:8]
    user = User.objects.create(
        email=email or f"m-{unique}@plane.so",
        username=f"m_{unique}",
        display_name=name or "Member",
    )
    WorkspaceMember.objects.create(workspace=workspace, member=user, role=15)
    ProjectMember.objects.create(workspace=workspace, project=project, member=user, role=15, is_active=True)
    return user


@pytest.mark.unit
class TestMentionResolution:
    def test_markup_matches_the_editor_and_survives_sanitising(self):
        html = append_mentions("<p>Hi</p>", [uuid.uuid4()])
        is_valid, message, clean = validate_html_content(html)
        assert is_valid, message
        assert "<mention-component" in clean
        assert 'entity_name="user_mention"' in clean

    @pytest.mark.django_db
    def test_resolves_by_id_name_and_email(self, workspace, project, create_user):
        member = _member(workspace, project, email="alice@plane.so", name="Alice Smith")
        project_id = str(project.id)
        by_id, error = resolve_mentions(workspace.slug, project_id, {"mention_user_ids": [str(member.id)]})
        assert error is None and by_id == [str(member.id)]
        by_name, error = resolve_mentions(workspace.slug, project_id, {"mentions": ["Alice Smith"]})
        assert error is None and by_name == [str(member.id)]
        by_email, error = resolve_mentions(workspace.slug, project_id, {"mentions": ["ALICE@plane.so"]})
        assert error is None and by_email == [str(member.id)]

    @pytest.mark.django_db
    def test_an_ambiguous_name_lists_the_candidates(self, workspace, project, create_user):
        _member(workspace, project, email="a@plane.so", name="Sam")
        _member(workspace, project, email="b@plane.so", name="Sam")
        ids, error = resolve_mentions(workspace.slug, str(project.id), {"mentions": ["Sam"]})
        assert ids == []
        assert error and "ambiguous" in error and "a@plane.so" in error and "b@plane.so" in error

    @pytest.mark.django_db
    def test_a_non_member_is_refused(self, workspace, project, create_user):
        User.objects.create(email="outsider@plane.so", username="outsider", display_name="Outsider")
        ids, error = resolve_mentions(workspace.slug, str(project.id), {"mentions": ["Outsider"]})
        assert ids == []
        assert error and "does not match" in error


@pytest.mark.contract
class TestMentionToolsRegistered:
    def test_reply_to_thread_is_registered(self):
        assert "reply_to_thread" in ALL_TOOLS
        assert "reply_to_thread" in MUTATING_TOOLS
        assert "list_threads" in READ_TOOLS
        assert "resolve_thread" in MUTATING_TOOLS


@pytest.mark.contract
class TestPageCommentMentions:
    @pytest.mark.django_db
    def test_a_page_comment_mention_marks_up_and_notifies(self, workspace, project, page, create_user):
        member = _member(workspace, project, name="Carol")
        with mock.patch("plane.bgtasks.page_notification_task.page_comment_notifications.delay"):
            result = execute_action(
                create_user,
                workspace.slug,
                "add_page_comment",
                {
                    "project_id": str(project.id),
                    "page_id": str(page.id),
                    "comment_html": "<p>Please review</p>",
                    "mentions": ["Carol"],
                    "quoted_text": "Friday at noon",
                },
            )
        assert "error" not in result, result
        comment = PageComment.objects.get(pk=result["id"])
        assert "<mention-component" in comment.comment_html
        assert f'entity_identifier="{member.id}"' in comment.comment_html

        # The task 5 path turns the mention chip into a notification.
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
            receiver=member, entity_name="page", entity_identifier=page.id, data__type="page_comment_mention"
        ).exists()

    @pytest.mark.django_db
    def test_an_unknown_mention_is_a_validation_error(self, workspace, project, page, create_user):
        result = execute_action(
            create_user,
            workspace.slug,
            "add_page_comment",
            {
                "project_id": str(project.id),
                "page_id": str(page.id),
                "comment_html": "<p>Hi</p>",
                "mentions": ["Nobody"],
            },
        )
        assert "error" in result
        assert PageComment.objects.filter(page=page).count() == 0


@pytest.mark.contract
class TestPageThreads:
    @pytest.mark.django_db
    def test_an_anchored_comment_writes_the_highlight_mark(self, workspace, project, page, create_user):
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
                },
            )
        assert "error" not in result, result
        assert result["anchored"] is True
        assert result["placed"] is True
        page.refresh_from_db()
        assert f'<mark data-comment-thread-id="{result["thread_id"]}">Friday at noon</mark>' in page.description_html

    @pytest.mark.django_db
    def test_an_unanchored_page_comment_is_refused(self, workspace, project, page, create_user):
        # Every thread is a range or a spot: the legacy general kind is gone.
        result = execute_action(
            create_user,
            workspace.slug,
            "add_page_comment",
            {
                "project_id": str(project.id),
                "page_id": str(page.id),
                "comment_html": "<p>Let's talk about it</p>",
            },
        )
        assert "error" in result, result
        assert not PageComment.objects.filter(page=page).exists()

    @pytest.mark.django_db
    def test_list_threads_and_reply_on_a_page(self, workspace, project, page, create_user):
        with mock.patch("plane.utils.copilot.tools.pages._sync_page_mark_with_live"):
            comment = execute_action(
                create_user,
                workspace.slug,
                "add_page_comment",
                {
                    "project_id": str(project.id),
                    "page_id": str(page.id),
                    "comment_html": "<p>root</p>",
                    "quoted_text": "Friday at noon",
                },
            )
        thread_id = comment["thread_id"]

        listed = run_read_tool(
            create_user,
            workspace.slug,
            "list_threads",
            {"project_id": str(project.id), "target_kind": "page", "page_id": str(page.id)},
        )
        assert "error" not in listed, listed
        assert listed["threads"][0]["thread_id"] == thread_id
        assert listed["threads"][0]["quoted_text"] == "Friday at noon"
        assert listed["threads"][0]["anchored"] is True
        assert listed["threads"][0]["comment_count"] == 1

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
        assert reply["thread_id"] == thread_id
        assert PageComment.objects.filter(page=page, thread_id=thread_id).count() == 2

    @pytest.mark.django_db
    def test_resolve_thread_on_a_page(self, workspace, project, page, create_user):
        with mock.patch("plane.utils.copilot.tools.pages._sync_page_mark_with_live"):
            comment = execute_action(
                create_user,
                workspace.slug,
                "add_page_comment",
                {
                    "project_id": str(project.id),
                    "page_id": str(page.id),
                    "comment_html": "<p>root</p>",
                    "quoted_text": "Friday at noon",
                },
            )
        result = execute_action(
            create_user,
            workspace.slug,
            "resolve_thread",
            {
                "project_id": str(project.id),
                "target_kind": "page",
                "page_id": str(page.id),
                "thread_id": comment["thread_id"],
            },
        )
        assert "error" not in result, result
        assert result["resolved"] is True
        assert PageComment.objects.get(pk=comment["id"]).resolved_at is not None


@pytest.mark.contract
class TestWorkItemMention:
    @pytest.mark.django_db
    def test_a_work_item_comment_mention_tags_the_member(self, workspace, project, create_user):
        member = _member(workspace, project, name="Dana")
        issue = Issue.objects.create(
            project=project,
            workspace=project.workspace,
            name="Plan",
            description_html="<p>Hello world</p>",
            created_by=create_user,
        )
        result = execute_action(
            create_user,
            workspace.slug,
            "add_work_item_comment",
            {
                "project_id": str(project.id),
                "identifier": str(issue.id),
                "comment_html": "<p>Take a look</p>",
                "mentions": ["Dana"],
            },
        )
        assert "error" not in result, result
        comment = IssueComment.objects.get(pk=result["id"])
        assert "<mention-component" in comment.comment_html
        assert f'entity_identifier="{member.id}"' in comment.comment_html


@pytest.mark.contract
class TestNotificationToolsForPages:
    @pytest.mark.django_db
    def test_a_page_notification_renders_name_snippet_and_link(self, workspace, project, create_user):
        notification = Notification.objects.create(
            workspace=project.workspace,
            project=project,
            receiver=create_user,
            entity_name="page",
            entity_identifier=uuid.uuid4(),
            title="Alice mentioned you in the page Release notes",
            data={
                "name": "Release notes",
                "snippet": "…please review the…",
                "thread_id": "thread-1",
                "type": "page_mention",
            },
        )

        listed = run_read_tool(create_user, workspace.slug, "list_notifications", {})
        row = next(n for n in listed["notifications"] if n["id"] == str(notification.id))
        assert row["page_name"] == "Release notes"
        assert row["snippet"] == "…please review the…"
        assert row["thread_id"] == "thread-1"
        assert row["notification_type"] == "page_mention"
        assert f"pages/{row['entity_identifier']}" in row["link"]
        assert "thread=thread-1" in row["link"]

    @pytest.mark.django_db
    def test_a_module_page_notification_links_to_the_page_tab(self, workspace, project, create_user):
        from plane.db.models import Module

        page = Page.objects.create(
            workspace=project.workspace, name="Module page", owned_by=create_user, access=Page.PUBLIC_ACCESS
        )
        ProjectPage.objects.create(project=project, page=page, workspace=project.workspace)
        module = Module.objects.create(name="Mod", project=project, workspace=project.workspace, page=page)
        notification = Notification.objects.create(
            workspace=project.workspace,
            project=project,
            receiver=create_user,
            entity_name="page",
            entity_identifier=page.id,
            title="x mentioned you",
            data={"name": "Module page", "module_id": str(module.id), "thread_id": "t-9", "type": "page_comment"},
        )

        listed = run_read_tool(create_user, workspace.slug, "list_notifications", {})
        row = next(n for n in listed["notifications"] if n["id"] == str(notification.id))
        assert row["module_id"] == str(module.id)
        assert "/modules/" in row["link"]
        assert "tab=page" in row["link"]
        assert "thread=t-9" in row["link"]
