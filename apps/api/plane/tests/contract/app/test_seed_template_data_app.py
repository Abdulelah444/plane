# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The shipped template keeps its typed blocks when it is seeded.

The live bug had two halves: the generate endpoint ignored the typed renderer,
and the local seed created the template with headings only (no blocks, no
prompt, no placeholder). With no blocks every section counted as "free text",
so the model's JSON was stored as prose and tables stayed pipes. This pins the
seed's data so a heading-only seed cannot come back.
"""

import json
from pathlib import Path

import pytest
from django.core.management import call_command

from plane.db.models import ProjectTemplate, ProjectTemplateSection

def _seed_path() -> Path:
    """Walk up from this file to the repository root, then to templates/."""
    for parent in Path(__file__).resolve().parents:
        candidate = parent / "templates" / "module-design-document.json"
        if candidate.exists():
            return candidate
    return Path("templates/module-design-document.json")


SEED_TEMPLATE = _seed_path()


@pytest.mark.unit
class TestShippedTemplateFile:
    def test_file_exists(self):
        assert SEED_TEMPLATE.exists(), SEED_TEMPLATE

    def test_every_generated_section_declares_a_prompt(self):
        payload = json.loads(SEED_TEMPLATE.read_text(encoding="utf-8"))
        for section in payload["sections"]:
            if section.get("source") == "collected":
                continue
            assert section.get("prompt"), f"{section['key']} has no prompt"

    def test_the_typed_sections_declare_blocks(self):
        payload = json.loads(SEED_TEMPLATE.read_text(encoding="utf-8"))
        by_key = {section["key"]: section for section in payload["sections"]}

        assert by_key["not"]["blocks"][0]["type"] == "table"
        assert by_key["needs_gives"]["blocks"][0]["type"] == "table"
        assert by_key["requests"]["blocks"][0]["type"] == "cards"
        assert by_key["records"]["blocks"][0]["type"] == "cards"
        assert by_key["tests"]["blocks"][0]["type"] == "table"
        assert by_key["tasks"]["blocks"][0]["type"] == "table"
        assert by_key["done"]["blocks"][0]["type"] == "checklist"
        # Only "What it is" is free text (prose paragraphs).
        assert by_key["what"]["blocks"][0]["type"] == "prose"

    def test_every_section_has_a_placeholder(self):
        payload = json.loads(SEED_TEMPLATE.read_text(encoding="utf-8"))
        for section in payload["sections"]:
            assert section.get("placeholder"), f"{section['key']} has no placeholder"
            assert len(section["placeholder"]) <= 140


@pytest.mark.contract
class TestImportTemplateCommand:
    @pytest.mark.django_db
    def test_import_copies_blocks_and_prompts(self, workspace, create_user):
        from plane.db.models import Project, ProjectMember

        project = Project.objects.create(name="Seed", identifier="SED", workspace=workspace)
        ProjectMember.objects.create(workspace=workspace, project=project, member=create_user, role=20, is_active=True)

        call_command("import_template", project=str(project.id), file=str(SEED_TEMPLATE))

        template = ProjectTemplate.objects.get(project=project, deleted_at__isnull=True)
        # 11 sections: the checks strip, nine generated parts, and open questions.
        assert template.sections.count() == 11
        typed = [section for section in template.sections.all() if section.blocks]
        assert len(typed) == 11, "every seeded section must keep its typed blocks"
        assert template.sections.first().key == "checks", "a checks strip sits at the top"
        assert template.sections.get(key="requests").blocks[0]["type"] == "cards"
        assert template.sections.get(key="open").source == "collected"

    @pytest.mark.django_db
    def test_replace_removes_the_previous_template_of_that_name(self, workspace, create_user):
        from plane.db.models import Project, ProjectMember

        project = Project.objects.create(name="Seed2", identifier="SE2", workspace=workspace)
        ProjectMember.objects.create(workspace=workspace, project=project, member=create_user, role=20, is_active=True)

        # A heading-only template, as the old seed produced.
        old = ProjectTemplate.objects.create(
            project=project, workspace=workspace, name="Module design document", kind="task"
        )
        ProjectTemplateSection.objects.create(template=old, key="what", heading="What it is")

        call_command("import_template", project=str(project.id), file=str(SEED_TEMPLATE), replace=True)

        live = ProjectTemplate.objects.filter(project=project, deleted_at__isnull=True)
        assert live.count() == 1
        assert live.first().sections.get(key="requests").blocks


@pytest.mark.unit
class TestShippedRules:
    def test_the_shipped_template_carries_structured_rules(self):
        import json

        payload = json.loads(SEED_TEMPLATE.read_text(encoding="utf-8"))
        by_key = {section["key"]: section for section in payload["sections"]}

        # The three sentences are now real rules.
        assert [rule["kind"] for rule in by_key["tests"]["rules"]] == ["covered_by", "has_at_least_one"]
        assert by_key["tasks"]["rules"][0]["kind"] == "appears_exactly_once"
        for section in (by_key["tests"], by_key["tasks"]):
            for rule in section["rules"]:
                assert rule.get("label"), "each rule keeps its English label"
                assert rule["kind"] != "unknown", "no shipped rule is left untranslated"


@pytest.mark.contract
class TestRulesPersist:
    @pytest.mark.django_db
    def test_imported_rules_are_saved(self, workspace, create_user):
        from django.core.management import call_command

        from plane.db.models import Project, ProjectMember, ProjectTemplate

        project = Project.objects.create(name="Rules", identifier="RUL", workspace=workspace)
        ProjectMember.objects.create(workspace=workspace, project=project, member=create_user, role=20, is_active=True)

        call_command("import_template", project=str(project.id), file=str(SEED_TEMPLATE))

        template = ProjectTemplate.objects.get(project=project, deleted_at__isnull=True)
        tests = template.sections.get(key="tests")
        assert [rule["kind"] for rule in tests.rules] == ["covered_by", "has_at_least_one"]
        assert tests.rules[0]["kind_value"] == "refused"
