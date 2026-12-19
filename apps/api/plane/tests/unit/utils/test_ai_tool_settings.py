# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Workspace-level copilot tool permissions.

Two properties matter: a disabled tool must not be offered to the model, and a
stale client must not be able to execute a tool that was switched off after the
proposal was rendered.
"""

import pytest
from django.urls import reverse
from rest_framework import status

from plane.utils.ai_copilot import ALL_TOOLS, MUTATING_TOOLS, READ_TOOLS, disabled_tools_for, tool_schemas


class _FakeWorkspace:
    def __init__(self, ai_settings):
        self.ai_settings = ai_settings


@pytest.mark.unit
class TestToolFiltering:
    def test_general_tools_always_shipped(self):
        """The four general tools and every registered area tool are offered."""
        from plane.utils.ai_copilot import ALL_TOOLS, GENERAL_TOOLS

        schemas = tool_schemas()
        names = {schema["function"]["name"] for schema in schemas}

        assert GENERAL_TOOLS <= names
        assert ALL_TOOLS <= names

    def test_disabled_tools_are_not_offered(self):
        schemas = tool_schemas({"create_work_item", "search_pages"})
        names = {schema["function"]["name"] for schema in schemas}

        assert "create_work_item" not in names
        assert "search_pages" not in names
        # The general tools are never disabled, whatever a workspace switches off.
        from plane.utils.ai_copilot import GENERAL_TOOLS

        assert GENERAL_TOOLS <= names

    def test_default_settings_enable_everything_except_destruction(self):
        """A workspace that never touched these settings keeps every ordinary
        tool, but cannot archive or delete: that needs a deliberate opt-in."""
        from plane.utils.ai_copilot import DESTRUCTIVE_TOOLS

        assert disabled_tools_for(_FakeWorkspace({"disabled_tools": []})) == DESTRUCTIVE_TOOLS
        assert disabled_tools_for(_FakeWorkspace({})) == DESTRUCTIVE_TOOLS
        assert disabled_tools_for(None) == set()

    def test_unknown_keys_are_ignored(self):
        """A stale key from a removed tool must not break a turn."""
        from plane.utils.ai_copilot import DESTRUCTIVE_TOOLS

        disabled = disabled_tools_for(_FakeWorkspace({"disabled_tools": ["not_a_tool", "create_page"]}))

        assert disabled == {"create_page"} | DESTRUCTIVE_TOOLS

    def test_malformed_settings_fall_back_to_the_safe_default(self):
        from plane.utils.ai_copilot import DESTRUCTIVE_TOOLS

        assert disabled_tools_for(_FakeWorkspace({"disabled_tools": "oops"})) == DESTRUCTIVE_TOOLS
        assert disabled_tools_for(_FakeWorkspace({"disabled_tools": None})) == DESTRUCTIVE_TOOLS

    def test_the_three_tiers_are_disjoint_and_complete(self):
        from plane.utils.ai_copilot import DESTRUCTIVE_TOOLS

        # A tool belongs to exactly one tier, and the three cover every tool.
        assert READ_TOOLS & MUTATING_TOOLS == set()
        assert READ_TOOLS & DESTRUCTIVE_TOOLS == set()
        assert MUTATING_TOOLS & DESTRUCTIVE_TOOLS == set()
        assert READ_TOOLS | MUTATING_TOOLS | DESTRUCTIVE_TOOLS == ALL_TOOLS


@pytest.mark.contract
class TestWorkspaceAISettingsEndpoint:
    @pytest.mark.django_db
    def test_defaults_enable_every_ordinary_tool_but_not_destruction(self, session_client, create_user, workspace):
        from plane.utils.ai_copilot import DESTRUCTIVE_TOOLS

        session_client.force_authenticate(user=create_user)

        response = session_client.get(reverse("workspace-ai-settings", kwargs={"slug": workspace.slug}))

        assert response.status_code == status.HTTP_200_OK
        by_key = {tool["key"]: tool for tool in response.data["tools"]}
        for key, tool in by_key.items():
            # Destructive tools start off and say why, everything else is on.
            assert tool["enabled"] is (key not in DESTRUCTIVE_TOOLS), key
        assert by_key["delete_work_item"]["requires_opt_in"] is True

    @pytest.mark.django_db
    def test_admin_can_disable_a_tool(self, session_client, create_user, workspace):
        session_client.force_authenticate(user=create_user)
        enabled = [key for key in ALL_TOOLS if key != "create_work_item"]

        response = session_client.patch(
            reverse("workspace-ai-settings", kwargs={"slug": workspace.slug}),
            {"enabled_tools": enabled},
            format="json",
        )

        assert response.status_code == status.HTTP_200_OK
        by_key = {tool["key"]: tool["enabled"] for tool in response.data["tools"]}
        assert by_key["create_work_item"] is False
        assert by_key["search_work_items"] is True

        workspace.refresh_from_db()
        assert workspace.ai_settings["disabled_tools"] == ["create_work_item"]

    @pytest.mark.django_db
    def test_disabled_set_is_stored_not_enabled_set(self, session_client, create_user, workspace):
        """A tool added in a later release stays enabled in old workspaces."""
        session_client.force_authenticate(user=create_user)

        session_client.patch(
            reverse("workspace-ai-settings", kwargs={"slug": workspace.slug}),
            {"enabled_tools": ["search_work_items"]},
            format="json",
        )

        workspace.refresh_from_db()
        assert "create_work_item" in workspace.ai_settings["disabled_tools"]
        assert "search_work_items" not in workspace.ai_settings["disabled_tools"]

    @pytest.mark.django_db
    def test_unknown_tool_is_rejected(self, session_client, create_user, workspace):
        session_client.force_authenticate(user=create_user)

        response = session_client.patch(
            reverse("workspace-ai-settings", kwargs={"slug": workspace.slug}),
            {"enabled_tools": ["definitely_not_a_tool"]},
            format="json",
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST

    @pytest.mark.django_db
    def test_non_list_payload_is_rejected(self, session_client, create_user, workspace):
        session_client.force_authenticate(user=create_user)

        response = session_client.patch(
            reverse("workspace-ai-settings", kwargs={"slug": workspace.slug}),
            {"enabled_tools": "all"},
            format="json",
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST

    @pytest.mark.django_db
    def test_member_cannot_change_tools(self, session_client, workspace):
        """Only admins define what the copilot may do to shared data."""
        from plane.db.models import User

        member = User.objects.create(email="member-ai@example.com", username="memberai")
        from plane.db.models import WorkspaceMember

        WorkspaceMember.objects.create(workspace=workspace, member=member, role=15, is_active=True)

        session_client.force_authenticate(user=member)
        response = session_client.patch(
            reverse("workspace-ai-settings", kwargs={"slug": workspace.slug}),
            {"enabled_tools": []},
            format="json",
        )

        assert response.status_code == status.HTTP_403_FORBIDDEN

    @pytest.mark.django_db
    def test_member_can_read_tools(self, session_client, workspace):
        from plane.db.models import User, WorkspaceMember

        member = User.objects.create(email="member-read@example.com", username="memberread")
        WorkspaceMember.objects.create(workspace=workspace, member=member, role=15, is_active=True)

        session_client.force_authenticate(user=member)
        response = session_client.get(reverse("workspace-ai-settings", kwargs={"slug": workspace.slug}))

        assert response.status_code == status.HTTP_200_OK

    @pytest.mark.django_db
    def test_unknown_workspace_is_404(self, session_client, create_user):
        session_client.force_authenticate(user=create_user)

        response = session_client.get(reverse("workspace-ai-settings", kwargs={"slug": "nope"}))

        assert response.status_code in (status.HTTP_403_FORBIDDEN, status.HTTP_404_NOT_FOUND)


@pytest.mark.contract
class TestDisabledActionCannotExecute:
    @pytest.mark.django_db
    def test_disabled_write_tool_is_refused_by_the_execute_endpoint(self, session_client, create_user, workspace):
        """A proposal rendered before the tool was disabled must not run."""
        workspace.ai_settings = {"disabled_tools": ["create_work_item"]}
        workspace.save(update_fields=["ai_settings"])

        session_client.force_authenticate(user=create_user)
        response = session_client.post(
            reverse("copilot-execute", kwargs={"slug": workspace.slug}),
            {
                "tool": "create_work_item",
                "arguments": {"project_id": "00000000-0000-0000-0000-000000000000", "name": "x"},
            },
            format="json",
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert "disabled" in response.data["error"]

    @pytest.mark.django_db
    def test_settings_persist_across_reads(self, session_client, create_user, workspace):
        session_client.force_authenticate(user=create_user)
        url = reverse("workspace-ai-settings", kwargs={"slug": workspace.slug})
        session_client.patch(url, {"enabled_tools": ["list_projects"]}, format="json")

        response = session_client.get(url)

        by_key = {tool["key"]: tool["enabled"] for tool in response.data["tools"]}
        assert by_key["list_projects"] is True
        assert by_key["create_page"] is False


@pytest.mark.contract
class TestDestructiveToolsOptIn:
    @pytest.mark.django_db
    def test_destructive_tools_are_off_until_enabled(self, workspace):
        from plane.utils.ai_copilot import disabled_tools_for

        off = disabled_tools_for(workspace)
        assert "delete_work_item" in off
        assert "archive_work_item" in off
        # Ordinary tools are not swept up with them.
        assert "create_work_item" not in off
        assert "read_work_item" not in off

    @pytest.mark.django_db
    def test_an_admin_can_enable_one(self, session_client, create_user, workspace):
        from plane.utils.ai_copilot import ALL_TOOLS, disabled_tools_for

        session_client.force_authenticate(user=create_user)
        response = session_client.patch(
            reverse("workspace-ai-settings", kwargs={"slug": workspace.slug}),
            {"enabled_tools": list(ALL_TOOLS)},
            format="json",
        )
        assert response.status_code == status.HTTP_200_OK
        workspace.refresh_from_db()
        assert "delete_work_item" not in disabled_tools_for(workspace)

    @pytest.mark.django_db
    def test_bulk_destroy_is_off_until_enabled(self, workspace):
        """The bulk archive/delete cards are destructive, so they start off and
        need the same explicit opt-in as the single-item deletes."""
        from plane.utils.ai_copilot import disabled_tools_for

        off = disabled_tools_for(workspace)
        assert "archive_work_items" in off
        assert "delete_work_items" in off
        # The ordinary bulk tools are not swept up with them.
        assert "update_work_items" not in off
        assert "move_work_items" not in off
        assert "create_work_items" not in off

    @pytest.mark.django_db
    def test_bulk_destroy_requires_opt_in_in_the_payload(self, session_client, create_user, workspace):
        """The settings screen reports the bulk destroy cards as requiring opt-in."""
        session_client.force_authenticate(user=create_user)

        response = session_client.get(reverse("workspace-ai-settings", kwargs={"slug": workspace.slug}))

        assert response.status_code == status.HTTP_200_OK
        by_key = {tool["key"]: tool for tool in response.data["tools"]}
        assert by_key["archive_work_items"]["requires_opt_in"] is True
        assert by_key["delete_work_items"]["requires_opt_in"] is True
        # Ordinary bulk tools are on and need no opt-in.
        assert by_key["update_work_items"]["requires_opt_in"] is False
        assert by_key["move_work_items"]["requires_opt_in"] is False

    @pytest.mark.django_db
    def test_an_admin_can_enable_bulk_destroy(self, session_client, create_user, workspace):
        from plane.utils.ai_copilot import ALL_TOOLS, disabled_tools_for

        session_client.force_authenticate(user=create_user)
        response = session_client.patch(
            reverse("workspace-ai-settings", kwargs={"slug": workspace.slug}),
            {"enabled_tools": list(ALL_TOOLS)},
            format="json",
        )
        assert response.status_code == status.HTTP_200_OK
        workspace.refresh_from_db()
        assert "archive_work_items" not in disabled_tools_for(workspace)
        assert "delete_work_items" not in disabled_tools_for(workspace)
