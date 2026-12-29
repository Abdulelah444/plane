# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Project document templates."""

import pytest
from django.urls import reverse
from rest_framework import status

from plane.db.models import ProjectTemplate, ProjectTemplateSection


@pytest.fixture
def template_project(workspace, create_user):
    from plane.db.models import Project, ProjectMember

    project = Project.objects.create(name="Ownit", identifier="TPL", workspace=workspace)
    ProjectMember.objects.create(workspace=workspace, project=project, member=create_user, role=20, is_active=True)
    return project


def _url(workspace, project):
    return reverse("project-templates", kwargs={"slug": workspace.slug, "project_id": str(project.id)})


TEMPLATE_PAYLOAD = {
    "name": "Bug report",
    "kind": "task",
    "is_default": True,
    "sections": [
        {"heading": "What happened", "prompt": "Describe the reproduction."},
        {"heading": "Expected", "prompt": "What should have happened."},
    ],
}


@pytest.mark.contract
class TestProjectTemplateEndpoint:
    @pytest.mark.django_db
    def test_create_and_list(self, session_client, create_user, workspace, template_project):
        session_client.force_authenticate(user=create_user)

        created = session_client.post(_url(workspace, template_project), TEMPLATE_PAYLOAD, format="json")

        assert created.status_code == status.HTTP_201_CREATED
        assert created.data["name"] == "Bug report"
        assert [s["heading"] for s in created.data["sections"]] == ["What happened", "Expected"]

        listing = session_client.get(_url(workspace, template_project))
        assert listing.status_code == status.HTTP_200_OK
        assert len(listing.data) == 1

    @pytest.mark.django_db
    def test_one_default_per_kind(self, session_client, create_user, workspace, template_project):
        session_client.force_authenticate(user=create_user)
        session_client.post(_url(workspace, template_project), TEMPLATE_PAYLOAD, format="json")

        second = session_client.post(
            _url(workspace, template_project),
            {**TEMPLATE_PAYLOAD, "name": "Feature request", "sections": [{"heading": "Why"}]},
            format="json",
        )

        assert second.status_code == status.HTTP_201_CREATED
        defaults = ProjectTemplate.objects.filter(project=template_project, kind="task", is_default=True)
        assert defaults.count() == 1
        assert defaults.first().name == "Feature request"

    @pytest.mark.django_db
    def test_duplicate_heading_rejected(self, session_client, create_user, workspace, template_project):
        session_client.force_authenticate(user=create_user)

        response = session_client.post(
            _url(workspace, template_project),
            {**TEMPLATE_PAYLOAD, "sections": [{"heading": "Same"}, {"heading": "Same"}]},
            format="json",
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST

    @pytest.mark.django_db
    def test_update_replaces_sections(self, session_client, create_user, workspace, template_project):
        session_client.force_authenticate(user=create_user)
        created = session_client.post(_url(workspace, template_project), TEMPLATE_PAYLOAD, format="json").data

        url = reverse(
            "project-template",
            kwargs={"slug": workspace.slug, "project_id": str(template_project.id), "template_id": created["id"]},
        )
        response = session_client.patch(url, {"sections": [{"heading": "Only one"}]}, format="json")

        assert response.status_code == status.HTTP_200_OK
        assert len(response.data["sections"]) == 1
        assert ProjectTemplateSection.objects.filter(template_id=created["id"]).count() == 1

    @pytest.mark.django_db
    def test_duplicate_makes_copy(self, session_client, create_user, workspace, template_project):
        session_client.force_authenticate(user=create_user)
        created = session_client.post(_url(workspace, template_project), TEMPLATE_PAYLOAD, format="json").data

        url = reverse(
            "project-template-duplicate",
            kwargs={"slug": workspace.slug, "project_id": str(template_project.id), "template_id": created["id"]},
        )
        response = session_client.post(url, {}, format="json")

        assert response.status_code == status.HTTP_201_CREATED
        assert response.data["name"] == "Bug report (copy)"
        assert response.data["is_default"] is False
        assert len(response.data["sections"]) == 2

    @pytest.mark.django_db
    def test_duplicate_copies_blocks_rules_and_description(
        self, session_client, create_user, workspace, template_project
    ):
        session_client.force_authenticate(user=create_user)
        payload = {
            "name": "Design",
            "kind": "task",
            "description": "The ten-part plan.",
            "rules": "Never invent a decision.",
            "sections": [
                {
                    "key": "what",
                    "heading": "What it is",
                    "prompt": "Three lines.",
                    "blocks": [{"type": "table", "columns": [{"key": "job", "label": "Job"}]}],
                    "rules": [{"id": "r1", "kind": "has_at_least_one", "from": "what", "to": "what"}],
                }
            ],
        }
        created = session_client.post(_url(workspace, template_project), payload, format="json").data

        url = reverse(
            "project-template-duplicate",
            kwargs={"slug": workspace.slug, "project_id": str(template_project.id), "template_id": created["id"]},
        )
        response = session_client.post(url, {}, format="json")

        assert response.status_code == status.HTTP_201_CREATED
        copy = ProjectTemplate.objects.get(pk=response.data["id"])
        assert copy.description == "The ten-part plan."
        assert copy.rules == "Never invent a decision."
        section = copy.sections.get(key="what")
        assert section.blocks == [{"type": "table", "columns": [{"key": "job", "label": "Job"}]}]
        assert section.rules == [{"id": "r1", "kind": "has_at_least_one", "from": "what", "to": "what"}]

    @pytest.mark.django_db
    def test_duplicate_twice_gets_a_free_name(self, session_client, create_user, workspace, template_project):
        session_client.force_authenticate(user=create_user)
        created = session_client.post(_url(workspace, template_project), TEMPLATE_PAYLOAD, format="json").data

        url = reverse(
            "project-template-duplicate",
            kwargs={"slug": workspace.slug, "project_id": str(template_project.id), "template_id": created["id"]},
        )
        first = session_client.post(url, {}, format="json")
        second = session_client.post(url, {}, format="json")

        assert first.status_code == status.HTTP_201_CREATED
        assert second.status_code == status.HTTP_201_CREATED
        assert first.data["name"] == "Bug report (copy)"
        assert second.data["name"] == "Bug report (copy 2)"

    @pytest.mark.django_db
    def test_delete_soft(self, session_client, create_user, workspace, template_project):
        session_client.force_authenticate(user=create_user)
        created = session_client.post(_url(workspace, template_project), TEMPLATE_PAYLOAD, format="json").data

        url = reverse(
            "project-template",
            kwargs={"slug": workspace.slug, "project_id": str(template_project.id), "template_id": created["id"]},
        )
        response = session_client.delete(url)

        assert response.status_code == status.HTTP_204_NO_CONTENT
        assert ProjectTemplate.objects.filter(pk=created["id"]).exists() is False
        assert ProjectTemplate.all_objects.filter(pk=created["id"]).exists()

    @pytest.mark.django_db
    def test_guest_cannot_create(self, session_client, create_user, workspace, template_project):
        from plane.db.models import ProjectMember, User

        guest = User.objects.create(email="tpl-guest@example.com", username="tplguest")
        ProjectMember.objects.create(
            workspace=workspace, project=template_project, member=guest, role=5, is_active=True
        )

        session_client.force_authenticate(user=guest)
        response = session_client.post(_url(workspace, template_project), TEMPLATE_PAYLOAD, format="json")

        assert response.status_code == status.HTTP_403_FORBIDDEN


@pytest.mark.contract
class TestProjectTemplateFields:
    @pytest.mark.django_db
    def test_create_backfills_key_and_persists_blocks(self, session_client, create_user, workspace, template_project):
        session_client.force_authenticate(user=create_user)

        payload = {
            "name": "Design",
            "kind": "task",
            "rules": "Never invent a decision.",
            "description": "The ten-part plan.",
            "sections": [
                {
                    "heading": "What it is",
                    "placeholder": "Three lines.",
                    "prompt": "Line 1, 2, 3.",
                    "blocks": [{"type": "prose", "exact_lines": 3}],
                }
            ],
        }

        created = session_client.post(_url(workspace, template_project), payload, format="json")

        assert created.status_code == status.HTTP_201_CREATED
        template = ProjectTemplate.objects.get(pk=created.data["id"])
        assert template.rules == "Never invent a decision."
        assert template.description == "The ten-part plan."
        section = template.sections.first()
        assert section.key == "what-it-is"
        assert section.blocks == [{"type": "prose", "exact_lines": 3}]

    @pytest.mark.django_db
    def test_duplicate_section_key_is_rejected(self, session_client, create_user, workspace, template_project):
        session_client.force_authenticate(user=create_user)

        response = session_client.post(
            _url(workspace, template_project),
            {
                "name": "Dup",
                "kind": "task",
                "sections": [
                    {"key": "same", "heading": "A"},
                    {"key": "same", "heading": "B"},
                ],
            },
            format="json",
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST

    @pytest.mark.django_db
    def test_duplicate_column_key_is_rejected(self, session_client, create_user, workspace, template_project):
        session_client.force_authenticate(user=create_user)

        response = session_client.post(
            _url(workspace, template_project),
            {
                "name": "DupCol",
                "kind": "task",
                "sections": [
                    {
                        "heading": "A",
                        "blocks": [
                            {
                                "type": "table",
                                "columns": [{"key": "b", "label": "1"}, {"key": "b", "label": "2"}],
                            }
                        ],
                    }
                ],
            },
            format="json",
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert "used twice" in str(response.data)

    @pytest.mark.django_db
    def test_blank_column_key_is_rejected(self, session_client, create_user, workspace, template_project):
        session_client.force_authenticate(user=create_user)

        response = session_client.post(
            _url(workspace, template_project),
            {
                "name": "BlankCol",
                "kind": "task",
                "sections": [
                    {
                        "heading": "A",
                        "blocks": [{"type": "table", "columns": [{"key": "", "label": "Owner"}]}],
                    }
                ],
            },
            format="json",
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert "needs a key" in str(response.data)


@pytest.mark.contract
class TestSeedTemplateImport:
    @pytest.mark.django_db
    def test_seed_template_imports_with_all_sections(self, create_user, workspace, template_project):
        import json
        from pathlib import Path

        from plane.app.serializers import ProjectTemplateSerializer

        seed_path = Path(__file__).resolve().parents[6] / "templates" / "module-design-document.json"
        payload = json.loads(seed_path.read_text())

        serializer = ProjectTemplateSerializer(data=payload, context={"project": template_project})
        assert serializer.is_valid(), serializer.errors
        template = serializer.save()

        sections = list(template.sections.order_by("order"))
        # 11 sections: the checks strip at the top, then the ten parts.
        assert len(sections) == 11
        keys = [s.key for s in sections]
        expected = [
            "checks",
            "what",
            "not",
            "needs_gives",
            "requests",
            "records",
            "services",
            "tests",
            "tasks",
            "done",
            "open",
        ]
        assert keys == expected

        tests_section = template.sections.get(key="tests")
        assert tests_section.coverage and "each request has a tests row" in tests_section.coverage[1]

        tasks_section = template.sections.get(key="tasks")
        assert tasks_section.blocks[0]["row_id_prefix"] == "T"

        open_section = template.sections.get(key="open")
        assert open_section.source == "collected"
        assert open_section.collector == "open_items"

    @pytest.mark.django_db
    def test_import_rejects_missing_type(self, create_user, workspace, template_project):
        from plane.app.serializers import ProjectTemplateSerializer

        payload = {
            "name": "Bad",
            "kind": "task",
            "sections": [{"key": "a", "heading": "A", "blocks": [{"no_type": True}]}],
        }
        serializer = ProjectTemplateSerializer(data=payload, context={"project": template_project})
        assert not serializer.is_valid()
        assert "sections" in serializer.errors


@pytest.mark.contract
class TestDuplicateTemplateName:
    @pytest.mark.django_db
    def test_a_duplicate_live_name_is_a_readable_400(self, session_client, create_user, workspace, template_project):
        session_client.force_authenticate(user=create_user)
        payload = {"name": "Design", "kind": "task", "sections": [{"heading": "A"}]}

        first = session_client.post(_url(workspace, template_project), payload, format="json")
        assert first.status_code == status.HTTP_201_CREATED

        second = session_client.post(_url(workspace, template_project), payload, format="json")

        # Not the opaque "The payload is not valid" from an IntegrityError.
        assert second.status_code == status.HTTP_400_BAD_REQUEST
        assert "already exists" in str(second.data)

    @pytest.mark.django_db
    def test_the_same_name_may_reuse_a_deleted_template(
        self, session_client, create_user, workspace, template_project
    ):
        session_client.force_authenticate(user=create_user)
        payload = {"name": "Reuse", "kind": "task", "sections": [{"heading": "A"}]}

        first = session_client.post(_url(workspace, template_project), payload, format="json")
        created_id = first.data["id"]
        session_client.delete(f"{_url(workspace, template_project)}{created_id}/")

        again = session_client.post(_url(workspace, template_project), payload, format="json")
        assert again.status_code == status.HTTP_201_CREATED
