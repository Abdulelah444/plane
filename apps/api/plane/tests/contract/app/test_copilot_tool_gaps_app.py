# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Contract tests for the Copilot tool-coverage gaps.

Covers the tools added to close the analysis gaps: editing/deleting work-item
comments and reacting to them, page comments, notification archive/unarchive/
snooze, inviting project members, the full create_work_item surface, removing
several relations in one call, and the shared scope/filters schemas.
"""

from datetime import timedelta

import pytest
from django.utils import timezone

from plane.db.models import (
    CommentReaction,
    Cycle,
    CycleIssue,
    Estimate,
    EstimatePoint,
    Issue,
    IssueComment,
    IssueRelation,
    Label,
    Notification,
    Page,
    PageComment,
    Project,
    ProjectMember,
    ProjectMemberInvite,
    ProjectPage,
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
from plane.utils.copilot._helpers import scope_schema, work_item_filters_schema


@pytest.fixture
def project(workspace, create_user):
    project = Project.objects.create(name="Gaps", identifier="GAP", workspace=workspace)
    ProjectMember.objects.create(workspace=workspace, project=project, member=create_user, role=20, is_active=True)
    return project


@pytest.fixture
def item(project, create_user):
    return Issue.objects.create(
        project=project,
        workspace=project.workspace,
        name="Plan",
        description_html="<p>Hello world</p>",
        created_by=create_user,
    )


@pytest.fixture
def comment(project, item, create_user):
    return IssueComment.objects.create(
        project=project,
        workspace=project.workspace,
        issue=item,
        comment_html="<p>Original</p>",
        actor=create_user,
        created_by=create_user,
        updated_by=create_user,
    )


@pytest.fixture
def page(project, create_user):
    page = Page.objects.create(workspace=project.workspace, name="Doc", owned_by=create_user)
    ProjectPage.objects.create(project=project, page=page, workspace=project.workspace)
    return page


# ---------------------------------------------------------------------------
# Registry / tier placement
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestNewToolRegistry:
    def test_the_new_tools_are_registered(self):
        for tool in (
            "edit_work_item_comment",
            "delete_work_item_comment",
            "add_work_item_comment_reaction",
            "remove_work_item_comment_reaction",
            "list_page_comments",
            "add_page_comment",
            "archive_notification",
            "unarchive_notification",
            "snooze_notification",
            "invite_project_members",
        ):
            assert tool in ALL_TOOLS

    def test_tier_placement(self):
        for tool in (
            "edit_work_item_comment",
            "add_work_item_comment_reaction",
            "remove_work_item_comment_reaction",
            "add_page_comment",
            "archive_notification",
            "unarchive_notification",
            "snooze_notification",
            "invite_project_members",
        ):
            assert tool in MUTATING_TOOLS, tool
        assert "delete_work_item_comment" in DESTRUCTIVE_TOOLS
        assert is_destructive("delete_work_item_comment")
        assert "list_page_comments" in READ_TOOLS


# ---------------------------------------------------------------------------
# Work-item comments
# ---------------------------------------------------------------------------


@pytest.mark.contract
class TestEditWorkItemComment:
    @pytest.mark.django_db
    def test_it_updates_and_sanitises_the_body(self, project, item, comment, create_user):
        result = execute_action(
            create_user,
            project.workspace.slug,
            "edit_work_item_comment",
            {
                "project_id": str(project.id),
                "identifier": str(item.id),
                "comment_id": str(comment.id),
                "comment_html": "<p>Edited</p><script>alert(1)</script>",
            },
        )
        assert "error" not in result, result
        assert result["edited"] is True
        comment.refresh_from_db()
        assert "Edited" in comment.comment_html
        assert "<script" not in comment.comment_html

    @pytest.mark.django_db
    def test_a_stranger_cannot_edit(self, project, item, comment):
        from plane.db.models import User

        outsider = User.objects.create(email="outsider@example.com", username="outsider")
        result = execute_action(
            outsider,
            project.workspace.slug,
            "edit_work_item_comment",
            {
                "project_id": str(project.id),
                "identifier": str(item.id),
                "comment_id": str(comment.id),
                "comment_html": "<p>Hijack</p>",
            },
        )
        assert "error" in result
        comment.refresh_from_db()
        assert "Original" in comment.comment_html


@pytest.mark.contract
class TestDeleteWorkItemComment:
    @pytest.mark.django_db
    def test_it_soft_deletes(self, project, item, comment, create_user):
        result = execute_action(
            create_user,
            project.workspace.slug,
            "delete_work_item_comment",
            {"project_id": str(project.id), "identifier": str(item.id), "comment_id": str(comment.id)},
        )
        assert "error" not in result, result
        assert result["deleted"] is True
        assert not IssueComment.objects.filter(pk=comment.id, deleted_at__isnull=True).exists()

    @pytest.mark.django_db
    def test_a_stranger_cannot_delete(self, project, item, comment):
        from plane.db.models import User

        outsider = User.objects.create(email="outsider2@example.com", username="outsider2")
        result = execute_action(
            outsider,
            project.workspace.slug,
            "delete_work_item_comment",
            {"project_id": str(project.id), "identifier": str(item.id), "comment_id": str(comment.id)},
        )
        assert "error" in result
        assert IssueComment.objects.filter(pk=comment.id, deleted_at__isnull=True).exists()


@pytest.mark.contract
class TestCommentReactions:
    @pytest.mark.django_db
    def test_add_then_remove(self, project, item, comment, create_user):
        added = execute_action(
            create_user,
            project.workspace.slug,
            "add_work_item_comment_reaction",
            {
                "project_id": str(project.id),
                "identifier": str(item.id),
                "comment_id": str(comment.id),
                "reaction": "👍",
            },
        )
        assert "error" not in added, added
        assert added["created"] is True
        assert CommentReaction.objects.filter(comment=comment, actor=create_user, reaction="👍").exists()

        removed = execute_action(
            create_user,
            project.workspace.slug,
            "remove_work_item_comment_reaction",
            {
                "project_id": str(project.id),
                "identifier": str(item.id),
                "comment_id": str(comment.id),
                "reaction": "👍",
            },
        )
        assert "error" not in removed, removed
        assert not CommentReaction.objects.filter(comment=comment, actor=create_user, reaction="👍").exists()


# ---------------------------------------------------------------------------
# Page comments
# ---------------------------------------------------------------------------


@pytest.mark.contract
class TestPageComments:
    @pytest.mark.django_db
    def test_list_and_add(self, project, page, create_user):
        added = execute_action(
            create_user,
            project.workspace.slug,
            "add_page_comment",
            {
                "project_id": str(project.id),
                "page_id": str(page.id),
                "comment_html": "<p>A note</p>",
                "quoted_text": "Friday at noon",
            },
        )
        assert "error" not in added, added
        assert added["comment"] == "added"
        assert PageComment.objects.filter(page=page).count() == 1

        listed = run_read_tool(
            create_user,
            project.workspace.slug,
            "list_page_comments",
            {"project_id": str(project.id), "page_id": str(page.id)},
        )
        assert "error" not in listed, listed
        assert listed["count"] == 1
        assert listed["comments"][0]["text"] == "A note"

    @pytest.mark.django_db
    def test_an_empty_comment_is_refused(self, project, page, create_user):
        result = execute_action(
            create_user,
            project.workspace.slug,
            "add_page_comment",
            {"project_id": str(project.id), "page_id": str(page.id), "comment_html": "<p></p>"},
        )
        assert "error" in result


# ---------------------------------------------------------------------------
# Notifications
# ---------------------------------------------------------------------------


@pytest.fixture
def notification(project, create_user):
    return Notification.objects.create(
        workspace=project.workspace,
        project=project,
        receiver=create_user,
        entity_name="issue",
        title="A change happened",
        sender="test",
    )


@pytest.mark.contract
class TestNotificationActions:
    @pytest.mark.django_db
    def test_archive_and_unarchive(self, notification, create_user, workspace):
        archived = execute_action(
            create_user,
            workspace.slug,
            "archive_notification",
            {"notification_id": str(notification.id)},
        )
        assert "error" not in archived, archived
        notification.refresh_from_db()
        assert notification.archived_at is not None

        unarchived = execute_action(
            create_user,
            workspace.slug,
            "unarchive_notification",
            {"notification_id": str(notification.id)},
        )
        assert "error" not in unarchived, unarchived
        notification.refresh_from_db()
        assert notification.archived_at is None

    @pytest.mark.django_db
    def test_snooze_sets_a_future_time(self, notification, create_user, workspace):
        future = (timezone.now() + timedelta(days=1)).isoformat()
        result = execute_action(
            create_user,
            workspace.slug,
            "snooze_notification",
            {"notification_id": str(notification.id), "snoozed_till": future},
        )
        assert "error" not in result, result
        notification.refresh_from_db()
        assert notification.snoozed_till is not None

    @pytest.mark.django_db
    def test_snooze_clear_unsnoozes(self, notification, create_user, workspace):
        notification.snoozed_till = timezone.now() + timedelta(days=1)
        notification.save(update_fields=["snoozed_till"])
        result = execute_action(
            create_user,
            workspace.slug,
            "snooze_notification",
            {"notification_id": str(notification.id), "snoozed_till": "clear"},
        )
        assert "error" not in result, result
        notification.refresh_from_db()
        assert notification.snoozed_till is None


# ---------------------------------------------------------------------------
# Project member invite
# ---------------------------------------------------------------------------


@pytest.mark.contract
class TestInviteProjectMembers:
    @pytest.mark.django_db
    def test_it_creates_invitations(self, project, create_user):
        result = execute_action(
            create_user,
            project.workspace.slug,
            "invite_project_members",
            {"project_id": str(project.id), "emails": ["new@example.com"]},
        )
        assert "error" not in result, result
        assert result["invited"] == ["new@example.com"]
        assert ProjectMemberInvite.objects.filter(project=project, email="new@example.com").exists()


# ---------------------------------------------------------------------------
# create_work_item full field surface
# ---------------------------------------------------------------------------


@pytest.mark.contract
class TestCreateWorkItemFullFields:
    @pytest.mark.django_db
    def test_it_creates_with_assignees_labels_dates_estimate_cycle_and_parent(self, project, item, create_user):
        from plane.db.models import IssueAssignee, IssueLabel

        label = Label.objects.create(project=project, workspace=project.workspace, name="urgent-label")
        estimate = Estimate.objects.create(project=project, workspace=project.workspace, name="Story points")
        point = EstimatePoint.objects.create(
            estimate=estimate, project=project, workspace=project.workspace, key=1, value="2"
        )
        cycle = Cycle.objects.create(
            project=project, workspace=project.workspace, name="Sprint 1", owned_by=create_user
        )

        result = execute_action(
            create_user,
            project.workspace.slug,
            "create_work_item",
            {
                "project_id": str(project.id),
                "name": "Child",
                "assignee_ids": [str(create_user.id)],
                "label_ids": [str(label.id)],
                "start_date": "2026-01-01",
                "target_date": "2026-01-31",
                "estimate_point": str(point.id),
                "parent_id": str(item.id),
                "cycle_id": str(cycle.id),
            },
        )
        assert "error" not in result, result

        issue = Issue.objects.get(pk=result["id"])
        assert issue.parent_id == item.id
        assert issue.start_date.isoformat() == "2026-01-01"
        assert issue.target_date.isoformat() == "2026-01-31"
        assert issue.estimate_point_id == point.id
        assert IssueAssignee.objects.filter(issue=issue, assignee=create_user).exists()
        assert IssueLabel.objects.filter(issue=issue, label=label).exists()
        assert CycleIssue.objects.filter(issue=issue, cycle=cycle).exists()


# ---------------------------------------------------------------------------
# remove_work_item_relation pairs
# ---------------------------------------------------------------------------


@pytest.mark.contract
class TestRemoveRelationPairs:
    @pytest.mark.django_db
    def test_it_removes_several_relations_in_one_call(self, project, item, create_user):
        other = Issue.objects.create(project=project, workspace=project.workspace, name="Other", created_by=create_user)
        third = Issue.objects.create(project=project, workspace=project.workspace, name="Third", created_by=create_user)
        IssueRelation.objects.create(
            issue=item, related_issue=other, relation_type="relates_to", project=project, workspace=project.workspace
        )
        IssueRelation.objects.create(
            issue=item, related_issue=third, relation_type="relates_to", project=project, workspace=project.workspace
        )

        result = execute_action(
            create_user,
            project.workspace.slug,
            "remove_work_item_relation",
            {
                "project_id": str(project.id),
                "pairs": [
                    {"identifier": str(item.id), "related_identifier": str(other.id), "relation_type": "relates_to"},
                    {"identifier": str(item.id), "related_identifier": str(third.id), "relation_type": "relates_to"},
                ],
            },
        )
        assert "error" not in result, result
        assert result["removed"] == 2
        assert IssueRelation.objects.filter(issue=item).count() == 0


# ---------------------------------------------------------------------------
# Shared schemas
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestSharedSchemas:
    def test_scope_schema_drops_the_ambiguous_flat_aliases(self):
        properties = scope_schema()["properties"]
        # Unambiguous *_ids keys only — the flat module/state/label/assignee/… are gone.
        for key in ("module_ids", "state_ids", "label_ids", "assignee_ids", "cycle_ids", "created_by_ids"):
            assert key in properties
        for alias in ("module", "state", "label", "assignee", "cycle", "created_by"):
            assert alias not in properties

    def test_work_item_filters_schema_is_typed(self):
        properties = work_item_filters_schema()["properties"]
        for key in (
            "state",
            "state_group",
            "priority",
            "assignee",
            "label",
            "cycle",
            "module",
            "created_by",
            "start_date",
            "target_date",
            "created_at",
            "updated_at",
            "overdue",
            "due_this_week",
        ):
            assert key in properties
        # Dates are typed a string token or a range object.
        assert "oneOf" in properties["target_date"]
        assert properties["overdue"]["type"] == "boolean"
