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


@pytest.mark.unit
class TestGeneralActivityLines:
    """The four general tools name what they read, in English, on one short line.

    The panel shows one line per step, so a line is what the person reads while
    the copilot works: it must say "page "Renewals"", never "get 7dad219a-…".
    """

    UUID = "7dad219a-2c39-4f2e-9a8b-1f2e3d4c5b6a"

    def line(self, tool, args, index=1, total=1):
        from plane.utils import ai_copilot as ai_copilot_module

        return ai_copilot_module._activity_line(tool, args, index, total)

    def test_search_names_the_words(self):
        assert self.line("search", {"query": "tenancy"}) == 'Searching for "tenancy"'
        assert self.line("search", {"query": "renewal  dates", "entities": ["page"]}) == 'Searching for "renewal dates"'

    def test_search_without_words_says_workspace(self):
        assert self.line("search", {"entities": ["page"]}) == "Searching for the workspace"

    def test_get_names_the_page_not_its_id(self):
        line = self.line("get", {"entity": "page", "id": "Renewals", "project_id": "OWNIT"})
        assert line == 'Reading page "Renewals"'

    def test_get_work_item_reads_the_identifier_bare(self):
        assert self.line("get", {"entity": "work_item", "id": "OWNIT-12"}) == "Reading OWNIT-12"

    def test_get_with_only_a_uuid_says_the_noun(self):
        line = self.line("get", {"entity": "work_item", "id": f"  {self.UUID}"})
        # One item is named or implied: "a work item", never "work items".
        assert line == "Reading a work item"
        assert self.UUID not in line

    def test_list_reports_a_query_and_a_project_scope(self):
        assert (
            self.line("list", {"entity": "work_item", "filters": {"project_id": "OWNIT", "query": "overdue"}})
            == 'Listing work items matching "overdue"'
        )
        assert self.line("list", {"entity": "page", "filters": {"project_id": "OWNIT"}}) == (
            "Listing the OWNIT project"
        )

    def test_list_ignores_a_scoped_uuid(self):
        line = self.line("list", {"entity": "page", "filters": {"project_id": self.UUID}})
        assert line == "Listing a page"
        assert self.UUID not in line

    def test_describe_reads_as_a_lookup(self):
        assert self.line("describe", {"entity": "vault_file"}) == "Looking up a vault file"
        # No entity at all: the helper's own noun, not a machine string.
        assert self.line("describe", {}) == "Looking up an item"

    def test_a_section_is_named(self):
        line = self.line("get", {"entity": "module", "id": "Tenancy", "section": "h2"})
        assert line == 'Reading module "Tenancy", section "h2"'

    def test_multi_part_suffix_is_kept(self):
        assert self.line("search", {"query": "a"}, 2, 5) == 'Searching for "a", part 2 of 5'

    @pytest.mark.parametrize(
        "tool,args",
        [
            ("search", {"query": "x" * 500}),
            ("search", {"query": "x" * 500, "section": "s" * 500}),
            ("list", {"entity": "work_item", "filters": {"project_id": "A" * 200, "query": "q" * 200}}),
            ("list", {"entity": {"not": "a string"}, "filters": "not a dict"}),
            ("list", {"entity": "no such entity"}),
            ("get", None),
            ("describe", {"entity": 12345}),
        ],
    )
    def test_every_line_is_short_one_line_english(self, tool, args):
        line = self.line(tool, args)
        assert line, "a step line is never empty"
        assert len(line) <= 100
        assert "\n" not in line
        assert "_" not in line, "an underscored tool name never reaches the panel"
        assert self.UUID not in line

    def test_target_phrase_never_raises(self):
        from plane.utils.copilot._helpers import target_phrase

        for key, args in (
            (None, None),
            ("", []),
            ("work_item", {"filters": None}),
            ("page", {"filters": {"project_id": object()}}),
            ({"bad": 1}, {"entity": "page"}),
        ):
            assert isinstance(target_phrase(key, args), str)

    def test_target_phrase_matches_the_registry_aliases(self):
        from plane.utils.copilot._helpers import target_phrase

        # An alias resolves to the registry entity, so the plural is right.
        assert target_phrase("issue", {}) == "a work item"
        assert target_phrase("quicklink", {}) == "a quick link"
        assert target_phrase("draft_issue", {}) == "a draft work item"


@pytest.mark.unit
class TestHumanNamesInStepLines:
    """A step line names what it reads, never the machine id it was given.

    The panel shows one line per read, so "Reading the page "Renewals"" is the
    line a person gets; "Reading 7dad219a-…" is not. The ids a tool call carries
    are resolved before the line is built, in one lookup per id, and anything
    that will not resolve (another workspace, a deleted row, no database at all)
    falls back to a plain noun rather than the id. Without a database these
    tests pin the fallback; ``TestReferenceNames`` pins the lookups themselves.
    """

    UUID = "7dad219a-2c39-4f2e-9a8b-1f2e3d4c5b6a"
    OTHER = "0b9c1d2e-3f40-4a51-8b62-7c8d9e0f1a2b"

    def line(self, tool, args, index=1, total=1):
        from plane.utils import ai_copilot as ai_copilot_module

        return ai_copilot_module._activity_line(tool, args, index, total)

    def test_read_page_names_the_page_not_its_id(self):
        line = self.line("read_page", {"project_id": "OWNIT", "page_id": self.UUID})
        assert line == "Reading a page"
        assert self.UUID not in line

    def test_read_page_names_the_section(self):
        line = self.line("read_page", {"project_id": "OWNIT", "page_id": "Renewals", "section": "Pricing"})
        assert line == 'Reading the page "Renewals", section "Pricing"'

    def test_a_heading_id_is_not_printed_as_a_section_name(self):
        # The model pages by heading id ("h2"); its name is what a reader knows.
        line = self.line("read_page", {"project_id": "OWNIT", "page_id": "Renewals", "section": "h2"})
        assert line == 'Reading the page "Renewals"'

    def test_attachment_names_its_basename_and_section(self):
        line = self.line("read_attachment", {"attachment_id": self.UUID, "section": "h3"})
        assert line == "Reading the file"
        assert self.UUID not in line
        line = self.line("read_attachment", {"attachment_id": "spec.docx", "section": "Scope"})
        assert line == 'Reading the file "spec.docx", section "Scope"'

    def test_vault_read_uses_the_basename_of_the_path(self):
        line = self.line("vault_read_file", {"project_id": "OWNIT", "path": "/Specs/Designs/Tenancy-source.md"})
        assert line == 'Reading the file "Tenancy-source.md"'
        line = self.line("vault_read_file", {"project_id": "OWNIT", "path": "/Specs/Tenancy.md", "section": "Pricing"})
        assert line == 'Reading the file "Tenancy.md", section "Pricing"'

    @pytest.mark.parametrize(
        "tool,args",
        [
            ("read_page", {"project_id": "OWNIT", "page_id": UUID}),
            ("read_page", {"project_id": "OWNIT", "page_id": UUID, "section": UUID}),
            ("read_attachment", {"attachment_id": UUID}),
            ("vault_read_file", {"project_id": "OWNIT", "path": f"  /{UUID}.md  "}),
            ("vault_read_file", {"project_id": "OWNIT", "path": f"  {UUID}  "}),
            ("get_work_item", {"project_id": "OWNIT", "identifier": UUID}),
            ("list_work_item_comments", {"project_id": "OWNIT", "identifier": UUID}),
            ("vault_file_info", {"project_id": "OWNIT", "path": f"  {UUID}  "}),
        ],
    )
    def test_no_line_ever_carries_a_uuid(self, tool, args):
        line = self.line(tool, args)
        assert line, "a step line is never empty"
        assert len(line) <= 100
        assert "\n" not in line
        assert "_" not in line, "an underscored tool name never reaches the panel"
        assert self.UUID not in line

    def test_a_padded_id_is_still_an_id(self):
        # A model may pad a value; surrounding space must not turn an id into
        # something the line prints as if it were a name.
        line = self.line("get", {"entity": "work_item", "id": self.UUID})
        assert line == "Reading a work item"
        assert self.UUID not in line

    def test_document_phrase_never_raises(self):
        from plane.utils.copilot._helpers import _document_phrase

        phrase = _document_phrase()
        for args in (None, [], "", {"path": object()}, {"name": {"bad": 1}}, {"attachment_id": 12345}):
            assert isinstance(phrase(args), str)

    def test_reference_name_never_raises(self):
        from plane.utils.copilot._helpers import _reference_name

        for entity, value in (
            (None, None),
            ("page", object()),
            ({"bad": 1}, self.UUID),
            ("no_such_entity", self.UUID),
            ("page", ""),
        ):
            assert isinstance(_reference_name(entity, value), str)
            assert self.UUID not in _reference_name(entity, value)

    def test_prime_activity_line_never_raises(self):
        from plane.utils.copilot._helpers import _prime_activity_line

        for tool, args in (("no_such_tool", {"page_id": self.UUID}), ("read_page", None), (None, [])):
            assert _prime_activity_line(tool, args) is None


@pytest.mark.django_db
class TestReferenceNames:
    """The resolver behind those lines: one indexed lookup, scoped to the workspace."""

    UUID_KEYS = [("page_id", "page"), ("module_id", "module"), ("project_id", "project")]

    @pytest.fixture
    def project(self, workspace, create_user):
        from plane.db.models import Project, ProjectMember

        project = Project.objects.create(name="Renewals", identifier="REN", workspace=workspace)
        ProjectMember.objects.create(workspace=workspace, project=project, member=create_user, role=20, is_active=True)
        return project

    def line(self, tool, args, index=1, total=1):
        from plane.utils import ai_copilot as ai_copilot_module

        return ai_copilot_module._activity_line(tool, args, index, total)

    def test_read_page_names_the_real_page(self, workspace, create_user, project):
        from plane.db.models import Page, ProjectPage
        from plane.utils.copilot._helpers import _active_scope

        _active_scope.clear()
        page = Page.objects.create(workspace=workspace, name="Renewals policy", owned_by=create_user)
        ProjectPage.objects.create(project=project, page=page, workspace=workspace, created_by=create_user)
        assert self.line("read_page", {"project_id": "REN", "page_id": str(page.id)}) == (
            'Reading the page "Renewals policy"'
        )

    def test_the_same_id_is_resolved_once_within_a_call(self, workspace, create_user, project):
        from plane.db.models import Page, ProjectPage
        from plane.utils.copilot import _helpers

        _helpers._active_scope.clear()
        page = Page.objects.create(workspace=workspace, name="Paged doc", owned_by=create_user)
        ProjectPage.objects.create(project=project, page=page, workspace=workspace, created_by=create_user)
        calls = []
        real = _helpers._reference_value

        def counting(*args, **kwargs):
            calls.append(args)
            return real(*args, **kwargs)

        monkeypatch = pytest.MonkeyPatch()
        monkeypatch.setattr(_helpers, "_reference_value", counting)
        try:
            args = {"project_id": "REN", "page_id": str(page.id)}
            # One tool call resolves the ids its line needs, once...
            from plane.utils import ai_copilot as ai_copilot_module

            ai_copilot_module._activity_line("read_page", args, 1, 1)
            # ...and every later page of that same read reuses the name.
            for _ in range(5):
                assert (
                    ai_copilot_module._activity_line("read_page", args, 1, 1, fresh=False)
                    == 'Reading the page "Paged doc"'
                )
        finally:
            monkeypatch.undo()
        assert len(calls) == 1

    def test_a_second_page_of_one_document_is_the_same_read(self):
        from plane.utils.ai_copilot import _read_signature

        first = _read_signature("vault_read_file", {"project_id": "REN", "path": "/Specs/A.md"})
        second = _read_signature("vault_read_file", {"project_id": "REN", "path": "/Specs/A.md", "cursor": "x"})
        other = _read_signature("vault_read_file", {"project_id": "REN", "path": "/Specs/B.md"})
        assert first == second, "a continuation of one read shares its name"
        assert first != other, "a different document is a new read"

    def test_a_page_from_another_workspace_is_not_named(self, workspace, create_user):
        from plane.db.models import Page, Workspace
        from plane.utils.copilot._helpers import _active_scope

        _active_scope.clear()
        other = Workspace.objects.create(name="Other", owner=create_user, slug="other-workspace")
        page = Page.objects.create(workspace=other, name="Secret roadmap", owned_by=create_user)
        line = self.line("read_page", {"project_id": "REN", "page_id": str(page.id)})
        assert line == "Reading a page"
        assert "Secret" not in line

    def test_a_missing_or_malformed_id_degrades_to_a_noun(self):
        from plane.utils.copilot._helpers import _active_scope

        _active_scope.clear()
        # A UUID that resolves to nothing (here, none of these exist) is a noun,
        # never printed. Anything that is not an id is a name the model chose.
        for value in ("7dad219a-2c39-4f2e-9a8b-1f2e3d4c5b6a", "", None):
            line = self.line("read_page", {"project_id": "REN", "page_id": value})
            assert line == "Reading a page"
        assert self.line("read_page", {"project_id": "REN", "page_id": "Renewals"}) == ('Reading the page "Renewals"')

    def test_primer_resolves_with_one_lookup_per_id(self, project, create_user):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        from plane.utils.copilot._helpers import _active_scope, _prime_reference_names

        _active_scope.clear()
        args = {"project_id": str(project.id), "page_id": "7dad219a-2c39-4f2e-9a8b-1f2e3d4c5b6a"}
        with CaptureQueriesContext(connection) as queries:
            _prime_reference_names(create_user, "test-workspace", args)
        # project_id -> one row; page_id -> one row. Both on a primary key index.
        assert len(queries) == 2
        for query in queries.captured_queries:
            assert '"id" = ' in query["sql"] or '"id" IN ' in query["sql"]

    def test_module_id_names_the_module(self, workspace, create_user, project):
        from plane.db.models import Module, Workspace
        from plane.utils.copilot._helpers import _active_scope, _reference_name

        _active_scope.clear()
        module = Module.objects.create(name="Tenancy", project=project, workspace=workspace)
        assert _reference_name("module", str(module.id), "name", "test-workspace") == "Tenancy"
        # In a workspace the module does not belong to, it is not named.
        Workspace.objects.create(name="Other", owner=create_user, slug="other-workspace")
        assert _reference_name("module", str(module.id), "name", "other-workspace") == "a module"


@pytest.mark.unit
class TestIntentLines:
    """A read call may carry a model-written ``intent``; the step line shows it.

    The intent is the model's reason for a read ("Checking the renewal terms"),
    written in the call's arguments. The panel shows it in front of the step's
    resolved target, so a person watching gets the reason and the thing, not
    only "Reading the page "Renewals"". It is schema-only: stripped before the
    tool runs, never a second model call, and every guard below is what keeps a
    stray value from breaking a line, a layout or a machine name.
    """

    UUID = "7dad219a-2c39-4f2e-9a8b-1f2e3d4c5b6a"

    def line(self, tool, args, index=1, total=1):
        from plane.utils import ai_copilot as ai_copilot_module

        return ai_copilot_module._activity_line(tool, args, index, total)

    # -- before / after -----------------------------------------------------

    def test_an_intent_leads_the_resolved_target(self):
        assert self.line("read_work_item", {"identifier": "OWNIT-4", "intent": "Checking the renewal terms"}) == (
            "Checking the renewal terms: Reading OWNIT-4"
        )

    def test_a_general_tool_reads_the_same_way(self):
        line = self.line(
            "get", {"entity": "page", "id": "Renewals", "project_id": "OWNIT", "intent": "Confirming the price cap"}
        )
        assert line == 'Confirming the price cap: Reading page "Renewals"'

    def test_without_an_intent_the_line_is_unchanged(self):
        # The field is optional: a model that ignores it gets today's labels.
        assert self.line("read_work_item", {"identifier": "OWNIT-4"}) == "Reading OWNIT-4"

    def test_a_paged_read_keeps_the_part_suffix(self):
        line = self.line("read_work_item", {"identifier": "OWNIT-4", "intent": "Tracing the decision"}, 2, 5)
        assert line == "Tracing the decision: Reading OWNIT-4, part 2 of 5"

    # -- guards: missing, odd and oversized intents -------------------------

    @pytest.mark.parametrize("intent", [None, "", "   ", [], {}, 12, True, {"reason": "x"}])
    def test_an_unusable_intent_falls_back_to_the_label(self, intent):
        assert self.line("read_work_item", {"identifier": "OWNIT-4", "intent": intent}) == "Reading OWNIT-4"

    def test_an_oversized_intent_is_clipped_to_one_line(self):
        line = self.line("read_work_item", {"identifier": "OWNIT-4", "intent": "Checking " + "very " * 80 + "terms"})
        assert len(line) <= 100
        assert "\n" not in line
        assert line.startswith("Checking very")

    def test_a_multi_sentence_intent_keeps_its_first_clause(self):
        line = self.line(
            "read_work_item",
            {"identifier": "OWNIT-4", "intent": "Checking the renewal terms. Then I will compare the prices."},
        )
        assert line == "Checking the renewal terms: Reading OWNIT-4"

    @pytest.mark.parametrize(
        "intent",
        [
            UUID,
            f"Checking {UUID}",
            f"Reading page {UUID} for the terms",
        ],
    )
    def test_an_id_shaped_intent_is_dropped_entirely(self, intent):
        line = self.line("read_work_item", {"identifier": "OWNIT-4", "intent": intent})
        assert line == "Reading OWNIT-4"
        assert self.UUID not in line

    def test_an_underscored_tool_name_never_reaches_the_panel(self):
        line = self.line("read_work_item", {"identifier": "OWNIT-4", "intent": "Calling read_work_item again"})
        assert "_" not in line
        assert "read work item" in line

    def test_a_long_target_is_dropped_before_the_intent_is(self):
        # One line: the intent wins the room, so a target that would not fit is
        # left off rather than clipping the intent's meaning.
        line = self.line("search", {"query": "x" * 300, "intent": "Looking for the contract"})
        assert line == "Looking for the contract"
        assert len(line) <= 100

    def test_two_intents_worth_of_targets_still_fit_one_line(self):
        line = self.line("search", {"query": "renewal", "intent": "Looking for the contract"})
        assert line == 'Looking for the contract: Searching for "renewal"'

    def test_the_sanitizer_never_raises(self):
        from plane.utils.copilot._helpers import _intent_line, _sanitize_intent

        for value in (None, [], "", "  ", "x" * 5000, {"a": 1}, 12345, "\n\n", ".", "é" * 200):
            assert isinstance(_sanitize_intent(value), str)
            assert isinstance(_intent_line(value, "Reading a page"), str)

    # -- stripped before execution -----------------------------------------

    def test_the_intent_is_stripped_from_the_arguments(self):
        from plane.utils import ai_copilot as ai_copilot_module

        args = {"identifier": "OWNIT-4", "intent": "Checking the renewal terms"}
        stripped = ai_copilot_module._strip_intent(args)
        assert stripped == {"identifier": "OWNIT-4"}
        # The caller's dict is not mutated, and no intent means the same object.
        assert "intent" in args
        plain = {"identifier": "OWNIT-4"}
        assert ai_copilot_module._strip_intent(plain) is plain
        assert ai_copilot_module._strip_intent(None) is None
        assert ai_copilot_module._strip_intent(["not", "a", "dict"]) == ["not", "a", "dict"]

    def test_no_tool_receives_the_intent_key(self):
        from plane.utils.copilot import registry

        for tool in registry:
            properties = (tool.schema.get("function") or {}).get("parameters", {}).get("properties") or {}
            assert "intent" not in properties, tool.name

    # -- the schema offers it on reads only ---------------------------------

    def test_every_read_schema_offers_the_intent(self):
        from plane.utils import ai_copilot as ai_copilot_module
        from plane.utils.copilot import READ_TOOLS, registry

        # General tools are always sent; one read area is loaded on top.
        schemas = {
            s["function"]["name"]: s
            for s in ai_copilot_module.tool_schemas(loaded_areas=ai_copilot_module._area_names())
        }
        for name in sorted(READ_TOOLS):
            properties = schemas[name]["function"]["parameters"]["properties"]
            assert properties.get("intent", {}).get("type") == "string", name
        # A write never offers it: nothing but a read builds a step line.
        for tool in registry:
            if not tool.is_read:
                properties = (schemas.get(tool.name) or {"function": {"parameters": {"properties": {}}}})["function"][
                    "parameters"
                ].get("properties") or {}
                assert "intent" not in properties, tool.name

    def test_adding_the_field_does_not_mutate_the_registered_schema(self):
        from plane.utils import ai_copilot as ai_copilot_module
        from plane.utils.copilot import registry

        ai_copilot_module.tool_schemas(loaded_areas=ai_copilot_module._area_names())
        for tool in registry:
            properties = (tool.schema.get("function") or {}).get("parameters", {}).get("properties") or {}
            assert "intent" not in properties, tool.name

    def test_adding_the_field_never_raises_on_a_broken_schema(self):
        from plane.utils import ai_copilot as ai_copilot_module

        for schema in ({}, {"function": None}, {"function": {}}, {"function": {"parameters": "nope"}}, None):
            assert ai_copilot_module._with_intent_field(schema) is not None or schema is None


def _every_tool_arguments(tool) -> list[dict]:
    """Argument sets worth trying against one tool's label.

    The interesting cases are: nothing at all, a list where a string was asked
    for, an absurdly long value, and the same for every declared parameter —
    a model can send any of them, and a label still has to come out readable.
    """
    try:
        params = (tool.schema.get("function", {}) or {}).get("parameters", {}) or {}
        names = list((params.get("properties") or {}).keys())
    except Exception:  # noqa: BLE001 - a broken schema must not break the gate
        names = []
    cases = [{}, {name: None for name in names}, {name: ["not", "a", "string"] for name in names}]
    cases.append({name: "x" * 300 for name in names})
    cases.append({name: {"nested": True} for name in names})
    return cases


@pytest.mark.unit
class TestEveryToolHasAnActivityLine:
    """The anti-regression gate: no registered tool may ship without a step line.

    A tool with no line used to fall back to "Reading <tool name>" with the
    underscores taken out — "Reading update work item" — which told the person
    watching nothing about what was happening. Every registered tool is now
    covered either by a line next to the tool (``Tool.activity_line``), by the
    shared set in ``activity_lines.LINES``, or by the four general tools' own
    labelling. A new tool that lands in none of those fails here, which is the
    point: the panel is a product surface, and a tool that cannot describe
    itself has not been finished.

    The gate also holds the line itself to the contract the panel depends on:
    one English line, at most 100 characters, no raw UUID and no machine name.
    """

    UUID = "7dad219a-2c39-4f2e-9a8b-1f2e3d4c5b6a"

    def tools(self):
        from plane.utils.copilot.base import registry

        return registry.all()

    def test_the_registry_is_not_empty(self):
        # A gate over an empty registry passes for the wrong reason.
        assert len(self.tools()) > 100

    def test_every_registered_tool_has_a_line(self):
        from plane.utils.copilot.activity_lines import LINES
        from plane.utils.copilot.base import GENERAL_TOOLS

        missing = sorted(
            tool.name
            for tool in self.tools()
            if tool.activity_line is None and tool.name not in LINES and tool.name not in GENERAL_TOOLS
        )
        assert not missing, (
            "These tools have no activity line, so the panel would show a machine name: "
            f"{missing}. Give each a label in plane/utils/copilot/activity_lines.py."
        )

    def test_no_shared_line_is_orphaned(self):
        # A label for a tool that no longer exists is dead code that hides a
        # rename; either the tool moved or the label should go.
        from plane.utils.copilot.activity_lines import LINES
        from plane.utils.copilot.base import registry

        orphans = sorted(name for name in LINES if name not in registry)
        assert not orphans, f"Lines for tools that are not registered: {orphans}"

    def test_no_shared_line_shadows_the_tool_itself(self):
        # When both exist the tool's own line wins, so the shared one would be
        # silently ignored. That is a bug waiting to confuse the next reader.
        from plane.utils.copilot.activity_lines import LINES

        shadowed = sorted(tool.name for tool in self.tools() if tool.activity_line is not None and tool.name in LINES)
        assert not shadowed, f"Declared twice (tool and shared set): {shadowed}"

    def test_every_tool_line_is_readable_and_safe_with_no_arguments(self):
        """Every line, with nothing supplied: short, one line, no UUID or tool name."""
        self.assert_line_contract(lambda tool: {})

    def test_every_tool_line_survives_hostile_arguments(self):
        """Every line, handed a list where a string was asked for, and so on."""
        for tool in self.tools():
            for args in _every_tool_arguments(tool):
                self.assert_line(tool, args)

    def assert_line(self, tool, args):
        line = ai_copilot._activity_line(tool.name, args, 1, 1)
        assert isinstance(line, str) and line.strip(), f"{tool.name} produced no line for {args!r}"
        assert "\n" not in line, f"{tool.name} produced more than one line: {line!r}"
        assert len(line) <= 100, f"{tool.name} is {len(line)} chars: {line!r}"
        assert self.UUID not in line, f"{tool.name} leaked an id: {line!r}"
        # The machine name never reaches the panel, in any spelling.
        assert "_" not in line, f"{tool.name} leaked a machine name: {line!r}"
        assert tool.name not in line, f"{tool.name} named itself instead of its action: {line!r}"
        # An English sentence starts with a capital.
        assert line[0].isupper(), f"{tool.name} does not start a sentence: {line!r}"
        return line

    def assert_line_contract(self, args_for):
        for tool in self.tools():
            self.assert_line(tool, args_for(tool))

    def test_every_read_tool_names_what_it_reads(self):
        # The reads are what the panel shows while it works; each must say what
        # it is reading, not merely that it is reading.
        from plane.utils.copilot.base import GENERAL_TOOLS

        generic = {"Reading a page", "Reading a work item", "Reading the file"}
        for tool in self.tools():
            if not tool.is_read:
                continue
            line = ai_copilot._activity_line(tool.name, {}, 1, 1)
            if tool.name in GENERAL_TOOLS:
                continue
            assert line not in {"Reading", "Reading a"}, f"{tool.name} has an empty read line"
            # A bare noun is the documented fallback; a machine name is not.
            if line in generic:
                continue
            assert line.startswith(
                (
                    "Reading",
                    "Listing",
                    "Searching",
                    "Summarising",
                    "Computing",
                    "Counting",
                    "Aggregating",
                    "Extracting",
                    "Finding",
                    "Checking",
                )
            ), f"{tool.name} reads as {line!r}, not an activity"

    def test_paging_suffix_never_breaks_the_limit(self):
        # A long target plus ", part 12 of 60" must still fit one line.
        for tool in self.tools():
            line = ai_copilot._activity_line(tool.name, {"name": "y" * 300, "query": "q" * 300}, 12, 60)
            assert len(line) <= 100, f"{tool.name} overflows when paged: {line!r}"

    def test_a_write_line_is_a_sentence_not_a_tool_name(self):
        # Writes never get "Reading …" and never get the paged suffix.
        for tool in self.tools():
            if tool.is_read:
                continue
            line = ai_copilot._activity_line(tool.name, {}, 2, 5)
            assert not line.startswith("Reading "), f"{tool.name} is a write, not a read: {line!r}"
            assert ", part 2 of 5" not in line, f"{tool.name} is a write, never paged: {line!r}"
