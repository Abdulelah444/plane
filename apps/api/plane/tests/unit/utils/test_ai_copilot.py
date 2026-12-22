# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Unit tests for the copilot tool catalogue and its approval cards.

The seven tools added in the document-structure / bulk-edit / bulk-destroy
cards (``extract_document_structure``, ``create_modules``, ``create_work_items``,
``update_work_items``, ``move_work_items``, ``archive_work_items`` and
``delete_work_items``) must be first-class everywhere: in a tier, in the schema,
in the dispatch, and in the workspace catalogue. These tests pin that down
without a database, so a tool that is silently dropped from one registration
point fails here instead of in a live turn.
"""

import pytest

from plane.utils import ai_copilot

# The seven tools the document-structure and bulk cards introduced.
NEW_TOOLS = {
    "extract_document_structure",
    "create_modules",
    "create_work_items",
    "update_work_items",
    "move_work_items",
    "archive_work_items",
    "delete_work_items",
}


class _FakeUser:
    pass


@pytest.mark.unit
class TestNewToolsAreRegistered:
    def test_every_new_tool_is_in_a_tier(self):
        assert NEW_TOOLS <= ai_copilot.ALL_TOOLS

    def test_read_tool_is_in_the_read_tier(self):
        assert "extract_document_structure" in ai_copilot.READ_TOOLS
        assert "extract_document_structure" not in ai_copilot.MUTATING_TOOLS
        assert "extract_document_structure" not in ai_copilot.DESTRUCTIVE_TOOLS

    def test_mutating_tools_are_in_the_mutating_tier(self):
        for tool in ("create_modules", "create_work_items", "update_work_items", "move_work_items"):
            assert tool in ai_copilot.MUTATING_TOOLS, tool
            assert tool not in ai_copilot.READ_TOOLS, tool
            assert tool not in ai_copilot.DESTRUCTIVE_TOOLS, tool

    def test_destructive_tools_are_in_the_destructive_tier(self):
        for tool in ("archive_work_items", "delete_work_items"):
            assert tool in ai_copilot.DESTRUCTIVE_TOOLS, tool
            assert tool not in ai_copilot.READ_TOOLS, tool
            assert tool not in ai_copilot.MUTATING_TOOLS, tool

    def test_every_new_tool_has_a_schema(self):
        names = {schema["function"]["name"] for schema in ai_copilot._tool_schemas()}
        assert NEW_TOOLS <= names

    def test_every_new_tool_is_reachable(self):
        # The bulk tools are area tools: they are offered once their area is
        # loaded (here, by loading every area), never silently dropped.
        names = {s["function"]["name"] for s in ai_copilot.tool_schemas(loaded_areas=ai_copilot._area_names())}
        assert NEW_TOOLS <= names

    def test_every_new_tool_is_in_an_area(self):
        # Every new tool belongs to a loadable area group, so the model can
        # reach it with ``load_tools``.
        from plane.utils.copilot import registry

        areas = {tool.area for tool in registry if tool.name in NEW_TOOLS}
        assert areas <= ai_copilot._area_names()


@pytest.mark.unit
class TestNewToolsAreDestructiveOrNot:
    def test_is_destructive_flags_only_the_destructive_pair(self):
        assert ai_copilot.is_destructive("archive_work_items")
        assert ai_copilot.is_destructive("delete_work_items")
        ordinary = (
            "extract_document_structure",
            "create_modules",
            "create_work_items",
            "update_work_items",
            "move_work_items",
        )
        for tool in ordinary:
            assert not ai_copilot.is_destructive(tool), tool

    def test_destructive_pair_is_off_by_default(self):
        # A workspace that never opted in cannot archive or delete in bulk.
        off = ai_copilot.disabled_tools_for(type("W", (), {"ai_settings": {}})())
        assert "archive_work_items" in off
        assert "delete_work_items" in off
        # The ordinary bulk tools are not swept up with them.
        assert "update_work_items" not in off
        assert "move_work_items" not in off
        assert "create_work_items" not in off


@pytest.mark.unit
class TestDescribeActionCards:
    def test_extract_document_structure_has_no_card(self):
        # A read tool is never proposed, so describe_action falls through to the
        # generic label rather than a bespoke card.
        assert ai_copilot.describe_action(_FakeUser(), "ws", "extract_document_structure", {}) == (
            "Run extract_document_structure"
        )

    def test_create_modules_card_names_the_count(self):
        label = ai_copilot.describe_action(_FakeUser(), "ws", "create_modules", {"items": [{}, {}, {}]})
        assert label == "Create 3 module(s)"

    def test_create_work_items_card_names_the_count_and_source(self):
        label = ai_copilot.describe_action(
            _FakeUser(), "ws", "create_work_items", {"items": [{}, {}], "source_identifier": "OWNIT-4"}
        )
        assert label == "Create 2 work item(s) from OWNIT-4"

    def test_update_work_items_card_names_the_count_and_fields(self):
        label = ai_copilot.describe_action(
            _FakeUser(), "ws", "update_work_items", {"identifiers": ["a", "b", "c"], "priority": "high"}
        )
        assert label == "Update 3 work item(s) (priority)"

    def test_archive_work_items_card_names_the_count(self):
        label = ai_copilot.describe_action(
            _FakeUser(), "ws", "archive_work_items", {"identifiers": ["OWNIT-1", "OWNIT-2"]}
        )
        assert label == "Archive 2 work items (OWNIT-1, OWNIT-2)"

    def test_delete_work_items_card_names_the_count(self):
        label = ai_copilot.describe_action(_FakeUser(), "ws", "delete_work_items", {"identifiers": ["OWNIT-1"]})
        assert label == "Delete 1 work item (OWNIT-1)"


@pytest.mark.unit
class TestNewToolsInTheCatalogue:
    def test_every_new_tool_has_a_settings_switch(self):
        from plane.app.views.ai import COPILOT_TOOL_CATALOGUE

        assert NEW_TOOLS <= set(COPILOT_TOOL_CATALOGUE)

    def test_every_registered_tool_has_a_settings_switch(self):
        """A tool without a catalogue row makes the whole tool-switches save 400."""
        from plane.app.views.ai import COPILOT_TOOL_CATALOGUE

        from plane.utils.ai_copilot import ALL_TOOLS

        missing = sorted(ALL_TOOLS - set(COPILOT_TOOL_CATALOGUE))
        assert missing == [], f"Tools with no row in COPILOT_TOOL_CATALOGUE: {', '.join(missing)}"

    def test_the_bulk_template_switch_is_a_write(self):
        from plane.app.views.ai import COPILOT_TOOL_CATALOGUE

        assert COPILOT_TOOL_CATALOGUE["apply_template_to_many"]["kind"] == "write"

    def test_template_authoring_switches_are_in_the_catalogue(self):
        from plane.app.views.ai import COPILOT_TOOL_CATALOGUE

        for tool in (
            "create_template",
            "update_template",
            "duplicate_template",
            "delete_template",
            "add_template_section",
            "update_template_section",
            "delete_template_section",
            "reorder_template_sections",
        ):
            assert tool in COPILOT_TOOL_CATALOGUE, tool
        assert COPILOT_TOOL_CATALOGUE["delete_template"]["kind"] == "destructive"

    def test_destructive_pair_is_labelled_destructive(self):
        from plane.app.views.ai import COPILOT_TOOL_CATALOGUE

        assert COPILOT_TOOL_CATALOGUE["archive_work_items"]["kind"] == "destructive"
        assert COPILOT_TOOL_CATALOGUE["delete_work_items"]["kind"] == "destructive"

    def test_mutating_tools_are_labelled_write(self):
        from plane.app.views.ai import COPILOT_TOOL_CATALOGUE

        for tool in ("create_modules", "create_work_items", "update_work_items", "move_work_items"):
            assert COPILOT_TOOL_CATALOGUE[tool]["kind"] == "write", tool

    def test_read_tool_is_labelled_read(self):
        from plane.app.views.ai import COPILOT_TOOL_CATALOGUE

        assert COPILOT_TOOL_CATALOGUE["extract_document_structure"]["kind"] == "read"


@pytest.mark.unit
class TestAgentLoop:
    def test_step_budget_is_at_least_sixty(self):
        assert ai_copilot.MAX_TOOL_ROUNDS >= 60

    def test_announcement_detection(self):
        assert ai_copilot._announces_action("I'll create a module for each section.")
        assert ai_copilot._announces_action("Let me read the attached file first.")
        assert ai_copilot._announces_action("Okay, I'll search for that.")
        assert not ai_copilot._announces_action("Here is the answer: three work items.")
        assert not ai_copilot._announces_action("Would you like me to create that?")

    def test_activity_lines_are_specific(self):
        line = ai_copilot._activity_line("read_work_item", {"identifier": "OWNIT-4"}, 2, 5)
        assert line == "Reading OWNIT-4, part 2 of 5"
        assert ai_copilot._activity_line("list_projects", {}, 1, 1) == "Listing projects"
