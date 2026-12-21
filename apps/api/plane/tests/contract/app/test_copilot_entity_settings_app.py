# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Entity-level Copilot settings.

The workspace settings screen lists each registry entity with a read switch
(and, for writable entities, a write switch). These switches must actually
change what the Copilot can do: a read-disabled entity is withheld from the
general tools, and a write-disabled entity folds its write tools into the
disabled set the agent already honours.
"""

import pytest
from django.urls import reverse
from rest_framework import status

from plane.utils.ai_copilot import (
    DESTRUCTIVE_TOOLS,
    MUTATING_TOOLS,
    disabled_tools_for,
    run_read_tool,
    tool_schemas,
)
from plane.utils.copilot_registry import (
    REGISTRY,
    WRITABLE_ENTITY_KEYS,
    entity_write_tools,
)


class _FakeWorkspace:
    def __init__(self, ai_settings):
        self.ai_settings = ai_settings


@pytest.mark.unit
class TestWriteToolMapping:
    def test_every_write_tool_belongs_to_exactly_one_entity(self):
        tools = MUTATING_TOOLS | DESTRUCTIVE_TOOLS
        by_entity = {key: set(entity_write_tools(key)) for key in WRITABLE_ENTITY_KEYS}

        seen = set()
        for key, mapped in by_entity.items():
            assert not mapped & seen, f"{key} re-maps tools already claimed elsewhere: {mapped & seen}"
            seen |= mapped

        assert seen == tools, f"Write tools missing from the mapping: {tools - seen}"

    def test_read_only_entities_have_no_write_tools(self):
        for key, spec in REGISTRY.items():
            if spec.read_only:
                assert entity_write_tools(key) == frozenset()


@pytest.mark.unit
class TestEntityWriteSwitchFoldsIntoDisabledTools:
    def test_disabling_writes_to_an_entity_disables_its_tools(self):
        workspace = _FakeWorkspace({"disabled_write_entities": ["module"]})

        disabled = disabled_tools_for(workspace)

        for tool in ("create_module", "update_module", "delete_module", "add_work_items_to_module"):
            assert tool in disabled
        # Other entities' tools are untouched.
        assert "create_work_item" not in disabled
        assert "create_page" not in disabled

    def test_disabled_write_tools_are_not_offered(self):
        workspace = _FakeWorkspace({"disabled_write_entities": ["webhook"]})

        names = {
            schema["function"]["name"]
            for schema in tool_schemas(disabled_tools_for(workspace), loaded_areas={"webhooks"})
        }

        assert "create_webhook" not in names
        assert "delete_webhook" not in names
        # The read side of the same entity is still offered.
        assert "list_webhooks" in names

    def test_unknown_entity_key_is_ignored(self):
        assert disabled_tools_for({"disabled_write_entities": ["nope"]}) == DESTRUCTIVE_TOOLS


@pytest.mark.contract
class TestReadSwitch:
    @pytest.mark.django_db
    def test_a_read_disabled_entity_is_withheld_from_the_general_tools(self, workspace, create_user):
        workspace.ai_settings = {"disabled_read_entities": ["module"]}
        workspace.save(update_fields=["ai_settings"])

        for name, args in (
            ("describe", {"entity": "module"}),
            ("list", {"entity": "module"}),
            ("get", {"entity": "module", "id": "x"}),
        ):
            result = run_read_tool(create_user, workspace.slug, name, args)
            assert "error" in result, result

        # An entity the workspace did not switch off still reads fine.
        assert run_read_tool(create_user, workspace.slug, "describe", {"entity": "work_item"})["entity"] == "work_item"

    @pytest.mark.django_db
    def test_a_read_disabled_entity_is_left_out_of_search(self, workspace, create_user):
        from plane.db.models import Project, ProjectMember

        project = Project.objects.create(name="Cap", identifier="CAP", workspace=workspace)
        ProjectMember.objects.create(workspace=workspace, project=project, member=create_user, role=20, is_active=True)

        workspace.ai_settings = {"disabled_read_entities": ["work_item"]}
        workspace.save(update_fields=["ai_settings"])

        result = run_read_tool(create_user, workspace.slug, "search", {"query": "cap"})

        assert "error" not in result, result
        assert "work_items" not in result.get("results", {})


@pytest.mark.contract
class TestToolLevelReadSwitch:
    @pytest.mark.django_db
    def test_a_disabled_read_tool_is_refused_without_data(self, workspace, create_user):
        """A tool-level read switch is enforced server-side, not just hidden.

        ``disabled_tools`` removes the tool from the schema, but ``run_read_tool``
        re-checks the disabled set as a backstop so a call that slips through
        gets a plain message and no data.
        """
        workspace.ai_settings = {"disabled_tools": ["vault_read_file"]}
        workspace.save(update_fields=["ai_settings"])

        result = run_read_tool(create_user, workspace.slug, "vault_read_file", {"path": "secret.txt"})

        assert result == {"error": "This tool is disabled in workspace settings."}

    @pytest.mark.django_db
    def test_an_enabled_read_tool_still_reads(self, workspace, create_user):
        workspace.ai_settings = {"disabled_tools": ["vault_read_file"]}
        workspace.save(update_fields=["ai_settings"])

        result = run_read_tool(create_user, workspace.slug, "describe", {"entity": "work_item"})

        assert "error" not in result
        assert result["entity"] == "work_item"


@pytest.mark.contract
class TestWorkspaceAISettingsEntitiesPayload:
    @pytest.mark.django_db
    def test_payload_lists_each_entity_with_read_and_write_toggles(self, session_client, create_user, workspace):
        session_client.force_authenticate(user=create_user)

        response = session_client.get(reverse("workspace-ai-settings", kwargs={"slug": workspace.slug}))

        assert response.status_code == status.HTTP_200_OK
        entities = {entity["key"]: entity for entity in response.data["entities"]}
        assert set(entities) == set(REGISTRY)

        work_item = entities["work_item"]
        assert work_item["writable"] is True
        assert work_item["read_enabled"] is True
        assert work_item["write_enabled"] is True
        assert "create_work_item" in work_item["write_tools"]

        label = entities["label"]
        assert label["writable"] is False
        assert label["read_enabled"] is True

    @pytest.mark.django_db
    def test_admin_can_disable_reads_and_writes_per_entity(self, session_client, create_user, workspace):
        from plane.app.views.ai import COPILOT_TOOL_CATALOGUE

        session_client.force_authenticate(user=create_user)

        read_entities = [key for key in REGISTRY if key != "module"]
        write_entities = [key for key in WRITABLE_ENTITY_KEYS if key != "module"]

        response = session_client.patch(
            reverse("workspace-ai-settings", kwargs={"slug": workspace.slug}),
            {
                "enabled_tools": list(COPILOT_TOOL_CATALOGUE),
                "read_entities": read_entities,
                "write_entities": write_entities,
            },
            format="json",
        )

        assert response.status_code == status.HTTP_200_OK
        entities = {entity["key"]: entity for entity in response.data["entities"]}
        assert entities["module"]["read_enabled"] is False
        assert entities["module"]["write_enabled"] is False
        assert entities["work_item"]["read_enabled"] is True

        workspace.refresh_from_db()
        assert workspace.ai_settings["disabled_read_entities"] == ["module"]
        assert "module" in workspace.ai_settings["disabled_write_entities"]

    @pytest.mark.django_db
    def test_an_unknown_entity_key_is_rejected(self, session_client, create_user, workspace):
        from plane.app.views.ai import COPILOT_TOOL_CATALOGUE

        session_client.force_authenticate(user=create_user)
        response = session_client.patch(
            reverse("workspace-ai-settings", kwargs={"slug": workspace.slug}),
            {"enabled_tools": list(COPILOT_TOOL_CATALOGUE), "read_entities": ["nonsense"]},
            format="json",
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST
