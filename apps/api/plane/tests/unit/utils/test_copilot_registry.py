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

    def test_every_tool_is_shipped(self):
        # A tool that is silently dropped from the catalogue is one the model can
        # never call; every registered tool must be offered, with or without a
        # project on screen.
        assert ai_copilot.ALL_TOOLS <= {s["function"]["name"] for s in ai_copilot.tool_schemas()}
        assert ai_copilot.ALL_TOOLS <= {
            s["function"]["name"] for s in ai_copilot.tool_schemas(context={"project": {"id": "p"}})
        }

    def test_disabling_never_removes_the_general_tools(self):
        disabled = ai_copilot.ALL_TOOLS
        schemas = ai_copilot.tool_schemas(disabled=disabled)
        names = [s["function"]["name"] for s in schemas]
        for tool in ("describe", "list", "get", "search"):
            assert tool in names

    def test_general_schemas_are_four(self):
        general = ai_copilot._general_tool_schemas()
        assert len(general) == 4

    def test_total_tools_never_exceed_the_cap(self):
        # Adding a tool must never silently remove others: for every context
        # combination (no context, a project on screen, a screen list, and with
        # or without disabled tools) the full catalogue must fit under the
        # per-turn budget, so nothing is truncated away.
        contexts = [
            None,
            {},
            {"project": {"id": "p"}},
            {"screen": [{"type": "project", "id": "p"}]},
            {"screen": [{"type": "work_item", "id": "i"}, {"type": "project", "id": "p"}]},
        ]
        disabled_sets = [None, set(), {"create_work_item"}, ai_copilot.ALL_TOOLS]
        for context in contexts:
            for disabled in disabled_sets:
                schemas = ai_copilot.tool_schemas(disabled=disabled, context=context)
                assert len(schemas) <= ai_copilot._MAX_TOOLS_PER_TURN, (context, disabled)

    def test_no_tool_is_silently_dropped(self):
        # The catalogue must fit the budget outright: if it ever outgrows it,
        # the lowest-ranked tools would be truncated away without the model ever
        # being able to call them. Assert the whole catalogue ships, not just
        # that the result is capped.
        general = len(ai_copilot._general_tool_schemas())
        area = len(ai_copilot._tool_schemas())
        assert general + area <= ai_copilot._MAX_TOOLS_PER_TURN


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
