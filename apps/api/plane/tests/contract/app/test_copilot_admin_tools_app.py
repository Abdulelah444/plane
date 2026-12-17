# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The Copilot's project, export and webhook tools.

Projects (create, edit, archive, restore, add/remove members, change a role),
exports (work items with filters, in Plane's formats, offered to the vault) and
webhooks (list, create, edit, enable, disable, delete, recent deliveries) are
all workspace-admin actions. Every write resolves against the signed-in user's
own membership, exactly as the UI endpoints do, so a non-admin is refused every
action here. Webhook writes live on the red card and show the exact URL and the
events; the signing secret is never returned to the model or written to the
chat.
"""

import uuid

import pytest

from plane.db.models import (
    Issue,
    Project,
    ProjectMember,
    State,
    User,
    Webhook,
    WebhookLog,
    WorkspaceMember,
)
from plane.utils.ai_copilot import (
    ALL_TOOLS,
    DESTRUCTIVE_TOOLS,
    MUTATING_TOOLS,
    READ_TOOLS,
    describe_action,
    disabled_tools_for,
    execute_action,
    is_destructive,
    run_read_tool,
)


@pytest.fixture
def admin(workspace, create_user):
    # create_user is already a workspace admin (role 20) via the workspace fixture.
    return create_user


@pytest.fixture
def member(workspace):
    user = User.objects.create(email="ws-member@example.com", username=f"ws-member-{uuid.uuid4().hex[:6]}")
    WorkspaceMember.objects.create(workspace=workspace, member=user, role=15, is_active=True)
    return user


@pytest.fixture
def stranger():
    return User.objects.create(email="ws-stranger@example.com", username=f"ws-stranger-{uuid.uuid4().hex[:6]}")


@pytest.fixture
def project(workspace, create_user):
    project = Project.objects.create(name="Cap", identifier="CAP", workspace=workspace)
    ProjectMember.objects.create(workspace=workspace, project=project, member=create_user, role=20, is_active=True)
    return project


def _webhook(workspace, url="https://example.com/hook", **kwargs):
    return Webhook.objects.create(workspace=workspace, url=url, **kwargs)


def _state(workspace, project, name="Todo"):
    return State.objects.create(
        name=name, color="#000", project=project, workspace=workspace, sequence=1, group="started"
    )


@pytest.mark.unit
class TestToolRegistry:
    def test_project_writes_are_registered(self):
        for tool in (
            "create_project",
            "update_project",
            "restore_project",
            "add_project_members",
            "change_project_member_role",
            "export_work_items",
            "enable_webhook",
            "disable_webhook",
        ):
            assert tool in MUTATING_TOOLS
            assert tool in ALL_TOOLS

    def test_project_and_webhook_destructive_tools(self):
        for tool in (
            "archive_project",
            "remove_project_members",
            "create_webhook",
            "update_webhook",
            "delete_webhook",
        ):
            assert tool in DESTRUCTIVE_TOOLS
            assert is_destructive(tool)

    def test_webhook_reads_are_read_tools(self):
        for tool in ("list_webhooks", "list_webhook_deliveries"):
            assert tool in READ_TOOLS

    def test_webhook_writes_are_off_by_default(self, workspace):
        # A workspace that never opted in cannot create/edit/delete webhooks.
        for tool in ("create_webhook", "update_webhook", "delete_webhook"):
            assert tool in disabled_tools_for(workspace)


@pytest.mark.contract
class TestProjects:
    @pytest.mark.django_db
    def test_a_project_is_created_edited_archived_and_restored(self, workspace, admin):
        created = execute_action(
            admin, workspace.slug, "create_project", {"name": "New Project", "identifier": "NEWP"}
        )
        assert "error" not in created, created
        project = Project.objects.get(pk=created["id"])
        assert project.name == "New Project"
        assert project.identifier == "NEWP"
        # The creator is the project admin.
        assert ProjectMember.objects.filter(project=project, member=admin, role=20, is_active=True).exists()

        updated = execute_action(
            admin, workspace.slug, "update_project", {"project_id": str(project.id), "name": "Renamed"}
        )
        assert "error" not in updated, updated
        project.refresh_from_db()
        assert project.name == "Renamed"

        archived = execute_action(admin, workspace.slug, "archive_project", {"project_id": str(project.id)})
        assert "error" not in archived, archived
        project.refresh_from_db()
        assert project.archived_at is not None

        restored = execute_action(admin, workspace.slug, "restore_project", {"project_id": str(project.id)})
        assert "error" not in restored, restored
        project.refresh_from_db()
        assert project.archived_at is None

    @pytest.mark.django_db
    def test_a_non_admin_is_refused_every_project_action(self, workspace, project, member):
        for tool, args in (
            ("create_project", {"name": "X", "identifier": "XPRJ"}),
            ("update_project", {"project_id": str(project.id), "name": "X"}),
            ("archive_project", {"project_id": str(project.id)}),
            ("restore_project", {"project_id": str(project.id)}),
            ("add_project_members", {
                "project_id": str(project.id),
                "members": [{"member_id": str(member.id), "role": 15}],
            }),
            ("remove_project_members", {"project_id": str(project.id), "member_ids": [str(member.id)]}),
            ("change_project_member_role", {"project_id": str(project.id), "member_id": str(member.id), "role": 15}),
        ):
            result = execute_action(member, workspace.slug, tool, args)
            assert "error" in result, f"{tool} should be refused for a non-admin"

    @pytest.mark.django_db
    def test_a_stranger_is_refused(self, workspace, project, stranger):
        result = execute_action(stranger, workspace.slug, "create_project", {"name": "X", "identifier": "XPRJ"})
        assert "error" in result

    @pytest.mark.django_db
    def test_members_are_added_removed_and_role_changed(self, workspace, project, admin, member):
        added = execute_action(
            admin,
            workspace.slug,
            "add_project_members",
            {"project_id": str(project.id), "members": [{"member_id": str(member.id), "role": 15}]},
        )
        assert "error" not in added, added
        assert ProjectMember.objects.filter(project=project, member=member, role=15, is_active=True).exists()

        changed = execute_action(
            admin,
            workspace.slug,
            "change_project_member_role",
            {"project_id": str(project.id), "member_id": str(member.id), "role": 20},
        )
        assert "error" not in changed, changed
        assert ProjectMember.objects.filter(project=project, member=member, role=20, is_active=True).exists()

        removed = execute_action(
            admin,
            workspace.slug,
            "remove_project_members",
            {"project_id": str(project.id), "member_ids": [str(member.id)]},
        )
        assert "error" not in removed, removed
        assert not ProjectMember.objects.filter(project=project, member=member, is_active=True).exists()

    @pytest.mark.django_db
    def test_a_missing_project_is_not_found(self, workspace, admin):
        result = execute_action(admin, workspace.slug, "update_project", {"project_id": str(uuid.uuid4()), "name": "X"})
        assert "error" in result


@pytest.mark.contract
class TestExports:
    @pytest.mark.django_db
    def test_work_items_are_exported(self, workspace, project, admin):
        _state(workspace, project)
        Issue.objects.create(workspace=workspace, project=project, name="One", priority="high")

        result = execute_action(
            admin,
            workspace.slug,
            "export_work_items",
            {"provider": "csv", "project_ids": [str(project.id)], "save_to_vault": False},
        )
        assert "error" not in result, result
        assert result["provider"] == "csv"
        assert result["count"] == 1

    @pytest.mark.django_db
    def test_export_filters_apply(self, workspace, project, admin):
        _state(workspace, project)
        Issue.objects.create(workspace=workspace, project=project, name="Keep", priority="high")
        Issue.objects.create(workspace=workspace, project=project, name="Drop", priority="low")

        result = execute_action(
            admin,
            workspace.slug,
            "export_work_items",
            {"provider": "json", "project_ids": [str(project.id)], "priority": "high", "save_to_vault": False},
        )
        assert "error" not in result, result
        assert result["count"] == 1

    @pytest.mark.django_db
    def test_an_invalid_provider_is_refused(self, workspace, project, admin):
        result = execute_action(
            admin, workspace.slug, "export_work_items", {"provider": "pdf", "project_ids": [str(project.id)]}
        )
        assert "error" in result

    @pytest.mark.django_db
    def test_export_offers_to_save_to_the_vault(self, workspace, project, admin, monkeypatch):
        monkeypatch.setattr(
            "django.core.files.storage.FileSystemStorage.save",
            lambda self, name, content, max_length=None: name,
        )
        _state(workspace, project)
        Issue.objects.create(workspace=workspace, project=project, name="One")

        result = execute_action(
            admin,
            workspace.slug,
            "export_work_items",
            {"provider": "csv", "project_ids": [str(project.id)], "save_to_vault": True},
        )
        assert "error" not in result, result
        assert "vault" in result
        assert "saved" in result["vault"]


@pytest.mark.contract
class TestWebhooks:
    @pytest.mark.django_db
    def test_a_webhook_is_created_edited_toggled_and_deleted(self, workspace, admin):
        created = execute_action(
            admin,
            workspace.slug,
            "create_webhook",
            {"url": "https://example.com/hook", "issue": True, "module": True},
        )
        assert "error" not in created, created
        assert "secret_key" not in created
        webhook = Webhook.objects.get(pk=created["id"])
        assert webhook.url == "https://example.com/hook"
        assert webhook.issue is True
        assert webhook.module is True

        updated = execute_action(
            admin, workspace.slug, "update_webhook", {"webhook_id": str(webhook.id), "url": "https://example.com/new"}
        )
        assert "error" not in updated, updated
        assert "secret_key" not in updated
        webhook.refresh_from_db()
        assert webhook.url == "https://example.com/new"

        disabled = execute_action(admin, workspace.slug, "disable_webhook", {"webhook_id": str(webhook.id)})
        assert "error" not in disabled, disabled
        webhook.refresh_from_db()
        assert webhook.is_active is False

        enabled = execute_action(admin, workspace.slug, "enable_webhook", {"webhook_id": str(webhook.id)})
        assert "error" not in enabled, enabled
        webhook.refresh_from_db()
        assert webhook.is_active is True

        deleted = execute_action(admin, workspace.slug, "delete_webhook", {"webhook_id": str(webhook.id)})
        assert "error" not in deleted, deleted
        assert not Webhook.objects.filter(pk=webhook.id).exists()

    @pytest.mark.django_db
    def test_a_non_admin_is_refused_every_webhook_action(self, workspace, member):
        webhook = _webhook(workspace)
        for tool, args in (
            ("list_webhooks", {}),
            ("list_webhook_deliveries", {"webhook_id": str(webhook.id)}),
            ("create_webhook", {"url": "https://example.com/x"}),
            ("update_webhook", {"webhook_id": str(webhook.id), "url": "https://example.com/y"}),
            ("enable_webhook", {"webhook_id": str(webhook.id)}),
            ("disable_webhook", {"webhook_id": str(webhook.id)}),
            ("delete_webhook", {"webhook_id": str(webhook.id)}),
        ):
            if tool in ("list_webhooks", "list_webhook_deliveries"):
                result = run_read_tool(member, workspace.slug, tool, args)
            else:
                result = execute_action(member, workspace.slug, tool, args)
            assert "error" in result, f"{tool} should be refused for a non-admin"

    @pytest.mark.django_db
    def test_the_card_shows_the_url_and_events_before_creation(self, workspace, admin):
        description = describe_action(
            admin,
            workspace.slug,
            "create_webhook",
            {"url": "https://example.com/hook", "issue": True, "cycle": True},
        )
        assert "https://example.com/hook" in description
        assert "issue" in description
        assert "cycle" in description
        assert "secret" not in description.lower()

    @pytest.mark.django_db
    def test_the_secret_is_never_returned(self, workspace, admin):
        created = execute_action(
            admin, workspace.slug, "create_webhook", {"url": "https://example.com/hook", "issue": True}
        )
        assert "error" not in created, created
        assert "secret_key" not in created
        assert "secret" not in str(created).lower()

    @pytest.mark.django_db
    def test_recent_deliveries_are_listed(self, workspace, admin):
        webhook = _webhook(workspace)
        WebhookLog.objects.create(
            workspace=workspace, webhook=webhook.id, event_type="issue.created", response_status="200"
        )
        result = run_read_tool(admin, workspace.slug, "list_webhook_deliveries", {"webhook_id": str(webhook.id)})
        assert "error" not in result, result
        assert len(result["deliveries"]) == 1
        assert result["deliveries"][0]["event_type"] == "issue.created"

    @pytest.mark.django_db
    def test_a_missing_webhook_is_not_found(self, workspace, admin):
        result = execute_action(admin, workspace.slug, "delete_webhook", {"webhook_id": str(uuid.uuid4())})
        assert "error" in result