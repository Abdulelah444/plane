# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The copilot's comment-thread tools: list threads, add an anchored comment, resolve a thread."""

from uuid import uuid4

import pytest
from django.utils import timezone

from plane.db.models import Issue, IssueComment, IssueCommentAnchor, Project, ProjectMember
from plane.utils.ai_copilot import (
    ALL_TOOLS,
    DESTRUCTIVE_TOOLS,
    MUTATING_TOOLS,
    READ_TOOLS,
    execute_action,
    is_destructive,
    run_read_tool,
)


@pytest.fixture
def project(workspace, create_user):
    project = Project.objects.create(name="Threads", identifier="THR", workspace=workspace)
    ProjectMember.objects.create(workspace=workspace, project=project, member=create_user, role=20, is_active=True)
    return project


@pytest.fixture
def item(project, create_user):
    return Issue.objects.create(
        project=project,
        workspace=project.workspace,
        name="Threaded plan",
        description_html="<p>Hello world from Plane</p>",
        created_by=create_user,
    )


def _anchor(project, item, user, thread_id, quoted_text="world", resolved=False):
    """Create an anchored comment, forming (or joining) a thread."""
    comment = IssueComment.objects.create(
        project=project,
        workspace=project.workspace,
        issue=item,
        comment_html="<p>Comment</p>",
        actor=user,
        created_by=user,
        updated_by=user,
    )
    anchor = IssueCommentAnchor.objects.create(
        comment=comment,
        issue=item,
        project=project,
        workspace=project.workspace,
        thread_id=thread_id,
        quoted_text=quoted_text,
        created_by=user,
        updated_by=user,
    )
    if resolved:
        anchor.resolved_at = timezone.now()
        anchor.resolved_by = user
        anchor.save(update_fields=["resolved_at", "resolved_by"])
    return anchor


@pytest.mark.unit
class TestThreadToolRegistry:
    def test_the_thread_tools_are_registered(self):
        for tool in ("list_threads", "add_anchored_comment", "resolve_thread"):
            assert tool in ALL_TOOLS

    def test_list_threads_is_a_read_tool(self):
        assert "list_threads" in READ_TOOLS

    def test_comment_and_resolve_need_approval(self):
        assert "add_anchored_comment" in MUTATING_TOOLS
        assert "resolve_thread" in MUTATING_TOOLS
        assert not is_destructive("add_anchored_comment")
        assert not is_destructive("resolve_thread")
        assert DESTRUCTIVE_TOOLS.isdisjoint(MUTATING_TOOLS)


@pytest.mark.contract
class TestListThreads:
    @pytest.mark.django_db
    def test_it_groups_replies_into_one_thread(self, project, item, create_user):
        thread_id = uuid4()
        _anchor(project, item, create_user, thread_id)
        _anchor(project, item, create_user, thread_id)

        result = run_read_tool(
            create_user,
            project.workspace.slug,
            "list_threads",
            {"project_id": str(project.id), "identifier": str(item.id)},
        )

        assert "error" not in result, result
        assert result["identifier"] == f"THR-{item.sequence_id}"
        assert len(result["threads"]) == 1
        thread = result["threads"][0]
        assert thread["thread_id"] == str(thread_id)
        assert thread["quoted_text"] == "world"
        assert thread["comment_count"] == 2
        assert thread["resolved"] is False

    @pytest.mark.django_db
    def test_it_reports_the_resolved_state(self, project, item, create_user):
        thread_id = uuid4()
        _anchor(project, item, create_user, thread_id, resolved=True)

        result = run_read_tool(
            create_user,
            project.workspace.slug,
            "list_threads",
            {"project_id": str(project.id), "identifier": str(item.id)},
        )

        assert result["threads"][0]["resolved"] is True

    @pytest.mark.django_db
    def test_a_missing_item_is_an_error(self, create_user):
        result = run_read_tool(
            create_user,
            "nope",
            "list_threads",
            {"project_id": uuid4(), "identifier": "missing"},
        )
        assert "error" in result


@pytest.mark.contract
class TestAddAnchoredComment:
    @pytest.mark.django_db
    def test_it_creates_the_comment_anchor_and_mark(self, project, item, create_user):
        result = execute_action(
            create_user,
            project.workspace.slug,
            "add_anchored_comment",
            {
                "project_id": str(project.id),
                "identifier": str(item.id),
                "comment_html": "<p>Noted</p><script>alert(1)</script>",
                "quoted_text": "world",
            },
        )

        assert "error" not in result, result
        assert result["placed"] is True
        anchor = IssueCommentAnchor.objects.get(thread_id=result["thread_id"])
        assert anchor.quoted_text == "world"
        comment = IssueComment.objects.get(issue=item)
        assert "Noted" in comment.comment_html
        assert "<script" not in comment.comment_html

        item.refresh_from_db()
        assert f'data-comment-thread-id="{result["thread_id"]}"' in item.description_html

    @pytest.mark.django_db
    def test_a_reply_reuses_the_thread_id(self, project, item, create_user):
        first = execute_action(
            create_user,
            project.workspace.slug,
            "add_anchored_comment",
            {
                "project_id": str(project.id),
                "identifier": str(item.id),
                "comment_html": "<p>First</p>",
                "quoted_text": "world",
            },
        )
        reply = execute_action(
            create_user,
            project.workspace.slug,
            "add_anchored_comment",
            {
                "project_id": str(project.id),
                "identifier": str(item.id),
                "comment_html": "<p>Reply</p>",
                "quoted_text": "world",
                "thread_id": first["thread_id"],
            },
        )

        assert "error" not in reply, reply
        assert reply["thread_id"] == first["thread_id"]
        assert IssueCommentAnchor.objects.filter(thread_id=first["thread_id"]).count() == 2

    @pytest.mark.django_db
    def test_a_blank_quote_is_refused(self, project, item, create_user):
        result = execute_action(
            create_user,
            project.workspace.slug,
            "add_anchored_comment",
            {
                "project_id": str(project.id),
                "identifier": str(item.id),
                "comment_html": "<p>Hi</p>",
                "quoted_text": "   ",
            },
        )
        assert "error" in result

    @pytest.mark.django_db
    def test_an_empty_comment_is_refused(self, project, item, create_user):
        result = execute_action(
            create_user,
            project.workspace.slug,
            "add_anchored_comment",
            {
                "project_id": str(project.id),
                "identifier": str(item.id),
                "comment_html": "<p></p>",
                "quoted_text": "world",
            },
        )
        assert "error" in result

    @pytest.mark.django_db
    def test_a_stranger_cannot_comment(self, project, item):
        from plane.db.models import User

        outsider = User.objects.create(email="stranger@example.com", username="stranger")
        result = execute_action(
            outsider,
            project.workspace.slug,
            "add_anchored_comment",
            {
                "project_id": str(project.id),
                "identifier": str(item.id),
                "comment_html": "<p>Hi</p>",
                "quoted_text": "world",
            },
        )
        assert "error" in result
        assert IssueComment.objects.filter(issue=item).count() == 0


@pytest.mark.contract
class TestResolveThread:
    @pytest.mark.django_db
    def test_it_resolves_every_anchor(self, project, item, create_user):
        thread_id = uuid4()
        _anchor(project, item, create_user, thread_id)
        _anchor(project, item, create_user, thread_id)

        result = execute_action(
            create_user,
            project.workspace.slug,
            "resolve_thread",
            {"project_id": str(project.id), "identifier": str(item.id), "thread_id": str(thread_id)},
        )

        assert "error" not in result, result
        assert result["resolved"] is True
        anchors = IssueCommentAnchor.objects.filter(thread_id=thread_id)
        assert anchors.count() == 2
        assert all(anchor.resolved_at is not None for anchor in anchors)

    @pytest.mark.django_db
    def test_it_reopens_every_anchor(self, project, item, create_user):
        thread_id = uuid4()
        _anchor(project, item, create_user, thread_id, resolved=True)

        result = execute_action(
            create_user,
            project.workspace.slug,
            "resolve_thread",
            {
                "project_id": str(project.id),
                "identifier": str(item.id),
                "thread_id": str(thread_id),
                "resolve": False,
            },
        )

        assert "error" not in result, result
        assert result["resolved"] is False
        anchors = IssueCommentAnchor.objects.filter(thread_id=thread_id)
        assert all(anchor.resolved_at is None for anchor in anchors)
        assert all(anchor.resolved_by is None for anchor in anchors)

    @pytest.mark.django_db
    def test_an_unknown_thread_is_an_error(self, project, item, create_user):
        result = execute_action(
            create_user,
            project.workspace.slug,
            "resolve_thread",
            {"project_id": str(project.id), "identifier": str(item.id), "thread_id": str(uuid4())},
        )
        assert "error" in result
