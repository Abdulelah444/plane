# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Unit tests for the Copilot entity registry and the general tool budget."""

import pytest

from plane.utils import ai_copilot
from plane.utils.copilot_registry import (
    ENTITY_KEYS,
    REGISTRY,
    decode_cursor,
    describe_entity,
    encode_cursor,
    entity,
    page_list,
)


@pytest.mark.unit
class TestRegistry:
    def test_every_reachable_entity_is_registered(self):
        for key in (
            "work_item",
            "comment",
            "module",
            "view",
            "page",
            "sticky",
            "quick_link",
            "draft",
            "notification",
            "project",
            "member",
            "export",
            "webhook",
            "vault_file",
            "template",
            "label",
            "state",
            "estimate",
        ):
            assert key in REGISTRY, key

    def test_only_reference_entities_are_read_only(self):
        read_only = {key for key, spec in REGISTRY.items() if spec.read_only}
        assert read_only == {"label", "state", "estimate", "member"}

    def test_entity_aliases_resolve(self):
        assert entity("issue").key == "work_item"
        assert entity("workitem").key == "work_item"
        assert entity("QUICKLINK").key == "quick_link"
        assert entity("draft_issue").key == "draft"

    def test_unknown_entity_is_none(self):
        assert entity("nonsense") is None
        assert entity("") is None

    def test_describe_reports_writability_and_fields(self):
        described = describe_entity(REGISTRY["work_item"])
        assert described["writable"] is True
        assert described["read_only"] is False
        assert described["scope"] == "project"
        assert "name" in described["fields"]
        assert "identifier" in described["fields"]

        described = describe_entity(REGISTRY["label"])
        assert described["read_only"] is True
        assert described["writable"] is False

    def test_entity_keys_are_stable_and_ordered(self):
        # Insertion order, and the three work-item-facing reference entities last.
        assert ENTITY_KEYS[0] == "work_item"
        assert ENTITY_KEYS[-3:] == ("label", "state", "estimate")


@pytest.mark.unit
class TestListPaging:
    def test_cursor_round_trips(self):
        for offset in (0, 25, 100, 5000):
            assert decode_cursor(encode_cursor(offset)) == offset

    def test_a_bad_cursor_is_zero(self):
        assert decode_cursor("not-a-cursor") == 0
        assert decode_cursor("") == 0

    def test_page_list_pages_with_a_next_cursor(self):
        items = [{"id": str(i)} for i in range(60)]
        page = page_list(items, None, page_size=25)
        assert len(page["page"]) == 25
        assert page["count"] == 60
        assert page["truncated"] is True
        assert page["next_cursor"] is not None

        page2 = page_list(items, page["next_cursor"], page_size=25)
        assert page2["page"][0]["id"] == "25"
        assert len(page2["page"]) == 25

        page3 = page_list(items, page2["next_cursor"], page_size=25)
        assert len(page3["page"]) == 10
        assert page3["truncated"] is False
        assert page3["next_cursor"] is None


@pytest.mark.unit
class TestGeneralToolBudget:
    def test_general_tools_are_defined(self):
        assert ai_copilot.GENERAL_TOOLS == {"describe", "list", "get", "search"}

    def test_general_tools_are_always_sent(self):
        schemas = ai_copilot.tool_schemas()
        names = [s["function"]["name"] for s in schemas]
        for tool in ("describe", "list", "get", "search"):
            assert tool in names

    def test_core_tools_are_always_sent(self):
        # The work-item essentials and the load_tools meta tool are always
        # offered, regardless of what is on screen.
        names = {s["function"]["name"] for s in ai_copilot.tool_schemas()}
        assert ai_copilot.CORE_TOOLS <= names
        assert "load_tools" in names

    def test_every_tool_is_reachable(self):
        # A tool is either in the core set or in some area group the model can
        # load with ``load_tools``; nothing is silently dropped from the
        # catalogue. Loading every area ships the whole catalogue.
        names = {s["function"]["name"] for s in ai_copilot.tool_schemas(loaded_areas=ai_copilot._area_names())}
        assert ai_copilot.ALL_TOOLS <= names

    def test_disabling_never_removes_the_general_tools(self):
        disabled = ai_copilot.ALL_TOOLS
        schemas = ai_copilot.tool_schemas(disabled=disabled)
        names = [s["function"]["name"] for s in schemas]
        for tool in ("describe", "list", "get", "search", "load_tools"):
            assert tool in names

    def test_general_schemas_are_four(self):
        general = ai_copilot._general_tool_schemas()
        assert len(general) == 4

    def test_core_prefix_is_stable(self):
        # The core prefix (general tools + core essentials + load_tools) is
        # byte-identical regardless of context, so it can be prompt-cached.
        base = ai_copilot.tool_schemas()
        with_page = ai_copilot.tool_schemas(context={"screen": [{"type": "page", "id": "p"}]})
        core_len = len(ai_copilot._general_tool_schemas()) + len(ai_copilot.CORE_TOOL_ORDER) + 1
        assert base[:core_len] == with_page[:core_len]

    def test_screen_context_loads_the_area(self):
        # A page on screen loads the pages area; a vault file loads the vault
        # area. The area tools appear after the stable core prefix.
        page_context = {"screen": [{"type": "page", "id": "p"}]}
        names = {s["function"]["name"] for s in ai_copilot.tool_schemas(context=page_context)}
        assert "update_page" in names
        assert "create_page" in names

    def test_load_tools_adds_an_area(self):
        # load_tools("modules") makes the module tools available, and they are
        # absent without it.
        without = {s["function"]["name"] for s in ai_copilot.tool_schemas()}
        with_modules = {
            s["function"]["name"] for s in ai_copilot.tool_schemas(loaded_areas={"modules"})
        }
        assert "create_module" not in without
        assert "create_module" in with_modules


@pytest.mark.unit
class TestToolRegistryCoherence:
    def test_every_tool_has_schema_handler_and_describe(self):
        # A tool must live in one place: its schema, its read/write handler and
        # its approval-card description are declared together, so adding or
        # changing a tool never leaves one of the three behind.
        from plane.utils.copilot import READ, registry

        assert set(registry.all_tools) == ai_copilot.ALL_TOOLS
        for tool in registry:
            assert tool.schema.get("function", {}).get("name") == tool.name, tool.name
            if tool.tier == READ:
                assert tool.run is not None, tool.name
            else:
                assert tool.execute is not None, tool.name
            assert tool.describe is not None, tool.name

    def test_tier_sets_match_the_registry(self):
        from plane.utils.copilot import (
            DESTRUCTIVE_TOOLS,
            MUTATING_TOOLS,
            READ_TOOLS,
            WORKSPACE_TOOLS,
            registry,
        )

        assert READ_TOOLS == registry.read_tools
        assert MUTATING_TOOLS == registry.mutating_tools
        assert DESTRUCTIVE_TOOLS == registry.destructive_tools
        assert WORKSPACE_TOOLS == {t.name for t in registry if t.workspace}


@pytest.mark.unit
class TestDescribeThroughTheAgent:
    def test_describe_runs_without_a_database(self):
        class _FakeUser:
            pass

        result = ai_copilot.run_read_tool(_FakeUser(), "ws", "describe", {"entity": "module"})
        assert result["entity"] == "module"
        assert "lead" in result["fields"]

    def test_unknown_entity_is_an_error(self):
        class _FakeUser:
            pass

        assert "error" in ai_copilot.run_read_tool(_FakeUser(), "ws", "describe", {"entity": "nope"})
