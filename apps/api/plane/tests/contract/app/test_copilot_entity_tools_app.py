# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The copilot's module / view / page write tools.

Covers the two acceptance scenarios — "make me a view of my overdue
high-priority items" and "create a module and fill it with work items in one
request" — plus the per-tool matrix of allowed, permission-refused, not-found
and paging. Every write resolves against the signed-in user's membership and
the entity's ownership the way the UI endpoints do.
"""

from datetime import timedelta
import uuid

import pytest
from django.utils import timezone

from plane.db.models import (
    Issue,
    IssueView,
    Module,
    ModuleIssue,
    ModuleLink,
    Page,
    PageComment,
    PageVersion,
    Project,
    ProjectMember,
    ProjectPage,
    State,
    User,
    WorkspaceMember,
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


@pytest.fixture
def project(workspace, create_user):
    project = Project.objects.create(name="Cap", identifier="CAP", workspace=workspace)
    ProjectMember.objects.create(workspace=workspace, project=project, member=create_user, role=20, is_active=True)
    return project


@pytest.fixture
def member(workspace):
    user = User.objects.create(email="member-entity@example.com", username=f"member-entity-{uuid.uuid4().hex[:6]}")
    WorkspaceMember.objects.create(workspace=workspace, member=user, role=15, is_active=True)
    return user


@pytest.fixture
def project_member(project, member):
    ProjectMember.objects.create(workspace=project.workspace, project=project, member=member, role=15, is_active=True)
    return member


@pytest.fixture
def stranger():
    return User.objects.create(email="stranger-entity@example.com", username=f"stranger-entity-{uuid.uuid4().hex[:6]}")


def _module(project, create_user, name="API", **kwargs):
    return Module.objects.create(
        project=project, workspace=project.workspace, name=name, created_by=create_user, **kwargs
    )


def _page(project, create_user, name="Spec", description_html="<p></p>", access=0, **kwargs):
    page = Page.objects.create(
        workspace=project.workspace,
        name=name,
        description_html=description_html,
        owned_by=create_user,
        access=access,  # public by default
        **kwargs,
    )
    ProjectPage.objects.create(project=project, page=page, workspace=project.workspace, created_by=create_user)
    return page


def _view(project, create_user, **kwargs):
    return IssueView.objects.create(
        workspace=project.workspace,
        project=project,
        owned_by=create_user,
        name=kwargs.pop("name", "All work"),
        **kwargs,
    )


def _state(project, group, name=None):
    return State.objects.create(
        project=project,
        workspace=project.workspace,
        name=name or group,
        group=group,
        color="#000000",
    )


def _filter_issues(project, rich_filters):
    """Apply a view's rich_filters the way the issues endpoint does."""
    from plane.utils.filters.filter_backend import ComplexFilterBackend
    from plane.utils.filters.filterset import IssueFilterSet

    queryset = Issue.issue_objects.filter(project=project, workspace__slug=project.workspace.slug)
    view = type("V", (), {"filterset_class": IssueFilterSet, "complex_filter_max_depth": 5})()
    return ComplexFilterBackend().filter_queryset(None, queryset, view, filter_data=rich_filters)


@pytest.mark.unit
class TestToolRegistry:
    def test_writes_are_mutating(self):
        for tool in (
            "create_module",
            "create_modules",
            "update_module",
            "add_module_link",
            "remove_module_link",
            "remove_work_items_from_module",
            "move_work_items",
            "restore_module",
            "create_view",
            "update_view",
            "update_page",
            "append_page_section",
            "duplicate_page",
            "set_page_lock",
            "set_page_access",
        ):
            assert tool in MUTATING_TOOLS
            assert tool in ALL_TOOLS

    def test_deletes_are_destructive(self):
        for tool in (
            "archive_module",
            "delete_module",
            "delete_view",
            "restore_page_version",
            "archive_page",
            "delete_page",
        ):
            assert tool in DESTRUCTIVE_TOOLS
            assert is_destructive(tool)

    def test_restore_and_page_version_read_are_not_destructive(self):
        assert "restore_module" not in DESTRUCTIVE_TOOLS
        assert "list_page_versions" in READ_TOOLS
        assert "list_page_versions" not in DESTRUCTIVE_TOOLS


@pytest.mark.contract
class TestCreateModule:
    @pytest.mark.django_db
    def test_a_module_is_created(self, project, create_user):
        result = execute_action(
            create_user,
            project.workspace.slug,
            "create_module",
            {"project_id": str(project.id), "name": "Payments", "status": "planned"},
        )
        assert "error" not in result, result
        module = Module.objects.get(pk=result["id"])
        assert module.name == "Payments"
        assert module.status == "planned"

    @pytest.mark.django_db
    def test_a_module_can_be_created_and_filled_in_one_request(self, project, create_user):
        result = execute_action(
            create_user,
            project.workspace.slug,
            "create_module",
            {
                "project_id": str(project.id),
                "name": "Payments",
                "items": [
                    {"name": "Collect cards", "priority": "high"},
                    {"name": "Refunds"},
                ],
            },
        )
        assert "error" not in result, result
        module = Module.objects.get(pk=result["id"])
        assert len(result["created_items"]) == 2
        ids = {i["identifier"] for i in result["created_items"]}
        assert len(ids) == 2
        # Both items are filed into the module.
        assert ModuleIssue.objects.filter(module=module).count() == 2

    @pytest.mark.django_db
    def test_duplicate_name_is_refused(self, project, create_user):
        _module(project, create_user, "Payments")
        result = execute_action(
            create_user, project.workspace.slug, "create_module", {"project_id": str(project.id), "name": "Payments"}
        )
        assert "error" in result

    @pytest.mark.django_db
    def test_a_stranger_cannot_create(self, project, stranger):
        result = execute_action(
            stranger, project.workspace.slug, "create_module", {"project_id": str(project.id), "name": "Nope"}
        )
        assert "error" in result


@pytest.mark.contract
class TestCreateModules:
    @pytest.mark.django_db
    def test_multiple_modules_are_created_in_one_call(self, project, create_user):
        result = execute_action(
            create_user,
            project.workspace.slug,
            "create_modules",
            {
                "project_id": str(project.id),
                "items": [
                    {"name": "Payments", "status": "planned"},
                    {"name": "Onboarding", "description": "Get users set up"},
                ],
            },
        )
        assert "error" not in result, result
        assert len(result["created"]) == 2
        ids = {entry["id"] for entry in result["created"]}
        modules = Module.objects.filter(pk__in=ids)
        assert {module.name for module in modules} == {"Payments", "Onboarding"}

    @pytest.mark.django_db
    def test_lead_members_and_dates_are_set(self, project, create_user, project_member):
        result = execute_action(
            create_user,
            project.workspace.slug,
            "create_modules",
            {
                "project_id": str(project.id),
                "items": [
                    {
                        "name": "Payments",
                        "status": "in-progress",
                        "lead_id": str(create_user.id),
                        "member_ids": [str(project_member.id)],
                        "start_date": "2026-01-01",
                        "target_date": "2026-03-31",
                    }
                ],
            },
        )
        assert "error" not in result, result
        module = Module.objects.get(pk=result["created"][0]["id"])
        assert module.status == "in-progress"
        assert module.lead_id == create_user.id
        assert set(module.members.values_list("id", flat=True)) == {project_member.id}
        assert str(module.start_date) == "2026-01-01"
        assert str(module.target_date) == "2026-03-31"

    @pytest.mark.django_db
    def test_no_items_is_refused(self, project, create_user):
        result = execute_action(create_user, project.workspace.slug, "create_modules", {"project_id": str(project.id)})
        assert "error" in result

    @pytest.mark.django_db
    def test_duplicate_name_is_skipped_not_fatal(self, project, create_user):
        """A duplicate name is skipped (with a note) so the rest of the batch still
        creates, instead of one duplicate failing the whole card."""
        _module(project, create_user, "Payments")
        result = execute_action(
            create_user,
            project.workspace.slug,
            "create_modules",
            {"project_id": str(project.id), "items": [{"name": "Payments"}, {"name": "Refunds"}]},
        )
        assert "error" not in result, result
        assert [m["name"] for m in result["created"]] == ["Refunds"]
        assert result["skipped"] == ["Payments"]


@pytest.mark.contract
class TestUpdateModule:
    @pytest.mark.django_db
    def test_status_lead_and_members_are_set(self, project, create_user, project_member):
        module = _module(project, create_user)
        result = execute_action(
            create_user,
            project.workspace.slug,
            "update_module",
            {
                "project_id": str(project.id),
                "module_id": str(module.id),
                "status": "in-progress",
                "lead_id": str(create_user.id),
                "member_ids": [str(project_member.id)],
            },
        )
        assert "error" not in result, result
        module.refresh_from_db()
        assert module.status == "in-progress"
        assert module.lead_id == create_user.id
        assert set(module.members.values_list("id", flat=True)) == {project_member.id}

    @pytest.mark.django_db
    def test_nothing_to_update_is_refused(self, project, create_user):
        module = _module(project, create_user)
        result = execute_action(
            create_user,
            project.workspace.slug,
            "update_module",
            {"project_id": str(project.id), "module_id": str(module.id)},
        )
        assert "error" in result

    @pytest.mark.django_db
    def test_a_missing_module_is_not_found(self, project, create_user):
        result = execute_action(
            create_user,
            project.workspace.slug,
            "update_module",
            {"project_id": str(project.id), "module_id": str(uuid.uuid4()), "status": "completed"},
        )
        assert "error" in result


@pytest.mark.contract
class TestModuleLinksAndItems:
    @pytest.mark.django_db
    def test_a_link_is_added_and_removed(self, project, create_user):
        module = _module(project, create_user)
        added = execute_action(
            create_user,
            project.workspace.slug,
            "add_module_link",
            {"project_id": str(project.id), "module_id": str(module.id), "url": "example.com/docs", "title": "Docs"},
        )
        assert "error" not in added, added
        link = ModuleLink.objects.get(module=module)
        assert link.url == "http://example.com/docs"

        removed = execute_action(
            create_user,
            project.workspace.slug,
            "remove_module_link",
            {"project_id": str(project.id), "module_id": str(module.id), "link_id": str(link.id)},
        )
        assert "error" not in removed, removed
        assert removed["removed"] == 1
        assert not ModuleLink.objects.filter(module=module, deleted_at__isnull=True).exists()

    @pytest.mark.django_db
    def test_work_items_are_removed_from_a_module(self, project, create_user):
        module = _module(project, create_user)
        a = Issue.objects.create(project=project, workspace=project.workspace, name="One", created_by=create_user)
        b = Issue.objects.create(project=project, workspace=project.workspace, name="Two", created_by=create_user)
        ModuleIssue.objects.create(module=module, issue=a, project=project, workspace=project.workspace)
        ModuleIssue.objects.create(module=module, issue=b, project=project, workspace=project.workspace)

        result = execute_action(
            create_user,
            project.workspace.slug,
            "remove_work_items_from_module",
            {"project_id": str(project.id), "module_id": str(module.id), "identifiers": [str(a.id)]},
        )
        assert "error" not in result, result
        assert result["removed"] == 1
        assert ModuleIssue.objects.filter(module=module, issue=a, deleted_at__isnull=True).exists() is False
        assert ModuleIssue.objects.filter(module=module, issue=b, deleted_at__isnull=True).exists() is True

    @pytest.mark.django_db
    def test_work_items_are_added_to_a_module_by_scope(self, project, create_user):
        target = _module(project, create_user, "Target")
        source = _module(project, create_user, "Source")
        a = Issue.objects.create(project=project, workspace=project.workspace, name="One", created_by=create_user)
        b = Issue.objects.create(project=project, workspace=project.workspace, name="Two", created_by=create_user)
        ModuleIssue.objects.create(module=source, issue=a, project=project, workspace=project.workspace)
        ModuleIssue.objects.create(module=source, issue=b, project=project, workspace=project.workspace)

        result = execute_action(
            create_user,
            project.workspace.slug,
            "add_work_items_to_module",
            {"project_id": str(project.id), "module_id": str(target.id), "scope": {"module_ids": [str(source.id)]}},
        )
        assert "error" not in result, result
        assert result["added"] == 2
        assert ModuleIssue.objects.filter(module=target, deleted_at__isnull=True).count() == 2

    @pytest.mark.django_db
    def test_work_items_are_removed_from_a_module_by_scope(self, project, create_user):
        module = _module(project, create_user)
        a = Issue.objects.create(project=project, workspace=project.workspace, name="One", created_by=create_user)
        b = Issue.objects.create(project=project, workspace=project.workspace, name="Two", created_by=create_user)
        ModuleIssue.objects.create(module=module, issue=a, project=project, workspace=project.workspace)
        ModuleIssue.objects.create(module=module, issue=b, project=project, workspace=project.workspace)

        result = execute_action(
            create_user,
            project.workspace.slug,
            "remove_work_items_from_module",
            {"project_id": str(project.id), "module_id": str(module.id), "scope": {"query": "One"}},
        )
        assert "error" not in result, result
        assert result["removed"] == 1
        assert ModuleIssue.objects.filter(module=module, issue=a, deleted_at__isnull=True).exists() is False
        assert ModuleIssue.objects.filter(module=module, issue=b, deleted_at__isnull=True).exists() is True


@pytest.mark.contract
class TestMoveWorkItems:
    @pytest.mark.django_db
    def test_all_work_items_move_between_modules(self, project, create_user):
        source = _module(project, create_user, "Source")
        target = _module(project, create_user, "Target")
        a = Issue.objects.create(project=project, workspace=project.workspace, name="One", created_by=create_user)
        b = Issue.objects.create(project=project, workspace=project.workspace, name="Two", created_by=create_user)
        ModuleIssue.objects.create(module=source, issue=a, project=project, workspace=project.workspace)
        ModuleIssue.objects.create(module=source, issue=b, project=project, workspace=project.workspace)

        result = execute_action(
            create_user,
            project.workspace.slug,
            "move_work_items",
            {"project_id": str(project.id), "source_module_id": str(source.id), "target_module_id": str(target.id)},
        )
        assert "error" not in result, result
        assert result["moved"] == 2
        assert ModuleIssue.objects.filter(module=source, deleted_at__isnull=True).count() == 0
        assert ModuleIssue.objects.filter(module=target, deleted_at__isnull=True).count() == 2

    @pytest.mark.django_db
    def test_a_subset_moves_by_identifiers(self, project, create_user):
        source = _module(project, create_user, "Source")
        target = _module(project, create_user, "Target")
        a = Issue.objects.create(project=project, workspace=project.workspace, name="One", created_by=create_user)
        b = Issue.objects.create(project=project, workspace=project.workspace, name="Two", created_by=create_user)
        ModuleIssue.objects.create(module=source, issue=a, project=project, workspace=project.workspace)
        ModuleIssue.objects.create(module=source, issue=b, project=project, workspace=project.workspace)

        result = execute_action(
            create_user,
            project.workspace.slug,
            "move_work_items",
            {
                "project_id": str(project.id),
                "source_module_id": str(source.id),
                "target_module_id": str(target.id),
                "identifiers": [str(a.id)],
            },
        )
        assert "error" not in result, result
        assert result["moved"] == 1
        assert ModuleIssue.objects.filter(module=source, issue=a, deleted_at__isnull=True).exists() is False
        assert ModuleIssue.objects.filter(module=target, issue=a, deleted_at__isnull=True).exists() is True
        # The untouched item stays behind in the source.
        assert ModuleIssue.objects.filter(module=source, issue=b, deleted_at__isnull=True).exists() is True

    @pytest.mark.django_db
    def test_a_subset_moves_by_scope(self, project, create_user):
        source = _module(project, create_user, "Source")
        target = _module(project, create_user, "Target")
        a = Issue.objects.create(project=project, workspace=project.workspace, name="One", created_by=create_user)
        b = Issue.objects.create(project=project, workspace=project.workspace, name="Two", created_by=create_user)
        ModuleIssue.objects.create(module=source, issue=a, project=project, workspace=project.workspace)
        ModuleIssue.objects.create(module=source, issue=b, project=project, workspace=project.workspace)

        result = execute_action(
            create_user,
            project.workspace.slug,
            "move_work_items",
            {
                "project_id": str(project.id),
                "source_module_id": str(source.id),
                "target_module_id": str(target.id),
                "scope": {"query": "One"},
            },
        )
        assert "error" not in result, result
        assert result["moved"] == 1
        assert ModuleIssue.objects.filter(module=target, issue=a, deleted_at__isnull=True).exists() is True
        assert ModuleIssue.objects.filter(module=source, issue=b, deleted_at__isnull=True).exists() is True

    @pytest.mark.django_db
    def test_same_source_and_target_is_refused(self, project, create_user):
        module = _module(project, create_user)
        result = execute_action(
            create_user,
            project.workspace.slug,
            "move_work_items",
            {"project_id": str(project.id), "source_module_id": str(module.id), "target_module_id": str(module.id)},
        )
        assert "error" in result

    @pytest.mark.django_db
    def test_a_missing_module_is_not_found(self, project, create_user):
        source = _module(project, create_user, "Source")
        result = execute_action(
            create_user,
            project.workspace.slug,
            "move_work_items",
            {"project_id": str(project.id), "source_module_id": str(source.id), "target_module_id": str(uuid.uuid4())},
        )
        assert "error" in result

    @pytest.mark.django_db
    def test_an_empty_source_module_reports_nothing_to_move(self, project, create_user):
        source = _module(project, create_user, "Source")
        target = _module(project, create_user, "Target")
        result = execute_action(
            create_user,
            project.workspace.slug,
            "move_work_items",
            {"project_id": str(project.id), "source_module_id": str(source.id), "target_module_id": str(target.id)},
        )
        assert "error" in result

    @pytest.mark.django_db
    def test_a_stranger_cannot_move(self, project, create_user, stranger):
        source = _module(project, create_user, "Source")
        target = _module(project, create_user, "Target")
        result = execute_action(
            stranger,
            project.workspace.slug,
            "move_work_items",
            {"project_id": str(project.id), "source_module_id": str(source.id), "target_module_id": str(target.id)},
        )
        assert "error" in result

    @pytest.mark.django_db
    def test_the_card_names_both_modules_and_the_count(self, project, create_user):
        source = _module(project, create_user, "Source")
        target = _module(project, create_user, "Target")
        a = Issue.objects.create(project=project, workspace=project.workspace, name="One", created_by=create_user)
        ModuleIssue.objects.create(module=source, issue=a, project=project, workspace=project.workspace)

        description = describe_action(
            create_user,
            project.workspace.slug,
            "move_work_items",
            {"project_id": str(project.id), "source_module_id": str(source.id), "target_module_id": str(target.id)},
        )
        assert "Move 1 work item" in description
        assert "Source" in description
        assert "Target" in description


@pytest.mark.contract
class TestModuleLifecycle:
    @pytest.mark.django_db
    def test_archive_restore_requires_completed(self, project, create_user):
        module = _module(project, create_user, status="planned")
        refused = execute_action(
            create_user,
            project.workspace.slug,
            "archive_module",
            {"project_id": str(project.id), "module_id": str(module.id)},
        )
        assert "error" in refused

        module.status = "completed"
        module.save(update_fields=["status", "updated_at"])
        archived = execute_action(
            create_user,
            project.workspace.slug,
            "archive_module",
            {"project_id": str(project.id), "module_id": str(module.id)},
        )
        assert "error" not in archived, archived
        module.refresh_from_db()
        assert module.archived_at is not None

        restored = execute_action(
            create_user,
            project.workspace.slug,
            "restore_module",
            {"project_id": str(project.id), "module_id": str(module.id)},
        )
        assert "error" not in restored, restored
        module.refresh_from_db()
        assert module.archived_at is None

    @pytest.mark.django_db
    def test_delete_is_creator_or_admin_only(self, project, create_user, project_member, stranger):
        module = _module(project, create_user)
        # A fellow member who did not create it cannot delete it.
        denied = execute_action(
            project_member,
            project.workspace.slug,
            "delete_module",
            {"project_id": str(project.id), "module_id": str(module.id)},
        )
        assert "error" in denied

        deleted = execute_action(
            create_user,
            project.workspace.slug,
            "delete_module",
            {"project_id": str(project.id), "module_id": str(module.id)},
        )
        assert "error" not in deleted, deleted
        assert not Module.objects.filter(pk=module.id, deleted_at__isnull=True).exists()


@pytest.mark.contract
class TestCreateView:
    @pytest.mark.django_db
    def test_overdue_high_priority_view_filter(self, project, create_user):
        started = _state(project, "started")
        completed = _state(project, "completed")
        today = timezone.now().date()

        overdue_high = Issue.objects.create(
            project=project, workspace=project.workspace, name="Overdue urgent", state=started,
            priority="high", target_date=today - timedelta(days=2), created_by=create_user,
        )
        future_high = Issue.objects.create(
            project=project, workspace=project.workspace, name="Future high", state=started,
            priority="high", target_date=today + timedelta(days=5), created_by=create_user,
        )
        overdue_done = Issue.objects.create(
            project=project, workspace=project.workspace, name="Done high", state=completed,
            priority="high", target_date=today - timedelta(days=2), created_by=create_user,
        )
        overdue_low = Issue.objects.create(
            project=project, workspace=project.workspace, name="Overdue low", state=started,
            priority="low", target_date=today - timedelta(days=2), created_by=create_user,
        )

        result = execute_action(
            create_user,
            project.workspace.slug,
            "create_view",
            {
                "project_id": str(project.id),
                "name": "Overdue high priority",
                "filters": {"priority": ["high", "urgent"], "overdue": True},
            },
        )
        assert "error" not in result, result
        view = IssueView.objects.get(pk=result["id"])
        assert view.rich_filters == {
            "and": [
                {"priority__in": "high,urgent"},
                {"target_date__range": f"1970-01-01,{today.isoformat()}"},
                {"state_group__in": "backlog,unstarted,started"},
            ]
        }

        matched = set(_filter_issues(project, view.rich_filters).values_list("id", flat=True))
        assert matched == {overdue_high.id}
        assert {future_high.id, overdue_done.id, overdue_low.id}.isdisjoint(matched)

    @pytest.mark.django_db
    def test_a_workspace_wide_view_is_created_without_a_project(self, project, create_user):
        result = execute_action(
            create_user,
            project.workspace.slug,
            "create_view",
            {"name": "Everything", "filters": {"priority": ["high"]}},
        )
        assert "error" not in result, result
        view = IssueView.objects.get(pk=result["id"])
        assert view.project_id is None
        assert view.workspace.slug == project.workspace.slug

    @pytest.mark.django_db
    def test_a_missing_project_is_refused_for_scoped_view(self, project, create_user):
        result = execute_action(
            create_user,
            project.workspace.slug,
            "create_view",
            {"project_id": str(uuid.uuid4()), "name": "Nope"},
        )
        assert "error" in result


@pytest.mark.contract
class TestViewEditDelete:
    @pytest.mark.django_db
    def test_the_owner_can_update_filters_and_grouping(self, project, create_user):
        view = _view(project, create_user)
        result = execute_action(
            create_user,
            project.workspace.slug,
            "update_view",
            {
                "project_id": str(project.id),
                "view_id": str(view.id),
                "name": "Renamed",
                "group_by": "priority",
                "order_by": "-priority",
                "filters": {"priority": ["urgent"]},
            },
        )
        assert "error" not in result, result
        view.refresh_from_db()
        assert view.name == "Renamed"
        assert view.display_filters["group_by"] == "priority"
        assert view.rich_filters == {"priority__in": "urgent"}

    @pytest.mark.django_db
    def test_a_locked_view_cannot_be_updated(self, project, create_user):
        view = _view(project, create_user, is_locked=True)
        result = execute_action(
            create_user,
            project.workspace.slug,
            "update_view",
            {"project_id": str(project.id), "view_id": str(view.id), "name": "X"},
        )
        assert "error" in result

    @pytest.mark.django_db
    def test_a_non_owner_cannot_update_or_delete(self, project, create_user, project_member):
        view = _view(project, create_user)
        update = execute_action(
            project_member,
            project.workspace.slug,
            "update_view",
            {"project_id": str(project.id), "view_id": str(view.id), "name": "Stolen"},
        )
        assert "error" in update
        delete = execute_action(
            project_member,
            project.workspace.slug,
            "delete_view",
            {"project_id": str(project.id), "view_id": str(view.id)},
        )
        assert "error" in delete

    @pytest.mark.django_db
    def test_the_owner_can_delete(self, project, create_user):
        view = _view(project, create_user)
        result = execute_action(
            create_user, project.workspace.slug, "delete_view", {"project_id": str(project.id), "view_id": str(view.id)}
        )
        assert "error" not in result, result
        assert not IssueView.objects.filter(pk=view.id, deleted_at__isnull=True).exists()


@pytest.mark.contract
class TestPageWrite:
    @pytest.mark.django_db
    def test_a_page_is_renamed_and_edited(self, project, create_user):
        page = _page(project, create_user)
        result = execute_action(
            create_user,
            project.workspace.slug,
            "update_page",
            {
                "project_id": str(project.id),
                "page_id": str(page.id),
                "name": "Renamed",
                "description_html": "<p>Hi</p>",
            },
        )
        assert "error" not in result, result
        page.refresh_from_db()
        assert page.name == "Renamed"
        assert "<p>Hi</p>" in page.description_html

    @pytest.mark.django_db
    def test_a_locked_page_cannot_be_edited(self, project, create_user):
        page = _page(project, create_user, is_locked=True)
        result = execute_action(
            create_user,
            project.workspace.slug,
            "update_page",
            {"project_id": str(project.id), "page_id": str(page.id), "name": "X"},
        )
        assert "error" in result

    @pytest.mark.django_db
    def test_a_section_is_appended(self, project, create_user):
        page = _page(project, create_user)
        result = execute_action(
            create_user,
            project.workspace.slug,
            "append_page_section",
            {"project_id": str(project.id), "page_id": str(page.id), "heading": "Intro", "markdown": "Hello **world**"},
        )
        assert "error" not in result, result
        page.refresh_from_db()
        assert "Intro" in page.description_html
        assert "world" in page.description_html

    @pytest.mark.django_db
    def test_a_page_is_duplicated(self, project, create_user):
        page = _page(project, create_user, description_html="<p>Original</p>")
        result = execute_action(
            create_user,
            project.workspace.slug,
            "duplicate_page",
            {"project_id": str(project.id), "page_id": str(page.id)},
        )
        assert "error" not in result, result
        copy = Page.objects.get(pk=result["id"])
        assert copy.name == f"{page.name} (Copy)"
        assert "<p>Original</p>" in copy.description_html

    @pytest.mark.django_db
    def test_private_page_of_another_is_refused(self, project, create_user, project_member):
        page = _page(project, create_user, access=1)  # private
        result = execute_action(
            project_member,
            project.workspace.slug,
            "update_page",
            {"project_id": str(project.id), "page_id": str(page.id), "name": "Hijacked"},
        )
        assert "error" in result


@pytest.mark.contract
class TestPageAccessLock:
    @pytest.mark.django_db
    def test_owner_sets_access_and_lock(self, project, create_user):
        page = _page(project, create_user)
        access = execute_action(
            create_user,
            project.workspace.slug,
            "set_page_access",
            {"project_id": str(project.id), "page_id": str(page.id), "access": "private"},
        )
        assert "error" not in access, access
        page.refresh_from_db()
        assert page.access == 1  # private

        lock = execute_action(
            create_user,
            project.workspace.slug,
            "set_page_lock",
            {"project_id": str(project.id), "page_id": str(page.id), "locked": True},
        )
        assert "error" not in lock, lock
        page.refresh_from_db()
        assert page.is_locked is True

    @pytest.mark.django_db
    def test_non_owner_cannot_change_access(self, project, create_user, project_member):
        page = _page(project, create_user, access=0)
        result = execute_action(
            project_member,
            project.workspace.slug,
            "set_page_access",
            {"project_id": str(project.id), "page_id": str(page.id), "access": "private"},
        )
        assert "error" in result


@pytest.mark.contract
class TestPageVersions:
    @pytest.mark.django_db
    def test_versions_are_listed_and_paged(self, project, create_user):
        page = _page(project, create_user)
        for i in range(26):
            PageVersion.objects.create(
                workspace=project.workspace,
                page=page,
                owned_by=create_user,
                description_html=f"<p>v{i}</p>",
                created_by=create_user,
                updated_by=create_user,
            )
        first = run_read_tool(
            create_user,
            project.workspace.slug,
            "list_page_versions",
            {"project_id": str(project.id), "page_id": str(page.id)},
        )
        assert "error" not in first, first
        assert first["count"] == 26
        assert first["truncated"] is True
        assert len(first["versions"]) == 25

        second = run_read_tool(
            create_user,
            project.workspace.slug,
            "list_page_versions",
            {"project_id": str(project.id), "page_id": str(page.id), "cursor": first["next_cursor"]},
        )
        assert len(second["versions"]) == 1

    @pytest.mark.django_db
    def test_a_version_restores_the_page_body(self, project, create_user):
        page = _page(project, create_user, description_html="<p>current</p>")
        version = PageVersion.objects.create(
            workspace=project.workspace,
            page=page,
            owned_by=create_user,
            description_html="<p>older</p>",
            created_by=create_user,
            updated_by=create_user,
        )
        result = execute_action(
            create_user,
            project.workspace.slug,
            "restore_page_version",
            {"project_id": str(project.id), "page_id": str(page.id), "version_id": str(version.id)},
        )
        assert "error" not in result, result
        page.refresh_from_db()
        assert "<p>older</p>" in page.description_html


@pytest.mark.contract
class TestReadPage:
    @pytest.mark.django_db
    def test_reads_a_public_page_owned_by_another_member(self, project, create_user, project_member):
        page = _page(project, create_user, name="Design", description_html="<h2>Overview</h2><p>The plan.</p>")
        result = run_read_tool(
            project_member,
            project.workspace.slug,
            "read_page",
            {"project_id": str(project.id), "page_id": str(page.id)},
        )
        assert "error" not in result, result
        assert result["id"] == str(page.id)
        assert result["name"] == "Design"
        assert "Overview" in result["description_text"]
        assert "The plan." in result["description_text"]

    @pytest.mark.django_db
    def test_reads_the_comments_alongside_the_body(self, project, create_user):
        page = _page(project, create_user, description_html="<p>body</p>")
        PageComment.objects.create(
            page=page,
            actor=create_user,
            comment_html="<p>first note</p>",
            anchor_kind="range",
            quoted_text="Friday at noon",
            created_by=create_user,
            updated_by=create_user,
        )
        result = run_read_tool(
            create_user,
            project.workspace.slug,
            "read_page",
            {"project_id": str(project.id), "page_id": str(page.id)},
        )
        assert "error" not in result, result
        assert len(result["comments"]) == 1
        assert result["comments"][0]["author"] == create_user.email
        assert result["comments"][0]["text"] == "first note"
        assert "body" in result["description_text"]

    @pytest.mark.django_db
    def test_a_private_page_is_hidden_from_another_member(self, project, create_user, project_member):
        page = _page(project, create_user, access=1, description_html="<p>secret</p>")
        result = run_read_tool(
            project_member,
            project.workspace.slug,
            "read_page",
            {"project_id": str(project.id), "page_id": str(page.id)},
        )
        assert "error" in result

    @pytest.mark.django_db
    def test_an_unknown_page_is_refused(self, project, create_user):
        result = run_read_tool(
            create_user,
            project.workspace.slug,
            "read_page",
            {"project_id": str(project.id), "page_id": str(uuid.uuid4())},
        )
        assert "error" in result


@pytest.mark.contract
class TestPageLifecycle:
    @pytest.mark.django_db
    def test_archive_then_delete_by_owner(self, project, create_user):
        page = _page(project, create_user)
        archived = execute_action(
            create_user,
            project.workspace.slug,
            "archive_page",
            {"project_id": str(project.id), "page_id": str(page.id)},
        )
        assert "error" not in archived, archived
        page.refresh_from_db()
        assert page.archived_at is not None

        deleted = execute_action(
            create_user, project.workspace.slug, "delete_page", {"project_id": str(project.id), "page_id": str(page.id)}
        )
        assert "error" not in deleted, deleted
        assert not Page.objects.filter(pk=page.id, deleted_at__isnull=True).exists()

    @pytest.mark.django_db
    def test_delete_requires_archived_and_ownership(self, project, create_user, project_member):
        page = _page(project, create_user)
        # Not archived yet -> refused.
        unarchived = execute_action(
            create_user, project.workspace.slug, "delete_page", {"project_id": str(project.id), "page_id": str(page.id)}
        )
        assert "error" in unarchived

        # A fellow member who is not the owner cannot archive it.
        archive_denied = execute_action(
            project_member,
            project.workspace.slug,
            "archive_page",
            {"project_id": str(project.id), "page_id": str(page.id)},
        )
        assert "error" in archive_denied

    @pytest.mark.django_db
    def test_a_stranger_cannot_archive(self, project, create_user, stranger):
        page = _page(project, create_user)
        result = execute_action(
            stranger,
            project.workspace.slug,
            "archive_page",
            {"project_id": str(project.id), "page_id": str(page.id)},
        )
        assert "error" in result