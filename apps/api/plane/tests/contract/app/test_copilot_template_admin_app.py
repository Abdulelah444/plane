# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The Copilot authors document templates: create, edit, delete, duplicate, sections.

Covers the card's acceptance list, one case per rule:

* a MEMBER is refused on every authoring tool (templates are project settings);
* ``blocks`` is validated against the known block descriptors, with a message
  the model can fix;
* ``duplicate_template`` yields a full copy, sections and their fields included;
* ``delete_template`` is soft and the template disappears from ``list_templates``;
* an ``is_default`` collision returns the constraint's error, never a 500;
* approval diffs, and undo (delete → restore, update → previous values).
"""

import uuid

import pytest

from plane.db.models import (
    Project,
    ProjectMember,
    ProjectTemplate,
    ProjectTemplateSection,
    User,
)
from plane.utils.ai_copilot import (
    DESTRUCTIVE_TOOLS,
    MUTATING_TOOLS,
    describe_action,
    execute_action,
    is_destructive,
    run_read_tool,
)
from plane.utils.copilot_diff import preview_diff


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _user(prefix):
    token = uuid.uuid4().hex[:8]
    return User.objects.create(email=f"{prefix}-{token}@example.com", username=f"{prefix}-{token}")


@pytest.fixture
def project(workspace, create_user):
    project = Project.objects.create(name="Templates", identifier="TPL", workspace=workspace)
    ProjectMember.objects.create(workspace=workspace, project=project, member=create_user, role=20, is_active=True)
    return project


@pytest.fixture
def member_user(workspace, project):
    """A real MEMBER of the project (not an admin)."""
    user = _user("tpl-member")
    ProjectMember.objects.create(workspace=workspace, project=project, member=user, role=15, is_active=True)
    return user


@pytest.fixture
def template(project):
    template = ProjectTemplate.objects.create(
        project=project,
        workspace=project.workspace,
        name="Design doc",
        kind="task",
        rules="Use the source.",
        description="A design document.",
    )
    ProjectTemplateSection.objects.create(
        template=template,
        key="needs",
        heading="Needs",
        prompt="One row per module.",
        order=0,
        blocks=[{"type": "table", "columns": [{"key": "from", "label": "From", "ref": "tests.name"}]}],
    )
    ProjectTemplateSection.objects.create(
        template=template,
        key="tests",
        heading="Tests",
        prompt="Acceptance tests.",
        order=1,
        blocks=[{"type": "checklist", "fixed_items": ["Every listed test is green."]}],
    )
    ProjectTemplateSection.objects.create(template=template, key="notes", heading="Notes", prompt="Free text.", order=2)
    return template


def _run(user, project, tool, args):
    return execute_action(user, project.workspace.slug, tool, {"project_id": str(project.id), **args})


def _template(user, project, tool, args):
    return _run(user, project, tool, args)


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestRegistry:
    def test_authoring_tools_are_registered_in_the_right_tiers(self):
        for tool in (
            "create_template",
            "update_template",
            "duplicate_template",
            "add_template_section",
            "update_template_section",
            "delete_template_section",
            "reorder_template_sections",
        ):
            assert tool in MUTATING_TOOLS, tool
        assert "delete_template" in DESTRUCTIVE_TOOLS
        assert is_destructive("delete_template")

    def test_every_authoring_tool_is_undoable(self):
        from plane.utils.copilot import registry

        for tool in registry:
            if tool.area != "templates" or tool.is_read:
                continue
            assert tool.inverse is not None, f"{tool.name} has no undo plan"
            assert tool.snapshot is not None, f"{tool.name} has no snapshot"


# ---------------------------------------------------------------------------
# Permissions
# ---------------------------------------------------------------------------


@pytest.mark.contract
class TestPermissions:
    @pytest.mark.django_db
    @pytest.mark.parametrize(
        "tool,args",
        [
            ("create_template", {"name": "New"}),
            ("update_template", {"template_id": "x", "description": "changed"}),
            ("delete_template", {"template_id": "x"}),
            ("duplicate_template", {"template_id": "x"}),
            ("add_template_section", {"template_id": "x", "heading": "New"}),
            ("update_template_section", {"template_id": "x", "section_id": "needs", "heading": "X"}),
            ("delete_template_section", {"template_id": "x", "section_id": "needs"}),
            ("reorder_template_sections", {"template_id": "x", "order": ["needs"]}),
        ],
    )
    def test_a_member_is_denied(self, project, member_user, template, tool, args):
        args = {**args, "template_id": str(template.id)}
        result = _template(member_user, project, tool, args)
        assert "admin" in result["error"].lower()

    @pytest.mark.django_db
    def test_a_member_cannot_be_proposed_one_either(self, project, member_user, template):
        from plane.utils.copilot import registry

        tool = registry.get("update_template")
        problem = tool.validate(
            member_user, project.workspace.slug, {"project_id": str(project.id), "template_id": str(template.id)}
        )
        assert problem and "admin" in problem.lower()

    @pytest.mark.django_db
    def test_an_outsider_cannot_author(self, project, template):
        outsider = _user("tpl-outsider")
        result = _template(outsider, project, "update_template", {"template_id": str(template.id), "description": "x"})
        assert "error" in result


# ---------------------------------------------------------------------------
# create_template
# ---------------------------------------------------------------------------


@pytest.mark.contract
class TestCreateTemplate:
    @pytest.mark.django_db
    def test_a_template_and_its_sections_are_created_in_one_call(self, project, create_user):
        result = _template(
            create_user,
            project,
            "create_template",
            {
                "name": "Bug report",
                "kind": "task",
                "description": "How we file bugs",
                "rules": "Be specific.",
                "sections": [
                    {
                        "heading": "What happened",
                        "prompt": "Describe the reproduction.",
                        "source": "generated",
                        "collector": "",
                    },
                    {"heading": "Open questions", "source": "collected", "collector": "open_items"},
                ],
            },
        )
        assert "error" not in result, result
        assert result["name"] == "Bug report"
        assert [section["heading"] for section in result["sections"]] == ["What happened", "Open questions"]
        assert [section["key"] for section in result["sections"]] == ["what-happened", "open-questions"]
        assert result["sections"][1]["collector"] == "open_items"

        created = ProjectTemplate.objects.get(pk=result["id"])
        assert created.sections.count() == 2

    @pytest.mark.django_db
    def test_a_live_name_per_kind_is_enforced(self, project, create_user, template):
        result = _template(create_user, project, "create_template", {"name": "design doc", "kind": "task"})
        assert "already exists" in result["error"]
        assert ProjectTemplate.objects.filter(project=project, deleted_at__isnull=True).count() == 1

        # The same name is fine for the other kind: names are unique per kind.
        other = _template(create_user, project, "create_template", {"name": "Design doc", "kind": "page"})
        assert "error" not in other, other

    @pytest.mark.django_db
    def test_an_unknown_block_type_is_rejected_with_a_fixable_message(self, project, create_user):
        result = _template(
            create_user,
            project,
            "create_template",
            {
                "name": "Bad blocks",
                "sections": [{"heading": "Table", "blocks": [{"type": "spreadsheet"}]}],
            },
        )
        assert "Unknown block type" in result["error"]
        assert "table" in result["error"]  # it lists the known types
        assert not ProjectTemplate.objects.filter(name="Bad blocks").exists()

    @pytest.mark.django_db
    def test_a_block_with_an_unknown_field_is_rejected(self, project, create_user):
        result = _template(
            create_user,
            project,
            "create_template",
            {
                "name": "Bad field",
                "sections": [{"heading": "Notes", "blocks": [{"type": "prose", "columns": []}]}],
            },
        )
        assert "prose block has no field" in result["error"]
        assert not ProjectTemplate.objects.filter(name="Bad field").exists()

    @pytest.mark.django_db
    def test_an_unknown_template_field_is_reported_not_dropped(self, project, create_user):
        result = _template(
            create_user,
            project,
            "create_template",
            {"name": "Quiet typo", "descripiton": "author meant description"},
        )
        assert "descripiton" in result["error"]
        assert 'no field "descripiton"' in result["error"]
        assert not ProjectTemplate.objects.filter(name="Quiet typo").exists()

    @pytest.mark.django_db
    def test_an_unknown_field_on_update_is_reported_not_dropped(self, project, create_user, template):
        result = _template(
            create_user,
            project,
            "update_template",
            {"template_id": str(template.id), "is_defualt": True},
        )
        assert "is_defualt" in result["error"]
        template.refresh_from_db()
        assert template.is_default is False

    @pytest.mark.django_db
    def test_an_unknown_section_field_is_reported_not_dropped(self, project, create_user):
        result = _template(
            create_user,
            project,
            "create_template",
            {
                "name": "Quiet section typo",
                "sections": [{"heading": "Notes", "prompt_text": "the model meant prompt"}],
            },
        )
        assert "prompt_text" in result["error"]
        assert not ProjectTemplate.objects.filter(name="Quiet section typo").exists()

    @pytest.mark.django_db
    def test_a_table_without_columns_is_rejected(self, project, create_user, template):
        result = _template(
            create_user,
            project,
            "add_template_section",
            {"template_id": str(template.id), "heading": "Matrix", "blocks": [{"type": "table", "columns": []}]},
        )
        assert "needs columns" in result["error"]

    @pytest.mark.django_db
    def test_a_bad_ref_names_the_sections_that_do_exist(self, project, create_user, template):
        result = _template(
            create_user,
            project,
            "add_template_section",
            {
                "template_id": str(template.id),
                "heading": "Links",
                "blocks": [{"type": "table", "columns": [{"key": "a", "label": "A", "ref": "missing.name"}]}],
            },
        )
        assert "names no section" in result["error"]
        assert "needs" in result["error"]

    @pytest.mark.django_db
    def test_a_collected_section_without_a_collector_is_rejected(self, project, create_user, template):
        result = _template(
            create_user,
            project,
            "add_template_section",
            {"template_id": str(template.id), "heading": "Built by nobody", "source": "collected"},
        )
        assert "collector" in result["error"]


# ---------------------------------------------------------------------------
# The visual block contract (plan 2b)
# ---------------------------------------------------------------------------

VISUAL_BLOCK = {
    "type": "html",
    "kind": "html",
    "title": "Delivery dashboard",
    "prompt": "A dashboard of this cycle's work items by state, with a tab per area.",
    "allow_scripts": True,
    "allow_api": True,
    "min_height": 480,
}


@pytest.mark.contract
class TestVisualBlockContract:
    """A visual block says what it is and what it shows; both survive a write."""

    @pytest.mark.django_db
    def test_kind_prompt_and_flags_survive_create(self, project, create_user):
        result = _template(
            create_user,
            project,
            "create_template",
            {"name": "Visual doc", "sections": [{"heading": "Dashboard", "blocks": [VISUAL_BLOCK]}]},
        )
        assert "error" not in result, result
        stored = ProjectTemplateSection.objects.get(template_id=result["id"])
        assert stored.blocks[0] == VISUAL_BLOCK

    @pytest.mark.django_db
    def test_kind_prompt_and_flags_survive_update(self, project, create_user, template):
        result = _template(
            create_user,
            project,
            "update_template_section",
            {"template_id": str(template.id), "section_id": "notes", "blocks": [VISUAL_BLOCK]},
        )
        assert "error" not in result, result
        section = ProjectTemplateSection.objects.get(template=template, key="notes")
        assert section.blocks == [VISUAL_BLOCK]
        assert result["section"]["blocks"][0]["prompt"].startswith("A dashboard")

    @pytest.mark.django_db
    def test_a_mermaid_block_takes_a_prompt_but_no_kind(self, project, create_user, template):
        ok = _template(
            create_user,
            project,
            "update_template_section",
            {
                "template_id": str(template.id),
                "section_id": "notes",
                "blocks": [{"type": "mermaid", "prompt": "The request flow", "min_height": 300}],
            },
        )
        assert "error" not in ok, ok

        wrong = _template(
            create_user,
            project,
            "update_template_section",
            {
                "template_id": str(template.id),
                "section_id": "notes",
                "blocks": [{"type": "mermaid", "kind": "chart", "prompt": "x"}],
            },
        )
        assert "leave kind out" in wrong["error"]

    @pytest.mark.django_db
    def test_an_unknown_kind_is_rejected_with_the_choices(self, project, create_user, template):
        result = _template(
            create_user,
            project,
            "update_template_section",
            {
                "template_id": str(template.id),
                "section_id": "notes",
                "blocks": [{"type": "html", "kind": "webgl", "prompt": "x"}],
            },
        )
        assert "kind must be one of" in result["error"]
        assert "html" in result["error"] and "mermaid" in result["error"]

    @pytest.mark.django_db
    def test_a_flag_that_is_not_a_boolean_is_rejected(self, project, create_user, template):
        result = _template(
            create_user,
            project,
            "update_template_section",
            {
                "template_id": str(template.id),
                "section_id": "notes",
                "blocks": [{"type": "html", "kind": "html", "prompt": "x", "allow_api": "yes"}],
            },
        )
        assert "allow_api must be true or false" in result["error"]

    @pytest.mark.django_db
    def test_the_generation_pipeline_offers_the_block_to_the_model(self, project, create_user, template):
        from plane.utils.template_generation import _schema_for_model

        _template(
            create_user,
            project,
            "update_template_section",
            {"template_id": str(template.id), "section_id": "notes", "blocks": [VISUAL_BLOCK]},
        )
        section = ProjectTemplateSection.objects.get(template=template, key="notes")
        schema = _schema_for_model({"blocks": section.blocks})
        assert '"kind": "html"' in schema
        assert "A dashboard of this cycle" in schema
        assert '"allow_api": true' in schema


# ---------------------------------------------------------------------------
# update_template
# ---------------------------------------------------------------------------


@pytest.mark.contract
class TestUpdateTemplate:
    @pytest.mark.django_db
    def test_fields_are_changed(self, project, create_user, template):
        result = _template(
            create_user,
            project,
            "update_template",
            {"template_id": str(template.id), "description": "A short summary", "rules": "New rules", "icon": "📐"},
        )
        assert "error" not in result, result
        template.refresh_from_db()
        assert template.description == "A short summary"
        assert template.rules == "New rules"
        assert template.icon == "📐"

    @pytest.mark.django_db
    def test_a_default_collision_returns_the_constraint_error(self, project, create_user, template):
        ProjectTemplate.objects.create(
            project=project,
            workspace=project.workspace,
            name="Executor",
            kind="task",
            is_default=True,
        )
        result = _template(
            create_user, project, "update_template", {"template_id": str(template.id), "is_default": True}
        )
        assert "Executor" in result["error"]
        assert "already the default" in result["error"]
        template.refresh_from_db()
        assert template.is_default is False

    @pytest.mark.django_db
    def test_clearing_the_only_default_is_refused(self, project, create_user, template):
        ProjectTemplate.objects.filter(pk=template.pk).update(is_default=True)
        result = _template(
            create_user, project, "update_template", {"template_id": str(template.id), "is_default": False}
        )
        assert "cannot be left without a default" in result["error"]

    @pytest.mark.django_db
    def test_becoming_the_default_works_when_none_exists(self, project, create_user, template):
        result = _template(
            create_user, project, "update_template", {"template_id": str(template.id), "is_default": True}
        )
        assert "error" not in result, result
        template.refresh_from_db()
        assert template.is_default is True

    @pytest.mark.django_db
    def test_renaming_onto_a_live_name_is_refused(self, project, create_user, template):
        ProjectTemplate.objects.create(project=project, workspace=project.workspace, name="Executor", kind="task")
        result = _template(
            create_user, project, "update_template", {"template_id": str(template.id), "name": "Executor"}
        )
        assert "already exists" in result["error"]


# ---------------------------------------------------------------------------
# duplicate_template
# ---------------------------------------------------------------------------


@pytest.mark.contract
class TestDuplicateTemplate:
    @pytest.mark.django_db
    def test_the_copy_carries_every_section_field(self, project, create_user, template):
        result = _template(create_user, project, "duplicate_template", {"template_id": str(template.id)})
        assert "error" not in result, result
        assert result["name"] == "Design doc (copy)"
        assert result["is_default"] is False
        assert result["rules"] == "Use the source."
        assert [section["key"] for section in result["sections"]] == ["needs", "tests", "notes"]
        assert result["sections"][0]["blocks"][0]["columns"][0]["ref"] == "tests.name"
        assert result["sections"][1]["blocks"][0]["fixed_items"] == ["Every listed test is green."]

        copy = ProjectTemplate.all_objects.get(pk=result["id"])
        assert copy.project_id == project.id
        assert copy.sections.count() == template.sections.filter(deleted_at__isnull=True).count()

    @pytest.mark.django_db
    def test_a_second_copy_gets_a_free_name(self, project, create_user, template):
        first = _template(create_user, project, "duplicate_template", {"template_id": str(template.id)})
        # Copying the same source twice would name both "Design doc (copy)", so
        # the name walks on rather than colliding with the live one.
        second = _template(create_user, project, "duplicate_template", {"template_id": str(template.id)})
        assert first["name"] == "Design doc (copy)"
        assert second["name"] == "Design doc (copy 2)"
        # Copying the copy says the original's name once, not "copy (copy)".
        third = _template(create_user, project, "duplicate_template", {"template_id": first["id"]})
        assert third["name"] == "Design doc (copy 2)" or third["name"].count("copy") == 1


# ---------------------------------------------------------------------------
# delete_template
# ---------------------------------------------------------------------------


@pytest.mark.contract
class TestDeleteTemplate:
    @pytest.mark.django_db
    def test_delete_is_soft_and_hides_it_from_list_templates(self, project, create_user, template):
        from plane.db.models import TemplateGeneration

        TemplateGeneration.objects.create(
            project=project, workspace=project.workspace, template=template, source_text="x"
        )
        described = describe_action(
            create_user,
            project.workspace.slug,
            "delete_template",
            {"project_id": str(project.id), "template_id": str(template.id)},
        )
        assert "Design doc" in described
        assert "3 sections" in described
        assert "1 generated document" in described

        result = _template(create_user, project, "delete_template", {"template_id": str(template.id)})
        assert "error" not in result, result
        assert result["deleted"] is True

        template.refresh_from_db()
        assert template.deleted_at is not None
        assert template.is_default is False

        listing = run_read_tool(create_user, project.workspace.slug, "list_templates", {"project_id": str(project.id)})
        assert [row["name"] for row in listing["templates"]] == []
        # A generated document is not touched by the delete.
        assert TemplateGeneration.objects.filter(template=template).count() == 1


# ---------------------------------------------------------------------------
# Sections
# ---------------------------------------------------------------------------


@pytest.mark.contract
class TestTemplateSections:
    @pytest.mark.django_db
    def test_a_section_is_added_and_get_template_sees_it(self, project, create_user, template):
        result = _template(
            create_user,
            project,
            "add_template_section",
            {
                "template_id": str(template.id),
                "heading": "Rollout plan",
                "prompt": "How it ships.",
                "placeholder": "Steps, owners, dates",
                "blocks": [{"type": "list"}],
                "rules": [{"kind": "has_at_least_one", "from": "runtime", "field": "name", "to": "needs"}],
            },
        )
        assert "error" not in result, result
        detail = run_read_tool(
            create_user,
            project.workspace.slug,
            "get_template",
            {"project_id": str(project.id), "template_id": str(template.id)},
        )
        assert [section["heading"] for section in detail["sections"]] == [
            "Needs",
            "Tests",
            "Notes",
            "Rollout plan",
        ]
        assert detail["sections"][-1]["placeholder"] == "Steps, owners, dates"

    @pytest.mark.django_db
    def test_inserting_at_a_position_shifts_the_rest(self, project, create_user, template):
        _template(
            create_user,
            project,
            "add_template_section",
            {"template_id": str(template.id), "heading": "Intro", "order": 0},
        )
        keys = list(
            ProjectTemplateSection.objects.filter(template=template, deleted_at__isnull=True)
            .order_by("order", "created_at")
            .values_list("key", flat=True)
        )
        assert keys == ["intro", "needs", "tests", "notes"]

    @pytest.mark.django_db
    def test_the_generation_pipeline_sees_the_new_order(self, project, create_user, template):
        from plane.utils.template_generation import hydrate_sections

        _template(
            create_user,
            project,
            "reorder_template_sections",
            {"template_id": str(template.id), "order": ["notes", "needs", "tests"]},
        )
        template.refresh_from_db()
        assert [section["key"] for section in hydrate_sections(template)] == ["notes", "needs", "tests"]

    @pytest.mark.django_db
    def test_a_partial_reorder_is_refused(self, project, create_user, template):
        result = _template(
            create_user, project, "reorder_template_sections", {"template_id": str(template.id), "order": ["notes"]}
        )
        assert "Name every section" in result["error"]

    @pytest.mark.django_db
    def test_a_section_field_changes(self, project, create_user, template):
        result = _template(
            create_user,
            project,
            "update_template_section",
            {"template_id": str(template.id), "section_id": "tests", "prompt": "Every acceptance test."},
        )
        assert "error" not in result, result
        section = ProjectTemplateSection.objects.get(template=template, key="tests")
        assert section.prompt == "Every acceptance test."

    @pytest.mark.django_db
    def test_a_changed_key_is_refused(self, project, create_user, template):
        result = _template(
            create_user,
            project,
            "update_template_section",
            {"template_id": str(template.id), "section_id": "tests", "key": "acceptance"},
        )
        assert "stable" in result["error"]
        assert ProjectTemplateSection.objects.filter(template=template, key="tests").exists()

    @pytest.mark.django_db
    def test_deleting_a_section_is_soft_and_hides_it(self, project, create_user, template):
        result = _template(
            create_user, project, "delete_template_section", {"template_id": str(template.id), "section_id": "notes"}
        )
        assert "error" not in result, result
        notes = ProjectTemplateSection.all_objects.get(template=template, key="notes")
        assert notes.deleted_at is not None
        detail = run_read_tool(
            create_user,
            project.workspace.slug,
            "get_template",
            {"project_id": str(project.id), "template_id": str(template.id)},
        )
        assert [section["key"] for section in detail["sections"]] == ["needs", "tests"]

    @pytest.mark.django_db
    def test_a_deleted_section_key_can_be_reused(self, project, create_user, template):
        _template(
            create_user, project, "delete_template_section", {"template_id": str(template.id), "section_id": "notes"}
        )
        result = _template(
            create_user, project, "add_template_section", {"template_id": str(template.id), "heading": "Notes"}
        )
        assert "error" not in result, result


# ---------------------------------------------------------------------------
# Diffs and undo
# ---------------------------------------------------------------------------


@pytest.mark.contract
class TestDiffsAndUndo:
    @pytest.mark.django_db
    def test_update_diff_shows_before_and_after(self, project, create_user, template):
        preview = preview_diff(
            create_user,
            project.workspace.slug,
            "update_template",
            {"project_id": str(project.id), "template_id": str(template.id), "description": "New summary"},
        )
        rows = preview["items"][0]["fields"]
        assert {"field": "description", "before": "A design document.", "after": "New summary"} in rows

    @pytest.mark.django_db
    @pytest.mark.django_db
    def test_section_diff_shows_the_prompt_change(self, project, create_user, template):
        preview = preview_diff(
            create_user,
            project.workspace.slug,
            "update_template_section",
            {"project_id": str(project.id), "template_id": str(template.id), "section_id": "tests", "prompt": "New"},
        )
        rows = preview["items"][0]["fields"]
        assert rows == [{"field": "prompt", "before": "Acceptance tests.", "after": "New"}]

    def test_delete_undo_restores_the_template(self):
        from plane.utils.copilot import registry

        plan = registry.get("delete_template").inverse({}, {"template_id": "t-1"}, {"id": "t-1", "name": "Design doc"})
        assert plan["undoable"] is True
        assert plan["steps"] == [{"op": "restore_templates", "ids": ["t-1"]}]

    def test_update_undo_restores_the_previous_values(self):
        from plane.utils.copilot import registry

        before = {
            "project_id": "p-1",
            "template_id": "t-1",
            "fields": {"name": "Design doc", "description": "Old", "is_default": False},
        }
        plan = registry.get("update_template").inverse({}, before, {"id": "t-1"})
        assert plan["undoable"] is True
        assert plan["steps"][0]["op"] == "set_templates"
        assert plan["steps"][0]["items"][0]["fields"]["description"] == "Old"

    def test_section_undo_restores_every_section(self):
        from plane.utils.copilot import registry

        before = {
            "template_id": "t-1",
            "sections": [
                {"id": "s-2", "key": "tests", "fields": {"order": 1}, "deleted_at": None},
                {"id": "s-1", "key": "needs", "fields": {"order": 0}, "deleted_at": None},
            ],
        }
        plan = registry.get("reorder_template_sections").inverse({}, before, {"id": "t-1"})
        assert plan["steps"][0]["op"] == "set_template_sections"
        assert [item["id"] for item in plan["steps"][0]["items"]] == ["s-2", "s-1"]

    @pytest.mark.django_db
    def test_undo_applies_against_the_database(self, project, create_user, template):
        """The stored plan, applied, really puts the previous values back."""
        from plane.utils import copilot_undo
        from plane.utils.copilot import registry

        entry = registry.get("update_template")
        args = {"project_id": str(project.id), "template_id": str(template.id), "description": "Changed"}
        before = copilot_undo.capture(create_user, project.workspace.slug, "update_template", args)
        result = _template(
            create_user, project, "update_template", {"template_id": str(template.id), "description": "Changed"}
        )
        assert "error" not in result, result
        template.refresh_from_db()
        assert template.description == "Changed"

        plan = entry.inverse(args, before, result)
        applied = copilot_undo.apply_plan(create_user, project.workspace.slug, plan)
        assert applied.get("error") is None, applied
        template.refresh_from_db()
        assert template.description == "A design document."

    @pytest.mark.django_db
    def test_delete_undo_applies_against_the_database(self, project, create_user, template):
        from plane.utils import copilot_undo
        from plane.utils.copilot import registry

        args = {"project_id": str(project.id), "template_id": str(template.id)}
        result = _template(create_user, project, "delete_template", {"template_id": str(template.id)})
        plan = registry.get("delete_template").inverse(args, {}, result)
        applied = copilot_undo.apply_plan(create_user, project.workspace.slug, plan)
        assert applied.get("error") is None, applied
        template.refresh_from_db()
        assert template.deleted_at is None
        assert template.sections.filter(deleted_at__isnull=True).count() == 3

    @pytest.mark.django_db
    def test_section_delete_undo_restores_the_row_in_place(self, project, create_user, template):
        from plane.utils import copilot_undo
        from plane.utils.copilot import registry

        args = {"project_id": str(project.id), "template_id": str(template.id), "section_id": "notes"}
        before = copilot_undo.capture(create_user, project.workspace.slug, "delete_template_section", args)
        result = _template(
            create_user, project, "delete_template_section", {"template_id": str(template.id), "section_id": "notes"}
        )
        notes_id = result["section_id"]
        plan = registry.get("delete_template_section").inverse(args, before, result)
        applied = copilot_undo.apply_plan(create_user, project.workspace.slug, plan)
        assert applied.get("error") is None, applied
        notes = ProjectTemplateSection.all_objects.get(pk=notes_id)
        assert notes.deleted_at is None
        assert notes.order == 2


# ---------------------------------------------------------------------------
# Every field, field by field (the report's own acceptance test)
# ---------------------------------------------------------------------------

#: Ten sections that together exercise every template field, every section
#: field and every block type the renderer knows — including a table with a
#: ``title`` and row ids, and the relations diagram. Written so ``json.dumps``
#: of the input equals the JSON the write stores, so the test can compare the
#: spec against the stored template field by field.
TEN_SECTION_SPEC = {
    "name": "Decision record",
    "kind": "task",
    "description": "A decision and its trace, from problem to rollout.",
    "rules": "Prefer the source over assumed names.",
    "icon": "🧭",
    "sort_order": 7,
    "is_default": True,
    "sections": [
        {
            "key": "summary",
            "heading": "Summary",
            "placeholder": "One paragraph",
            "prompt": "One paragraph stating the decision.",
            "source": "generated",
            "collector": "",
            "rules": [],
            "blocks": [
                {"type": "prose", "title": "Decision", "exact_lines": 1, "max_lines": 4},
                {"type": "list", "title": "Alternatives", "min_items": 1},
            ],
        },
        {
            "key": "acceptance",
            "heading": "Acceptance",
            "placeholder": "Checklist",
            "prompt": "The criteria that make the decision true.",
            "source": "generated",
            "collector": "",
            "rules": [],
            "blocks": [
                {"type": "checklist", "title": "Criteria", "min_items": 1, "fixed_items": ["Ship it."]},
                {"type": "checks", "title": "Automated checks"},
            ],
        },
        {
            "key": "matrix",
            "heading": "Matrix",
            "placeholder": "A comparison table",
            "prompt": "Rows compare the options.",
            "source": "generated",
            "collector": "",
            "rules": [
                {
                    "kind": "covered_by",
                    "from": "acceptance",
                    "field": "name",
                    "to": "matrix",
                    "label": "Each criterion appears.",
                }
            ],
            "blocks": [
                {
                    "type": "table",
                    "title": "Options",
                    "columns": [
                        {"key": "option", "label": "Option"},
                        {"key": "cost", "label": "Cost", "ref": "acceptance.name"},
                    ],
                    "min_rows": 2,
                    "row_id_prefix": "R",
                    "fixed_first_rows": [{"option": "Option", "cost": "Cost"}],
                    "role": "tasks",
                }
            ],
        },
        {
            "key": "people",
            "heading": "People",
            "placeholder": "Who decided",
            "prompt": "One card per person involved.",
            "source": "generated",
            "collector": "",
            "rules": [],
            "blocks": [
                {
                    "type": "cards",
                    "title": "People",
                    "id_prefix": "P",
                    "title_label": "Name",
                    "min_cards": 1,
                    "fields": [
                        {"key": "name", "label": "Name", "kind": "text"},
                        {"key": "roles", "label": "Roles", "kind": "list"},
                        {"key": "history", "label": "History", "kind": "table", "columns": [
                            {"key": "when", "label": "When"},
                            {"key": "what", "label": "What"},
                        ]},
                    ],
                }
            ],
        },
        {
            "key": "trace",
            "heading": "Trace",
            "placeholder": "Coverage",
            "prompt": "Every requirement maps to a decision.",
            "source": "generated",
            "collector": "",
            "rules": [],
            "blocks": [{"type": "coverage", "title": "Trace", "from_column": "Requirement", "to_column": "Decision"}],
        },
        {
            "key": "links",
            "heading": "Links",
            "placeholder": "Relations",
            "prompt": "Which decisions depend on which.",
            "source": "generated",
            "collector": "",
            "rules": [],
            "blocks": [
                {
                    "type": "relations",
                    "title": "Relations diagram",
                    "needs_column": "Depends on",
                    "gives_column": "Provides",
                    "what_column": "Decision",
                    "self": "This module",
                }
            ],
        },
        {
            "key": "open-items",
            "heading": "Open items",
            "placeholder": "List of open questions",
            "prompt": "Open questions raised by this decision.",
            "source": "generated",
            "collector": "",
            "rules": [],
            "blocks": [{"type": "open_items", "title": "Open items"}],
        },
        {
            "key": "visual",
            "heading": "Visual",
            "placeholder": "A dashboard",
            "prompt": "A visual of the rollout.",
            "source": "generated",
            "collector": "",
            "rules": [],
            "blocks": [
                {
                    "type": "html",
                    "title": "Rollout dashboard",
                    "kind": "html",
                    "prompt": "A dashboard of rollout by state.",
                    "allow_scripts": False,
                    "allow_api": True,
                    "min_height": 480,
                }
            ],
        },
        {
            "key": "diagrams",
            "heading": "Diagrams",
            "placeholder": "Flow and chart",
            "prompt": "A flow diagram and a chart.",
            "source": "generated",
            "collector": "",
            "rules": [],
            "blocks": [
                {"type": "mermaid", "title": "Flow", "prompt": "The rollout flow", "min_height": 300},
                {"type": "chart", "title": "Load", "prompt": "Load by stage", "min_height": 300},
            ],
        },
        {
            "key": "collected",
            "heading": "Collected",
            "placeholder": "Built by code",
            "prompt": "",
            "source": "collected",
            "collector": "open_items",
            "rules": [],
            "blocks": [],
        },
    ],
}


@pytest.mark.contract
class TestEveryFieldRoundTrip:
    """The acceptance test: every field the spec sets comes back identical."""

    @pytest.mark.django_db
    def test_ten_sections_round_trip_field_by_field(self, project, create_user):
        result = _template(create_user, project, "create_template", TEN_SECTION_SPEC)
        assert "error" not in result, result

        # Template-level fields.
        for field in ("name", "kind", "description", "rules", "icon", "is_default"):
            assert result[field] == TEN_SECTION_SPEC[field], field
        assert float(result["sort_order"]) == TEN_SECTION_SPEC["sort_order"]
        assert result["section_count"] == 10

        spec_sections = TEN_SECTION_SPEC["sections"]
        assert [section["heading"] for section in result["sections"]] == [
            section["heading"] for section in spec_sections
        ]

        # Section-level fields, field by field. ``blocks`` and ``rules`` are the
        # exact JSON the write stored; the rest are scalars returned as stored.
        for spec, stored in zip(spec_sections, result["sections"]):
            for field in ("heading", "key", "placeholder", "prompt", "source", "collector"):
                assert stored[field] == spec[field], (spec["heading"], field)
            assert stored["blocks"] == spec["blocks"], (spec["heading"], "blocks")
            assert stored["rules"] == spec["rules"], (spec["heading"], "rules")

        # The same, against the database rows (not just the write's report).
        created = ProjectTemplate.objects.get(pk=result["id"])
        assert created.description == TEN_SECTION_SPEC["description"]
        assert created.rules == TEN_SECTION_SPEC["rules"]
        assert created.is_default is True
        for spec, stored in zip(spec_sections, created.sections.order_by("order")):
            assert stored.heading == spec["heading"]
            assert stored.key == spec["key"]
            assert stored.prompt == spec["prompt"]
            assert stored.blocks == spec["blocks"]
            assert stored.rules == spec["rules"]
            assert stored.source == spec["source"]
            assert stored.collector == spec["collector"]

    @pytest.mark.django_db
    def test_the_report_names_every_section_it_created(self, project, create_user):
        result = _template(create_user, project, "create_template", TEN_SECTION_SPEC)
        assert "error" not in result, result
        # The write's result lists each section with its key and heading, so the
        # model can report what it made without guessing.
        assert len(result["sections"]) == 10
        for section in result["sections"]:
            section_keys = {
                "id",
                "key",
                "heading",
                "placeholder",
                "prompt",
                "blocks",
                "source",
                "collector",
                "rules",
                "order",
            }
            assert section_keys <= set(section.keys())


# ---------------------------------------------------------------------------
# Every accepted field is described, and the shipped starter round-trips
# ---------------------------------------------------------------------------

STARTER_PATH = "apps/web/components/project/templates/starters/module-design-document.json"


@pytest.mark.contract
class TestEveryFieldValidation:
    """The report's follow-up: nothing accepted is undocumented, nothing unknown is dropped."""

    @pytest.mark.django_db
    def test_every_accepted_field_name_is_in_the_tool_description(self):
        """The block/column/field/rule names the model is sent cover all it may set."""
        import re

        from plane.utils.copilot.tools.templates import SECTION_FIELDS
        from plane.utils import copilot_template_admin as admin

        text = (
            SECTION_FIELDS["blocks"]["description"] + "\n" + SECTION_FIELDS["rules"]["description"]
        ).lower()

        names = set()
        for fields in admin._BLOCK_FIELDS.values():
            names.update(fields)
        names.update(admin._COLUMN_FIELDS)
        names.update(admin._FIELD_FIELDS)
        names.update(admin.RULE_FIELDS)
        # The block ``type`` itself, and every collector, are named too.
        names.update(admin._FIELD_KINDS)
        names.add("type")

        for name in sorted(names):
            assert re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text), f'"{name}" is not described in the tool schema'

    @pytest.mark.django_db
    def test_the_shipped_starter_round_trips_field_by_field(self, project, create_user):
        import json

        from pathlib import Path

        # apps/api/plane/tests/contract/app/ -> repo root is six directories up.
        repo_root = Path(__file__).resolve().parents[6]
        with open(repo_root / STARTER_PATH) as handle:
            starter = json.load(handle)

        # The shipped starter still carries the old prose ``coverage`` field,
        # which was migrated into ``rules``; the export shape (what the tool
        # receives) leaves it out.
        spec = {key: starter[key] for key in ("name", "kind", "description", "rules", "icon") if key in starter}
        spec["sections"] = [
            {
                key: value
                for key, value in section.items()
                if key in ("key", "heading", "placeholder", "prompt", "blocks", "source", "collector", "rules")
            }
            for section in starter["sections"]
        ]

        result = _template(create_user, project, "create_template", spec)
        assert "error" not in result, result
        assert result["name"] == spec["name"]
        assert result["kind"] == spec["kind"]
        assert result["description"] == spec["description"]
        assert result["rules"] == spec["rules"]

        stored = ProjectTemplate.objects.get(pk=result["id"])
        assert stored.sections.count() == len(spec["sections"])
        for expected, section in zip(spec["sections"], stored.sections.order_by("order")):
            for field, value in expected.items():
                assert getattr(section, field) == value, (expected["heading"], field)

    @pytest.mark.django_db
    def test_a_ref_to_a_later_section_is_accepted(self, project, create_user):
        result = _template(
            create_user,
            project,
            "create_template",
            {
                "name": "Forward refs",
                "sections": [
                    {
                        "heading": "Links",
                        "blocks": [{"type": "table", "columns": [
                            {"key": "a", "label": "A", "ref": "later.name"}
                        ]}],
                    },
                    {"key": "later", "heading": "Later", "blocks": [{"type": "list"}]},
                ],
            },
        )
        assert "error" not in result, result
        section = ProjectTemplateSection.objects.get(template_id=result["id"], key="links")
        assert section.blocks[0]["columns"][0]["ref"] == "later.name"

    @pytest.mark.django_db
    def test_a_ref_to_a_missing_key_is_still_an_error(self, project, create_user):
        result = _template(
            create_user,
            project,
            "create_template",
            {
                "name": "Missing ref",
                "sections": [
                    {"heading": "Links", "blocks": [{"type": "table", "columns": [
                        {"key": "a", "label": "A", "ref": "ghost.name"}
                    ]}]},
                ],
            },
        )
        assert "names no section" in result["error"]
        assert not ProjectTemplate.objects.filter(name="Missing ref").exists()

    @pytest.mark.django_db
    def test_a_stray_tool_key_inside_create_sections_is_rejected(self, project, create_user):
        result = _template(
            create_user,
            project,
            "create_template",
            {
                "name": "Stray order",
                "sections": [{"heading": "Notes", "order": 0, "template_id": "x"}],
            },
        )
        assert "order" in result["error"]
        assert not ProjectTemplate.objects.filter(name="Stray order").exists()

    @pytest.mark.django_db
    def test_a_card_field_table_column_is_validated(self, project, create_user):
        result = _template(
            create_user,
            project,
            "create_template",
            {
                "name": "Bad field column",
                "sections": [
                    {
                        "heading": "Records",
                        "blocks": [
                            {
                                "type": "cards",
                                "fields": [
                                    {"key": "rows", "label": "Rows", "kind": "table",
                                     "columns": [{"key": "w", "label": "W", "widht": 3}]},
                                ],
                            }
                        ],
                    }
                ],
            },
        )
        # "widht" is not a column field; the typo is reported, not stored.
        assert "column has no field" in result["error"]
        assert "widht" in result["error"]
        assert not ProjectTemplate.objects.filter(name="Bad field column").exists()

    @pytest.mark.django_db
    def test_updating_a_section_with_order_names_the_reorder_tool(self, project, create_user, template):
        result = _template(
            create_user,
            project,
            "update_template_section",
            {"template_id": str(template.id), "section_id": "notes", "order": 3},
        )
        assert "reorder_template_sections" in result["error"]

    @pytest.mark.django_db
    def test_an_overlong_icon_is_rejected(self, project, create_user):
        result = _template(
            create_user,
            project,
            "create_template",
            {"name": "Long icon", "icon": "📐" * 256},
        )
        assert "icon is longer than 255" in result["error"]
        assert not ProjectTemplate.objects.filter(name="Long icon").exists()

    @pytest.mark.django_db
    def test_relations_self_must_be_text(self, project, create_user):
        result = _template(
            create_user,
            project,
            "create_template",
            {
                "name": "Bad relations self",
                "sections": [
                    {"heading": "Links", "blocks": [{"type": "relations", "self": True}]},
                ],
            },
        )
        assert "self must be text" in result["error"]
        assert not ProjectTemplate.objects.filter(name="Bad relations self").exists()

    @pytest.mark.django_db
    def test_a_block_title_must_be_text(self, project, create_user):
        result = _template(
            create_user,
            project,
            "create_template",
            {
                "name": "Bad title",
                "sections": [{"heading": "Notes", "blocks": [{"type": "prose", "title": {"a": 1}}]}],
            },
        )
        assert "title must be text" in result["error"]
        assert not ProjectTemplate.objects.filter(name="Bad title").exists()

    @pytest.mark.django_db
    def test_adding_a_section_may_ref_its_own_derived_key(self, project, create_user, template):
        """An added section can reference itself by the key its heading derives."""
        result = _template(
            create_user,
            project,
            "add_template_section",
            {
                "template_id": str(template.id),
                "heading": "Own",
                "blocks": [
                    {
                        "type": "table",
                        "columns": [
                            {"key": "n", "label": "N"},
                            {"key": "x", "label": "X", "ref": "own.n"},
                        ],
                    }
                ],
            },
        )
        assert "error" not in result, result

    @pytest.mark.django_db
    def test_two_sections_without_headings_name_the_missing_heading(self, project, create_user):
        result = _template(
            create_user,
            project,
            "create_template",
            {"name": "No headings", "sections": [{"prompt": "a"}, {"prompt": "b"}]},
        )
        assert "sections[0]:" in result["error"]
        assert "heading is required" in result["error"]
        assert not ProjectTemplate.objects.filter(name="No headings").exists()
