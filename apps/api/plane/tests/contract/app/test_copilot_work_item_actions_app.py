# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The copilot's full work-item action set: bulk edit, relations, links,
attachments, reactions, subscribers, restore, and the archive/delete/history
reads. Every write resolves against the signed-in user's membership; every
read is paged and refuses a stranger."""

import uuid

import pytest

from plane.db.models import (
    Estimate,
    EstimatePoint,
    FileAsset,
    Issue,
    IssueDescriptionVersion,
    IssueRelation,
    IssueSubscriber,
    IssueVersion,
    Label,
    Module,
    ModuleIssue,
    Project,
    ProjectMember,
    ProjectVaultFile,
    State,
    User,
)
from plane.utils.ai_copilot import (
    ALL_TOOLS,
    DESTRUCTIVE_TOOLS,
    MUTATING_TOOLS,
    READ_TOOLS,
    describe_action,
    execute_action,
    is_destructive,
    run_read_tool,
)


def _member(project, create_user, email, display_name=None):
    """An active project member distinct from the caller, for assignee tests."""
    user = User.objects.create(
        email=email,
        username=f"{email.split('@')[0]}-{uuid.uuid4().hex[:6]}",
        display_name=display_name or "",
    )
    ProjectMember.objects.create(workspace=project.workspace, project=project, member=user, role=15, is_active=True)
    return user


@pytest.fixture
def project(workspace, create_user):
    project = Project.objects.create(name="Cap", identifier="CAP", workspace=workspace)
    ProjectMember.objects.create(workspace=workspace, project=project, member=create_user, role=20, is_active=True)
    return project


@pytest.fixture
def item(project, create_user):
    return Issue.objects.create(
        project=project,
        workspace=project.workspace,
        name="Tenancy plan",
        created_by=create_user,
    )


@pytest.fixture
def stranger():
    return User.objects.create(email="stranger@example.com", username=f"stranger-{uuid.uuid4().hex[:6]}")


def _other_item(project, create_user, name="Related"):
    return Issue.objects.create(project=project, workspace=project.workspace, name=name, created_by=create_user)


@pytest.mark.unit
class TestToolRegistry:
    def test_writes_are_mutating(self):
        for tool in (
            "update_work_items",
            "add_work_item_relation",
            "remove_work_item_relation",
            "add_work_item_link",
            "add_work_item_attachment",
            "add_work_item_reaction",
            "remove_work_item_reaction",
            "add_work_item_subscribers",
            "remove_work_item_subscribers",
            "restore_work_item",
        ):
            assert tool in MUTATING_TOOLS
            assert tool in ALL_TOOLS

    def test_reads_are_read_tools(self):
        for tool in (
            "list_work_item_activity",
            "list_work_item_versions",
            "list_work_item_description_versions",
            "list_archived_work_items",
            "list_deleted_work_items",
        ):
            assert tool in READ_TOOLS

    def test_restore_is_not_destructive(self):
        assert "restore_work_item" not in DESTRUCTIVE_TOOLS
        assert not is_destructive("restore_work_item")

    def test_restoring_a_description_is_destructive(self):
        assert "restore_work_item_description" in DESTRUCTIVE_TOOLS
        assert "restore_work_item_description" in ALL_TOOLS
        assert is_destructive("restore_work_item_description")


@pytest.mark.contract
class TestEstimateValue:
    @pytest.mark.django_db
    def test_an_estimate_point_can_be_set(self, project, item, create_user):
        estimate = Estimate.objects.create(project=project, workspace=project.workspace, name="Story points")
        point = EstimatePoint.objects.create(
            project=project, workspace=project.workspace, estimate=estimate, key=1, value="2"
        )
        result = execute_action(
            create_user,
            project.workspace.slug,
            "update_work_item",
            {"project_id": str(project.id), "identifier": str(item.id), "estimate_point": str(point.id)},
        )
        assert "error" not in result, result
        item.refresh_from_db()
        assert item.estimate_point_id == point.id

    @pytest.mark.django_db
    def test_an_estimate_point_from_another_project_is_refused(self, project, item, create_user):
        other = Project.objects.create(name="Other", identifier="OTH", workspace=project.workspace)
        estimate = Estimate.objects.create(project=other, workspace=project.workspace, name="Points")
        point = EstimatePoint.objects.create(
            project=other, workspace=project.workspace, estimate=estimate, key=1, value="1"
        )
        result = execute_action(
            create_user,
            project.workspace.slug,
            "update_work_item",
            {"project_id": str(project.id), "identifier": str(item.id), "estimate_point": str(point.id)},
        )
        assert "error" in result
        item.refresh_from_db()
        assert item.estimate_point_id is None


@pytest.mark.contract
class TestSingleEdit:
    @pytest.mark.django_db
    def test_an_assignee_can_be_set(self, project, item, create_user):
        # The single-item path shares the same through-model fix as the bulk
        # path: plain ``assignees.set`` would drop the NOT NULL project column.
        result = execute_action(
            create_user,
            project.workspace.slug,
            "update_work_item",
            {"project_id": str(project.id), "identifier": str(item.id), "assignee_ids": [str(create_user.id)]},
        )
        assert "error" not in result, result
        item.refresh_from_db()
        assert list(item.assignees.values_list("id", flat=True)) == [create_user.id]


@pytest.mark.contract
class TestAssigneeLabelResolution:
    """"Assign to X" resolves a member by UUID, email or display name, and a
    label by UUID or name — and reports anything that does not map to this
    project instead of dropping it silently."""

    @pytest.mark.django_db
    def test_assignee_resolves_by_email(self, project, item, create_user):
        bob = _member(project, create_user, "bob@example.com")
        result = execute_action(
            create_user,
            project.workspace.slug,
            "update_work_item",
            {"project_id": str(project.id), "identifier": str(item.id), "assignee_ids": ["bob@example.com"]},
        )
        assert "error" not in result, result
        assert result.get("unresolved") is None
        item.refresh_from_db()
        assert list(item.assignees.values_list("id", flat=True)) == [bob.id]

    @pytest.mark.django_db
    def test_assignee_resolves_by_display_name(self, project, item, create_user):
        bob = _member(project, create_user, "bob@example.com", display_name="Bob Smith")
        result = execute_action(
            create_user,
            project.workspace.slug,
            "update_work_item",
            {"project_id": str(project.id), "identifier": str(item.id), "assignee_ids": ["Bob Smith"]},
        )
        assert "error" not in result, result
        assert result.get("unresolved") is None
        item.refresh_from_db()
        assert list(item.assignees.values_list("id", flat=True)) == [bob.id]

    @pytest.mark.django_db
    def test_non_member_is_rejected_with_a_clear_message(self, project, item, create_user):
        from plane.utils.ai_copilot import _proposal_problem

        result = execute_action(
            create_user,
            project.workspace.slug,
            "update_work_item",
            {"project_id": str(project.id), "identifier": str(item.id), "assignee_ids": ["nobody@example.com"]},
        )
        # The item still updates, but the bad reference is reported, not dropped.
        assert "error" not in result, result
        assert result["unresolved"] == ["not a project member: nobody@example.com"]
        item.refresh_from_db()
        assert item.assignees.count() == 0

        # The same reference is rejected at proposal time, before a card exists.
        problem = _proposal_problem(
            create_user,
            project.workspace.slug,
            "update_work_item",
            {"project_id": str(project.id), "identifier": str(item.id), "assignee_ids": ["nobody@example.com"]},
        )
        assert problem == "not a project member: nobody@example.com"

    @pytest.mark.django_db
    def test_label_resolves_by_name(self, project, item, create_user):
        label = Label.objects.create(name="Bug", project=project, workspace=project.workspace, color="#f00")
        result = execute_action(
            create_user,
            project.workspace.slug,
            "update_work_item",
            {"project_id": str(project.id), "identifier": str(item.id), "label_ids": ["Bug"]},
        )
        assert "error" not in result, result
        assert result.get("unresolved") is None
        item.refresh_from_db()
        assert list(item.labels.values_list("id", flat=True)) == [label.id]

    @pytest.mark.django_db
    def test_bulk_update_resolves_by_email_and_reports_unknown(self, project, item, create_user):
        bob = _member(project, create_user, "bob@example.com")
        second = _other_item(project, create_user, "Second")
        result = execute_action(
            create_user,
            project.workspace.slug,
            "update_work_items",
            {
                "project_id": str(project.id),
                "identifiers": [str(item.id), str(second.id)],
                "assignee_ids": ["bob@example.com", "nobody@example.com"],
            },
        )
        assert "error" not in result, result
        assert result["updated_count"] == 2
        assert result["unresolved"] == ["not a project member: nobody@example.com"]
        item.refresh_from_db()
        second.refresh_from_db()
        assert list(item.assignees.values_list("id", flat=True)) == [bob.id]
        assert list(second.assignees.values_list("id", flat=True)) == [bob.id]


@pytest.mark.contract
class TestBulkEdit:
    @pytest.mark.django_db
    def test_one_change_applies_to_every_item(self, project, item, create_user):
        second = _other_item(project, create_user, "Second")
        result = execute_action(
            create_user,
            project.workspace.slug,
            "update_work_items",
            {"project_id": str(project.id), "identifiers": [str(item.id), str(second.id)], "priority": "urgent"},
        )
        assert "error" not in result, result
        assert result["updated_count"] == 2
        item.refresh_from_db()
        second.refresh_from_db()
        assert item.priority == "urgent" and second.priority == "urgent"

    @pytest.mark.django_db
    def test_missing_items_are_reported(self, project, item, create_user):
        result = execute_action(
            create_user,
            project.workspace.slug,
            "update_work_items",
            {
                "project_id": str(project.id),
                "identifiers": [str(item.id), str(uuid.uuid4())],
                "priority": "low",
            },
        )
        assert "error" not in result, result
        assert result["updated_count"] == 1
        assert len(result["missing"]) == 1

    @pytest.mark.django_db
    def test_nothing_to_update_is_refused(self, project, item, create_user):
        result = execute_action(
            create_user,
            project.workspace.slug,
            "update_work_items",
            {"project_id": str(project.id), "identifiers": [str(item.id)]},
        )
        assert "error" in result

    @pytest.mark.django_db
    def test_a_stranger_cannot_bulk_edit(self, project, item, stranger):
        result = execute_action(
            stranger,
            project.workspace.slug,
            "update_work_items",
            {"project_id": str(project.id), "identifiers": [str(item.id)], "priority": "urgent"},
        )
        assert "error" in result
        item.refresh_from_db()
        assert item.priority != "urgent"


@pytest.mark.contract
class TestBulkScope:
    """A ``scope`` object resolves server-side, so the model targets "everything in
    module A / state X / saved view Y" without hand-paginating a list."""

    @pytest.mark.django_db
    def test_a_module_scope_updates_every_item_in_the_module(self, project, item, create_user):
        module = Module.objects.create(name="API", project=project, workspace=project.workspace)
        inside = _other_item(project, create_user, "Inside")
        ModuleIssue.objects.create(module=module, issue=item, project=project, workspace=project.workspace)
        ModuleIssue.objects.create(module=module, issue=inside, project=project, workspace=project.workspace)
        outside = _other_item(project, create_user, "Outside")

        result = execute_action(
            create_user,
            project.workspace.slug,
            "update_work_items",
            {"project_id": str(project.id), "scope": {"module_ids": [str(module.id)]}, "priority": "urgent"},
        )
        assert "error" not in result, result
        assert result["updated_count"] == 2
        item.refresh_from_db()
        inside.refresh_from_db()
        outside.refresh_from_db()
        assert item.priority == "urgent" and inside.priority == "urgent"
        assert outside.priority != "urgent"

    @pytest.mark.django_db
    def test_a_module_scope_assigns_a_member_to_every_item(self, project, item, create_user):
        # "Assign everything in module A to Bob" is one card: the scope names the
        # module and assignee_ids names the member, with no explicit id list.
        module = Module.objects.create(name="API", project=project, workspace=project.workspace)
        inside = _other_item(project, create_user, "Inside")
        ModuleIssue.objects.create(module=module, issue=item, project=project, workspace=project.workspace)
        ModuleIssue.objects.create(module=module, issue=inside, project=project, workspace=project.workspace)
        outside = _other_item(project, create_user, "Outside")

        result = execute_action(
            create_user,
            project.workspace.slug,
            "update_work_items",
            {
                "project_id": str(project.id),
                "scope": {"module_ids": [str(module.id)]},
                "assignee_ids": [str(create_user.id)],
            },
        )
        assert "error" not in result, result
        assert result["updated_count"] == 2
        item.refresh_from_db()
        inside.refresh_from_db()
        outside.refresh_from_db()
        assert list(item.assignees.values_list("id", flat=True)) == [create_user.id]
        assert list(inside.assignees.values_list("id", flat=True)) == [create_user.id]
        assert outside.assignees.count() == 0

    @pytest.mark.django_db
    def test_a_module_scope_replaces_labels_and_dates(self, project, item, create_user):
        # The same scope drives the non-assignee bulk changes too: labels and
        # dates, exercised through the through-model fix shared with assignees.
        module = Module.objects.create(name="API", project=project, workspace=project.workspace)
        inside = _other_item(project, create_user, "Inside")
        ModuleIssue.objects.create(module=module, issue=item, project=project, workspace=project.workspace)
        ModuleIssue.objects.create(module=module, issue=inside, project=project, workspace=project.workspace)
        outside = _other_item(project, create_user, "Outside")
        label = Label.objects.create(name="Bug", project=project, workspace=project.workspace, color="#f00")

        result = execute_action(
            create_user,
            project.workspace.slug,
            "update_work_items",
            {
                "project_id": str(project.id),
                "scope": {"module_ids": [str(module.id)]},
                "label_ids": [str(label.id)],
                "target_date": "2026-12-31",
            },
        )
        assert "error" not in result, result
        assert result["updated_count"] == 2
        item.refresh_from_db()
        inside.refresh_from_db()
        outside.refresh_from_db()
        assert list(item.labels.values_list("id", flat=True)) == [label.id]
        assert list(inside.labels.values_list("id", flat=True)) == [label.id]
        assert item.target_date.isoformat() == "2026-12-31"
        assert inside.target_date.isoformat() == "2026-12-31"
        assert outside.labels.count() == 0

    @pytest.mark.django_db
    def test_a_state_scope_updates_only_matching_items(self, project, item, create_user):
        started = State.objects.create(
            project=project, workspace=project.workspace, name="Doing", group="started", color="#000"
        )
        backlog = State.objects.create(
            project=project, workspace=project.workspace, name="Todo", group="backlog", color="#000"
        )
        item.state = started
        item.save(update_fields=["state", "updated_at"])
        other = _other_item(project, create_user, "Other")
        other.state = backlog
        other.save(update_fields=["state", "updated_at"])

        result = execute_action(
            create_user,
            project.workspace.slug,
            "update_work_items",
            {"project_id": str(project.id), "scope": {"state_ids": [str(started.id)]}, "priority": "low"},
        )
        assert "error" not in result, result
        item.refresh_from_db()
        other.refresh_from_db()
        assert item.priority == "low"
        assert other.priority != "low"

    @pytest.mark.django_db
    def test_a_saved_view_scope_is_resolved(self, project, item, create_user):
        from plane.db.models import IssueView

        second = _other_item(project, create_user, "Second")
        item.priority = "high"
        item.save(update_fields=["priority", "updated_at"])
        view = IssueView.objects.create(
            workspace=project.workspace,
            project=project,
            owned_by=create_user,
            name="High only",
            filters={"priority": ["high"]},
        )

        result = execute_action(
            create_user,
            project.workspace.slug,
            "update_work_items",
            {"project_id": str(project.id), "scope": {"view_id": str(view.id)}, "priority": "urgent"},
        )
        assert "error" not in result, result
        item.refresh_from_db()
        second.refresh_from_db()
        assert item.priority == "urgent"
        assert second.priority != "urgent"

    @pytest.mark.django_db
    def test_a_scope_merges_with_explicit_identifiers(self, project, item, create_user):
        second = _other_item(project, create_user, "Second")
        third = _other_item(project, create_user, "Third")

        result = execute_action(
            create_user,
            project.workspace.slug,
            "update_work_items",
            {
                "project_id": str(project.id),
                "identifiers": [str(item.id)],
                "scope": {"query": "Third"},
                "priority": "high",
            },
        )
        assert "error" not in result, result
        assert result["updated_count"] == 2
        item.refresh_from_db()
        third.refresh_from_db()
        second.refresh_from_db()
        assert item.priority == "high" and third.priority == "high"
        assert second.priority != "high"

    @pytest.mark.django_db
    def test_an_unresolvable_scope_is_an_error(self, project, item, create_user):
        result = execute_action(
            create_user,
            project.workspace.slug,
            "update_work_items",
            {"project_id": str(project.id), "scope": {"view_id": str(uuid.uuid4())}, "priority": "urgent"},
        )
        assert "error" in result

    @pytest.mark.django_db
    def test_the_card_names_the_scope_with_a_count(self, project, item, create_user):
        module = Module.objects.create(name="API", project=project, workspace=project.workspace)
        inside = _other_item(project, create_user, "Inside")
        ModuleIssue.objects.create(module=module, issue=item, project=project, workspace=project.workspace)
        ModuleIssue.objects.create(module=module, issue=inside, project=project, workspace=project.workspace)

        description = describe_action(
            create_user,
            project.workspace.slug,
            "update_work_items",
            {"project_id": str(project.id), "scope": {"module_ids": [str(module.id)]}, "priority": "urgent"},
        )
        assert "2 work item" in description
        assert "CAP-" in description
        assert "(priority)" in description


@pytest.mark.contract
class TestRelations:
    @pytest.mark.django_db
    def test_blocks_is_stored_as_blocked_by_in_reverse(self, project, item, create_user):
        target = _other_item(project, create_user)
        result = execute_action(
            create_user,
            project.workspace.slug,
            "add_work_item_relation",
            {
                "project_id": str(project.id),
                "identifier": str(item.id),
                "identifiers": [str(target.id)],
                "relation_type": "blocks",
            },
        )
        assert "error" not in result, result
        assert IssueRelation.objects.filter(issue=target, related_issue=item, relation_type="blocked_by").exists()

    @pytest.mark.django_db
    def test_relates_to_is_recorded(self, project, item, create_user):
        target = _other_item(project, create_user)
        result = execute_action(
            create_user,
            project.workspace.slug,
            "add_work_item_relation",
            {
                "project_id": str(project.id),
                "identifier": str(item.id),
                "identifiers": [str(target.id)],
                "relation_type": "relates_to",
            },
        )
        assert "error" not in result, result
        assert IssueRelation.objects.filter(issue=item, related_issue=target, relation_type="relates_to").exists()

    @pytest.mark.django_db
    def test_a_missing_target_is_reported(self, project, item, create_user):
        result = execute_action(
            create_user,
            project.workspace.slug,
            "add_work_item_relation",
            {
                "project_id": str(project.id),
                "identifier": str(item.id),
                "identifiers": [str(uuid.uuid4())],
                "relation_type": "relates_to",
            },
        )
        assert "error" in result

    @pytest.mark.django_db
    def test_a_relation_can_be_removed(self, project, item, create_user):
        target = _other_item(project, create_user)
        execute_action(
            create_user,
            project.workspace.slug,
            "add_work_item_relation",
            {
                "project_id": str(project.id),
                "identifier": str(item.id),
                "identifiers": [str(target.id)],
                "relation_type": "relates_to",
            },
        )
        result = execute_action(
            create_user,
            project.workspace.slug,
            "remove_work_item_relation",
            {
                "project_id": str(project.id),
                "identifier": str(item.id),
                "related_identifier": str(target.id),
                "relation_type": "relates_to",
            },
        )
        assert "error" not in result, result
        assert result["removed"] == 1


@pytest.mark.contract
class TestLinks:
    @pytest.mark.django_db
    def test_a_link_is_added(self, project, item, create_user):
        result = execute_action(
            create_user,
            project.workspace.slug,
            "add_work_item_link",
            {"project_id": str(project.id), "identifier": str(item.id), "url": "example.com/docs"},
        )
        assert "error" not in result, result
        assert item.issue_link.get().url == "http://example.com/docs"

    @pytest.mark.django_db
    def test_a_duplicate_link_is_refused(self, project, item, create_user):
        from plane.db.models import IssueLink

        IssueLink.objects.create(
            issue=item,
            url="http://example.com/docs",
            project_id=project.id,
            workspace=project.workspace,
            created_by=create_user,
        )
        result = execute_action(
            create_user,
            project.workspace.slug,
            "add_work_item_link",
            {"project_id": str(project.id), "identifier": str(item.id), "url": "http://example.com/docs"},
        )
        assert "error" in result

    @pytest.mark.django_db
    def test_an_empty_url_is_refused(self, project, item, create_user):
        result = execute_action(
            create_user,
            project.workspace.slug,
            "add_work_item_link",
            {"project_id": str(project.id), "identifier": str(item.id), "url": "   "},
        )
        assert "error" in result


@pytest.mark.contract
class TestAttachments:
    @pytest.mark.django_db
    def test_a_vault_file_is_attached(self, project, item, create_user):
        vault_asset = FileAsset.objects.create(
            attributes={"name": "tenancy.md", "type": "text/markdown", "size": 10},
            asset="tests/tenancy.md",
            size=10,
            user=create_user,
            created_by=create_user,
            entity_type=FileAsset.EntityTypeContext.PROJECT_VAULT,
            project=project,
            workspace=project.workspace,
            is_uploaded=True,
        )
        ProjectVaultFile.objects.create(
            project=project, workspace=project.workspace, asset=vault_asset, folder=None, name="tenancy.md"
        )
        result = execute_action(
            create_user,
            project.workspace.slug,
            "add_work_item_attachment",
            {
                "project_id": str(project.id),
                "identifier": str(item.id),
                "source": "vault",
                "vault_path": "/tenancy.md",
            },
        )
        assert "error" not in result, result
        attachment = FileAsset.objects.get(entity_type=FileAsset.EntityTypeContext.ISSUE_ATTACHMENT, issue=item)
        assert attachment.asset.name == "tests/tenancy.md"
        assert attachment.is_uploaded is True

    @pytest.mark.django_db
    def test_a_missing_vault_file_is_refused(self, project, item, create_user):
        result = execute_action(
            create_user,
            project.workspace.slug,
            "add_work_item_attachment",
            {"project_id": str(project.id), "identifier": str(item.id), "source": "vault", "vault_path": "/nope.md"},
        )
        assert "error" in result

    @pytest.mark.django_db
    def test_a_chat_attachment_is_attached(self, project, item, create_user):
        chat_asset = FileAsset.objects.create(
            attributes={"name": "architecture.md", "type": "text/markdown", "size": 10},
            asset="tests/architecture.md",
            size=10,
            user=create_user,
            created_by=create_user,
            entity_type=FileAsset.EntityTypeContext.COPILOT_ATTACHMENT,
            workspace=project.workspace,
            is_uploaded=True,
        )
        result = execute_action(
            create_user,
            project.workspace.slug,
            "add_work_item_attachment",
            {
                "project_id": str(project.id),
                "identifier": str(item.id),
                "source": "chat",
                "attachment_id": str(chat_asset.id),
            },
        )
        assert "error" not in result, result
        attachment = FileAsset.objects.get(entity_type=FileAsset.EntityTypeContext.ISSUE_ATTACHMENT, issue=item)
        assert attachment.asset.name == "tests/architecture.md"
        assert attachment.is_uploaded is True

    @pytest.mark.django_db
    def test_a_missing_chat_attachment_is_refused(self, project, item, create_user):
        result = execute_action(
            create_user,
            project.workspace.slug,
            "add_work_item_attachment",
            {
                "project_id": str(project.id),
                "identifier": str(item.id),
                "source": "chat",
                "attachment_id": str(uuid.uuid4()),
            },
        )
        assert "error" in result
        assert "could not be found" in result["error"]

    @pytest.mark.django_db
    def test_someone_elses_chat_attachment_is_refused(self, project, item, create_user):
        other = User.objects.create(email="other@example.com", username="other-member")
        chat_asset = FileAsset.objects.create(
            attributes={"name": "private.md", "type": "text/markdown", "size": 10},
            asset="tests/private.md",
            size=10,
            user=other,
            created_by=other,
            entity_type=FileAsset.EntityTypeContext.COPILOT_ATTACHMENT,
            workspace=project.workspace,
            is_uploaded=True,
        )
        result = execute_action(
            create_user,
            project.workspace.slug,
            "add_work_item_attachment",
            {
                "project_id": str(project.id),
                "identifier": str(item.id),
                "source": "chat",
                "attachment_id": str(chat_asset.id),
            },
        )
        assert "error" in result
        assert "could not be found" in result["error"]


@pytest.mark.contract
class TestReactions:
    @pytest.mark.django_db
    def test_a_reaction_is_added_and_removed(self, project, item, create_user):
        added = execute_action(
            create_user,
            project.workspace.slug,
            "add_work_item_reaction",
            {"project_id": str(project.id), "identifier": str(item.id), "reaction": "👍"},
        )
        assert "error" not in added, added
        assert item.issue_reactions.filter(actor=create_user, reaction="👍").exists()

        removed = execute_action(
            create_user,
            project.workspace.slug,
            "remove_work_item_reaction",
            {"project_id": str(project.id), "identifier": str(item.id), "reaction": "👍"},
        )
        assert "error" not in removed, removed
        assert not item.issue_reactions.filter(reaction="👍", deleted_at__isnull=True).exists()

    @pytest.mark.django_db
    def test_a_stranger_cannot_react(self, project, item, stranger):
        result = execute_action(
            stranger,
            project.workspace.slug,
            "add_work_item_reaction",
            {"project_id": str(project.id), "identifier": str(item.id), "reaction": "👍"},
        )
        assert "error" in result


@pytest.mark.contract
class TestSubscribers:
    @pytest.mark.django_db
    def test_a_member_is_subscribed_and_unsubscribed(self, project, item, create_user):
        member = User.objects.create(email="member@example.com", username="member")
        ProjectMember.objects.create(
            workspace=project.workspace, project=project, member=member, role=20, is_active=True
        )

        added = execute_action(
            create_user,
            project.workspace.slug,
            "add_work_item_subscribers",
            {"project_id": str(project.id), "identifier": str(item.id), "user_ids": [str(member.id)]},
        )
        assert "error" not in added, added
        assert IssueSubscriber.objects.filter(issue=item, subscriber=member).exists()

        removed = execute_action(
            create_user,
            project.workspace.slug,
            "remove_work_item_subscribers",
            {"project_id": str(project.id), "identifier": str(item.id), "user_ids": [str(member.id)]},
        )
        assert "error" not in removed, removed
        assert not IssueSubscriber.objects.filter(issue=item, subscriber=member, deleted_at__isnull=True).exists()

    @pytest.mark.django_db
    def test_a_non_member_is_not_subscribed(self, project, item, create_user):
        outsider = User.objects.create(email="outsider@example.com", username="outsider-user")
        result = execute_action(
            create_user,
            project.workspace.slug,
            "add_work_item_subscribers",
            {"project_id": str(project.id), "identifier": str(item.id), "user_ids": [str(outsider.id)]},
        )
        assert "error" not in result, result
        assert result["added"] == 0


@pytest.mark.contract
class TestRestore:
    @pytest.mark.django_db
    def test_an_archived_item_is_restored(self, project, item, create_user):
        item.archived_at = "2026-01-01"
        item.save(update_fields=["archived_at", "updated_at"])
        assert Issue.issue_objects.filter(pk=item.id).exists() is False

        result = execute_action(
            create_user,
            project.workspace.slug,
            "restore_work_item",
            {"project_id": str(project.id), "identifier": str(item.id)},
        )
        assert "error" not in result, result
        item.refresh_from_db()
        assert item.archived_at is None
        assert Issue.issue_objects.filter(pk=item.id).exists() is True

    @pytest.mark.django_db
    def test_a_stranger_cannot_restore(self, project, item, stranger, create_user):
        item.archived_at = "2026-01-01"
        item.save(update_fields=["archived_at", "updated_at"])
        result = execute_action(
            stranger,
            project.workspace.slug,
            "restore_work_item",
            {"project_id": str(project.id), "identifier": str(item.id)},
        )
        assert "error" in result


@pytest.mark.contract
class TestReads:
    @pytest.mark.django_db
    def test_activity_is_listed_and_not_found_is_clean(self, project, item, create_user):
        from plane.db.models import IssueActivity

        IssueActivity.objects.create(
            project=project,
            workspace=project.workspace,
            issue=item,
            verb="updated",
            field="priority",
            old_value="low",
            new_value="high",
            actor=create_user,
        )
        result = run_read_tool(
            create_user,
            project.workspace.slug,
            "list_work_item_activity",
            {"project_id": str(project.id), "identifier": str(item.id)},
        )
        assert "error" not in result, result
        assert result["identifier"].startswith("CAP-")
        assert any(entry["field"] == "priority" for entry in result["activity"])

        missing = run_read_tool(
            create_user,
            project.workspace.slug,
            "list_work_item_activity",
            {"project_id": str(project.id), "identifier": str(uuid.uuid4())},
        )
        assert "error" in missing

    @pytest.mark.django_db
    def test_versions_are_listed(self, project, item, create_user):
        IssueVersion.objects.create(
            project=project,
            workspace=project.workspace,
            issue=item,
            owned_by=create_user,
            name="Tenancy plan",
            priority="high",
        )
        result = run_read_tool(
            create_user,
            project.workspace.slug,
            "list_work_item_versions",
            {"project_id": str(project.id), "identifier": str(item.id)},
        )
        assert "error" not in result, result
        assert len(result["versions"]) == 1
        assert result["versions"][0]["name"] == "Tenancy plan"

    @pytest.mark.django_db
    def test_description_versions_are_listed(self, project, item, create_user):
        from django.utils import timezone

        older = IssueDescriptionVersion.objects.create(
            project=project,
            workspace=project.workspace,
            issue=item,
            owned_by=create_user,
            description_html="<p>The old tenancy plan</p>",
            description_stripped="The old tenancy plan",
            last_saved_at=timezone.now() - timezone.timedelta(days=1),
        )
        newer = IssueDescriptionVersion.objects.create(
            project=project,
            workspace=project.workspace,
            issue=item,
            owned_by=create_user,
            description_html="<p>The new tenancy plan</p>",
            description_stripped="The new tenancy plan",
            last_saved_at=timezone.now(),
        )
        result = run_read_tool(
            create_user,
            project.workspace.slug,
            "list_work_item_description_versions",
            {"project_id": str(project.id), "identifier": str(item.id)},
        )
        assert "error" not in result, result
        assert result["identifier"].startswith("CAP-")
        assert result["count"] == 2
        # Newest first, and the payload carries saved_at and owned_by.
        assert [v["id"] for v in result["versions"]] == [str(newer.id), str(older.id)]
        first = result["versions"][0]
        assert first["description"] == "The new tenancy plan"
        assert first["owned_by"] == create_user.email
        assert first["saved_at"] is not None
        # HTML is opt-in.
        assert "description_html" not in first

        with_html = run_read_tool(
            create_user,
            project.workspace.slug,
            "list_work_item_description_versions",
            {"project_id": str(project.id), "identifier": str(item.id), "include_html": True},
        )
        assert with_html["versions"][0]["description_html"] == "<p>The new tenancy plan</p>"

        missing = run_read_tool(
            create_user,
            project.workspace.slug,
            "list_work_item_description_versions",
            {"project_id": str(project.id), "identifier": str(uuid.uuid4())},
        )
        assert "error" in missing

    @pytest.mark.django_db
    def test_a_description_version_restores_the_description(self, project, item, create_user):
        from django.utils import timezone

        item.description_html = "<p>Current body</p>"
        item.description_stripped = "Current body"
        item.save()
        older = IssueDescriptionVersion.objects.create(
            project=project,
            workspace=project.workspace,
            issue=item,
            owned_by=create_user,
            description_html="<p>The old tenancy plan</p>",
            last_saved_at=timezone.now() - timezone.timedelta(days=1),
        )
        result = execute_action(
            create_user,
            project.workspace.slug,
            "restore_work_item_description",
            {"project_id": str(project.id), "identifier": str(item.id), "version_id": str(older.id)},
        )
        assert "error" not in result, result
        assert result["restored"] is True
        item.refresh_from_db()
        assert item.description_html == "<p>The old tenancy plan</p>"
        # The stripped text is re-derived when the version did not carry it.
        assert item.description_stripped == "The old tenancy plan"

        # The body that was replaced was captured as a new version first, so
        # history is never destroyed and the restore can itself be reverted.
        captured = IssueDescriptionVersion.objects.get(pk=result["previous_version_id"])
        assert captured.description_html == "<p>Current body</p>"
        assert captured.owned_by_id == create_user.id

        again = execute_action(
            create_user,
            project.workspace.slug,
            "restore_work_item_description",
            {"project_id": str(project.id), "identifier": str(item.id), "version_id": captured.id},
        )
        assert "error" not in again, again
        item.refresh_from_db()
        assert item.description_html == "<p>Current body</p>"
        assert IssueDescriptionVersion.objects.filter(issue=item).count() == 3

    @pytest.mark.django_db
    def test_a_version_from_another_item_is_refused(self, project, item, create_user):
        other = _other_item(project, create_user, "Other")
        foreign = IssueDescriptionVersion.objects.create(
            project=project,
            workspace=project.workspace,
            issue=other,
            owned_by=create_user,
            description_html="<p>Not your version</p>",
        )
        result = execute_action(
            create_user,
            project.workspace.slug,
            "restore_work_item_description",
            {"project_id": str(project.id), "identifier": str(item.id), "version_id": str(foreign.id)},
        )
        assert "error" in result
        item.refresh_from_db()
        assert "Not your version" not in item.description_html

    @pytest.mark.django_db
    def test_script_inside_a_version_is_stripped_on_restore(self, project, item, create_user):
        hostile = IssueDescriptionVersion.objects.create(
            project=project,
            workspace=project.workspace,
            issue=item,
            owned_by=create_user,
            description_html="<p>Safe</p><script>alert(1)</script>",
        )
        result = execute_action(
            create_user,
            project.workspace.slug,
            "restore_work_item_description",
            {"project_id": str(project.id), "identifier": str(item.id), "version_id": str(hostile.id)},
        )
        assert "error" not in result, result
        item.refresh_from_db()
        assert "Safe" in item.description_html
        assert "<script" not in item.description_html

    @pytest.mark.django_db
    def test_a_missing_version_is_refused(self, project, item, create_user):
        result = execute_action(
            create_user,
            project.workspace.slug,
            "restore_work_item_description",
            {"project_id": str(project.id), "identifier": str(item.id), "version_id": str(uuid.uuid4())},
        )
        assert "error" in result

    @pytest.mark.django_db
    def test_archived_items_are_listed_and_paged(self, project, item, create_user):
        for i in range(26):
            archived = _other_item(project, create_user, f"Archived {i}")
            archived.archived_at = "2026-01-01"
            archived.save(update_fields=["archived_at", "updated_at"])
        first = run_read_tool(
            create_user, project.workspace.slug, "list_archived_work_items", {"project_id": str(project.id)}
        )
        assert "error" not in first, first
        assert first["count"] >= 26
        assert first["truncated"] is True
        assert first["next_cursor"] is not None
        assert len(first["archived_items"]) == 25

        second = run_read_tool(
            create_user,
            project.workspace.slug,
            "list_archived_work_items",
            {"project_id": str(project.id), "cursor": first["next_cursor"]},
        )
        assert len(second["archived_items"]) >= 1

    @pytest.mark.django_db
    def test_deleted_items_are_listed(self, project, item, create_user):
        for i in range(3):
            doomed = _other_item(project, create_user, f"Doomed {i}")
            doomed.delete()
        result = run_read_tool(
            create_user, project.workspace.slug, "list_deleted_work_items", {"project_id": str(project.id)}
        )
        assert "error" not in result, result
        assert result["count"] >= 3
        assert any(entry["name"].startswith("Doomed") for entry in result["deleted_items"])

    @pytest.mark.django_db
    def test_a_stranger_cannot_see_the_shelves(self, project, item, stranger):
        item.archived_at = "2026-01-01"
        item.save(update_fields=["archived_at", "updated_at"])
        for name in ("list_archived_work_items", "list_deleted_work_items"):
            result = run_read_tool(stranger, project.workspace.slug, name, {"project_id": str(project.id)})
            assert "error" in result
