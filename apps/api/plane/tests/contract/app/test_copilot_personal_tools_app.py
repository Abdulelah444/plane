# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The copilot's stickies, quick links, drafts and notification tools.

Stickies, quick links and drafts are personal items the copilot can create,
edit, delete (on the destructive tier) and turn into a work item. The
notification tools read the user's inbox — including "what needs my attention?"
with a link per unread item — and mark items read. Every write resolves against
the signed-in user's own membership and ownership, exactly as the UI endpoints
do.
"""

import uuid

import pytest
from django.utils import timezone

from plane.db.models import (
    DraftIssue,
    Issue,
    Notification,
    Project,
    ProjectMember,
    Sticky,
    User,
    WorkspaceMember,
    WorkspaceUserLink,
)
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
    project = Project.objects.create(name="Cap", identifier="CAP", workspace=workspace)
    ProjectMember.objects.create(workspace=workspace, project=project, member=create_user, role=20, is_active=True)
    return project


@pytest.fixture
def member(workspace):
    user = User.objects.create(email="personal-member@example.com", username=f"personal-member-{uuid.uuid4().hex[:6]}")
    WorkspaceMember.objects.create(workspace=workspace, member=user, role=15, is_active=True)
    return user


@pytest.fixture
def stranger():
    return User.objects.create(
        email="personal-stranger@example.com", username=f"personal-stranger-{uuid.uuid4().hex[:6]}"
    )


def _sticky(workspace, user, name="Note", **kwargs):
    return Sticky.objects.create(workspace=workspace, owner=user, name=name, **kwargs)


def _link(workspace, user, title="Docs", url="https://example.com", **kwargs):
    return WorkspaceUserLink.objects.create(workspace=workspace, owner=user, title=title, url=url, **kwargs)


def _draft(project, user, name="Draft", **kwargs):
    # DraftIssue.save() derives created_by from crum's current user, so set it
    # the way the view does when it creates a draft as the signed-in user.
    from crum import set_current_user

    set_current_user(user)
    try:
        return DraftIssue.objects.create(workspace=project.workspace, project=project, name=name, **kwargs)
    finally:
        set_current_user(None)


def _notification(workspace, user, title="Assigned", read_at=None, **kwargs):
    return Notification.objects.create(
        workspace=workspace,
        receiver=user,
        title=title,
        entity_name="issue",
        sender="member",
        read_at=read_at,
        **kwargs,
    )


@pytest.mark.unit
class TestToolRegistry:
    def test_personal_writes_are_mutating(self):
        for tool in (
            "create_sticky",
            "update_sticky",
            "sticky_to_work_item",
            "create_quick_link",
            "update_quick_link",
            "create_draft",
            "update_draft",
            "draft_to_work_item",
            "mark_notification_read",
            "mark_all_notifications_read",
        ):
            assert tool in MUTATING_TOOLS
            assert tool in ALL_TOOLS

    def test_personal_deletes_are_destructive(self):
        for tool in ("delete_sticky", "delete_quick_link", "delete_draft"):
            assert tool in DESTRUCTIVE_TOOLS
            assert is_destructive(tool)

    def test_notification_reads_are_read_tools(self):
        for tool in ("list_notifications", "unread_notifications", "get_notification"):
            assert tool in READ_TOOLS


@pytest.mark.contract
class TestStickies:
    @pytest.mark.django_db
    def test_a_sticky_is_created_updated_and_deleted(self, workspace, create_user):
        created = execute_action(create_user, workspace.slug, "create_sticky", {"name": "TODO", "color": "#ffeeaa"})
        assert "error" not in created, created
        sticky = Sticky.objects.get(pk=created["id"])
        assert sticky.name == "TODO"
        assert sticky.owner_id == create_user.id

        updated = execute_action(
            create_user, workspace.slug, "update_sticky", {"sticky_id": str(sticky.id), "name": "Done"}
        )
        assert "error" not in updated, updated
        sticky.refresh_from_db()
        assert sticky.name == "Done"

        deleted = execute_action(create_user, workspace.slug, "delete_sticky", {"sticky_id": str(sticky.id)})
        assert "error" not in deleted, deleted
        assert not Sticky.objects.filter(pk=sticky.id).exists()

    @pytest.mark.django_db
    def test_a_sticky_can_only_be_touched_by_its_owner(self, workspace, create_user, member):
        sticky = _sticky(workspace, create_user)
        # A fellow workspace member cannot see or delete it.
        assert execute_action(member, workspace.slug, "update_sticky", {"sticky_id": str(sticky.id), "name": "X"})[
            "error"
        ]
        assert execute_action(member, workspace.slug, "delete_sticky", {"sticky_id": str(sticky.id)})["error"]

    @pytest.mark.django_db
    def test_a_stranger_cannot_create(self, workspace, stranger):
        result = execute_action(stranger, workspace.slug, "create_sticky", {"name": "Nope"})
        assert "error" in result

    @pytest.mark.django_db
    def test_a_missing_sticky_is_not_found(self, workspace, create_user):
        result = execute_action(create_user, workspace.slug, "update_sticky", {"sticky_id": str(uuid.uuid4())})
        assert "error" in result


@pytest.mark.contract
class TestStickyToWorkItem:
    @pytest.mark.django_db
    def test_a_sticky_becomes_a_work_item_and_is_removed(self, workspace, project, create_user):
        sticky = _sticky(workspace, create_user, name="Fix login", description_html="<p>Login is broken</p>")
        result = execute_action(
            create_user,
            workspace.slug,
            "sticky_to_work_item",
            {"sticky_id": str(sticky.id), "project_id": str(project.id)},
        )
        assert "error" not in result, result
        assert result["identifier"].startswith("CAP-")
        issue = Issue.issue_objects.get(pk=result["id"])
        assert issue.name == "Fix login"
        assert "Login is broken" in issue.description_html
        assert not Sticky.objects.filter(pk=sticky.id).exists()

    @pytest.mark.django_db
    def test_sticky_conversion_needs_write_access(self, workspace, project, create_user, member):
        ProjectMember.objects.create(workspace=workspace, project=project, member=member, role=5, is_active=True)
        sticky = _sticky(workspace, member)
        result = execute_action(
            member,
            workspace.slug,
            "sticky_to_work_item",
            {"sticky_id": str(sticky.id), "project_id": str(project.id)},
        )
        assert "error" in result


@pytest.mark.contract
class TestQuickLinks:
    @pytest.mark.django_db
    def test_a_link_is_created_updated_and_deleted(self, workspace, create_user):
        created = execute_action(
            create_user, workspace.slug, "create_quick_link", {"title": "Docs", "url": "example.com/x"}
        )
        assert "error" not in created, created
        link = WorkspaceUserLink.objects.get(pk=created["id"])
        assert link.url == "http://example.com/x"

        updated = execute_action(
            create_user, workspace.slug, "update_quick_link", {"quick_link_id": str(link.id), "title": "Guides"}
        )
        assert "error" not in updated, updated
        link.refresh_from_db()
        assert link.title == "Guides"

        deleted = execute_action(create_user, workspace.slug, "delete_quick_link", {"quick_link_id": str(link.id)})
        assert "error" not in deleted, deleted
        assert not WorkspaceUserLink.objects.filter(pk=link.id).exists()

    @pytest.mark.django_db
    def test_a_duplicate_url_is_refused(self, workspace, create_user):
        _link(workspace, create_user, url="http://dup.example.com")
        result = execute_action(
            create_user, workspace.slug, "create_quick_link", {"title": "Again", "url": "dup.example.com"}
        )
        assert "error" in result

    @pytest.mark.django_db
    def test_a_link_of_another_user_is_refused(self, workspace, create_user, member):
        link = _link(workspace, create_user)
        assert execute_action(member, workspace.slug, "delete_quick_link", {"quick_link_id": str(link.id)})["error"]

    @pytest.mark.django_db
    def test_a_missing_link_is_not_found(self, workspace, create_user):
        assert execute_action(create_user, workspace.slug, "update_quick_link", {"quick_link_id": str(uuid.uuid4())})[
            "error"
        ]


@pytest.mark.contract
class TestDrafts:
    @pytest.mark.django_db
    def test_a_draft_is_created_updated_and_deleted(self, workspace, project, create_user):
        created = execute_action(
            create_user, workspace.slug, "create_draft", {"project_id": str(project.id), "name": "Refund flow"}
        )
        assert "error" not in created, created
        draft = DraftIssue.objects.get(pk=created["id"])
        assert draft.name == "Refund flow"
        assert draft.created_by_id == create_user.id

        updated = execute_action(
            create_user, workspace.slug, "update_draft", {"draft_id": str(draft.id), "name": "Refund v2"}
        )
        assert "error" not in updated, updated
        draft.refresh_from_db()
        assert draft.name == "Refund v2"

        deleted = execute_action(create_user, workspace.slug, "delete_draft", {"draft_id": str(draft.id)})
        assert "error" not in deleted, deleted
        assert not DraftIssue.objects.filter(pk=draft.id).exists()

    @pytest.mark.django_db
    def test_a_draft_of_another_user_is_refused(self, workspace, project, create_user, member):
        draft = _draft(project, create_user)
        assert execute_action(member, workspace.slug, "delete_draft", {"draft_id": str(draft.id)})["error"]

    @pytest.mark.django_db
    def test_a_stranger_cannot_create_a_draft(self, workspace, project, stranger):
        result = execute_action(stranger, workspace.slug, "create_draft", {"project_id": str(project.id), "name": "X"})
        assert "error" in result


@pytest.mark.contract
class TestDraftToWorkItem:
    @pytest.mark.django_db
    def test_a_draft_becomes_a_work_item_and_is_deleted(self, workspace, project, create_user):
        draft = _draft(project, create_user, name="Refund", description_html="<p>Handle refunds</p>", priority="high")
        result = execute_action(create_user, workspace.slug, "draft_to_work_item", {"draft_id": str(draft.id)})
        assert "error" not in result, result
        assert result["identifier"].startswith("CAP-")
        issue = Issue.issue_objects.get(pk=result["id"])
        assert issue.name == "Refund"
        assert issue.priority == "high"
        assert "Handle refunds" in issue.description_html
        assert not DraftIssue.objects.filter(pk=draft.id).exists()

    @pytest.mark.django_db
    def test_a_missing_draft_is_not_found(self, workspace, create_user):
        result = execute_action(create_user, workspace.slug, "draft_to_work_item", {"draft_id": str(uuid.uuid4())})
        assert "error" in result


@pytest.mark.contract
class TestNotifications:
    @pytest.mark.django_db
    def test_notifications_are_listed_and_paged(self, workspace, create_user):
        for i in range(26):
            _notification(workspace, create_user, title=f"Notice {i}")
        first = run_read_tool(create_user, workspace.slug, "list_notifications", {})
        assert "error" not in first, first
        assert first["count"] == 26
        assert first["truncated"] is True
        assert len(first["notifications"]) == 25

        second = run_read_tool(
            create_user, workspace.slug, "list_notifications", {"cursor": first["next_cursor"]}
        )
        assert len(second["notifications"]) == 1

    @pytest.mark.django_db
    def test_unread_lists_only_unread_with_links(self, workspace, create_user):
        _notification(workspace, create_user, title="Read one", read_at=timezone.now())
        _notification(
            workspace,
            create_user,
            title="Unread issue",
            entity_identifier=uuid.uuid4(),
            project=None,
            data={"issue": {"identifier": "CAP", "sequence_id": 12, "name": "Login"}},
        )
        result = run_read_tool(create_user, workspace.slug, "unread_notifications", {})
        assert "error" not in result, result
        assert result["unread_count"] == 1
        assert len(result["notifications"]) == 1
        unread = result["notifications"][0]
        assert unread["title"] == "Unread issue"
        assert unread["item_identifier"] == "CAP-12"
        assert unread["link"] == "/test-workspace/browse/CAP-12/"

    @pytest.mark.django_db
    def test_a_notification_can_be_read_and_marked_read(self, workspace, create_user):
        notification = _notification(workspace, create_user, title="Hello")
        got = run_read_tool(create_user, workspace.slug, "get_notification", {"notification_id": str(notification.id)})
        assert "error" not in got, got
        assert got["title"] == "Hello"

        marked = execute_action(
            create_user, workspace.slug, "mark_notification_read", {"notification_id": str(notification.id)}
        )
        assert "error" not in marked, marked
        notification.refresh_from_db()
        assert notification.read_at is not None

    @pytest.mark.django_db
    def test_mark_all_read(self, workspace, create_user):
        _notification(workspace, create_user, title="One")
        _notification(workspace, create_user, title="Two")
        result = execute_action(create_user, workspace.slug, "mark_all_notifications_read", {})
        assert "error" not in result, result
        assert result["marked_read"] == 2
        assert Notification.objects.filter(receiver=create_user, read_at__isnull=True).count() == 0

    @pytest.mark.django_db
    def test_another_users_notification_is_not_found(self, workspace, create_user, member):
        notification = _notification(workspace, create_user)
        got = run_read_tool(member, workspace.slug, "get_notification", {"notification_id": str(notification.id)})
        assert "error" in got
        marked = execute_action(
            member, workspace.slug, "mark_notification_read", {"notification_id": str(notification.id)}
        )
        assert "error" in marked
