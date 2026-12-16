# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Regenerate one section from the stored source, and flag its dependants."""

import pytest
from django.urls import reverse
from rest_framework import status

from plane.db.models import Project, ProjectMember, ProjectTemplate, ProjectTemplateSection, TemplateGeneration
from plane.db.models.template_generation import JOB_DONE, STATUS_DONE
from plane.utils import template_generation as generation


@pytest.fixture
def run(workspace, create_user):
    project = Project.objects.create(name="Regen", identifier="REG", workspace=workspace)
    ProjectMember.objects.create(workspace=workspace, project=project, member=create_user, role=20, is_active=True)
    template = ProjectTemplate.objects.create(
        project=project, workspace=workspace, name="T", kind="task", rules="Use the source."
    )
    ProjectTemplateSection.objects.create(
        template=template, key="requests", heading="Requests", prompt="cards", blocks=[{"type": "cards"}], order=0
    )
    ProjectTemplateSection.objects.create(
        template=template,
        key="tests",
        heading="Tests",
        prompt="rows",
        blocks=[{"type": "table", "columns": [{"key": "request", "ref": "requests.id"}]}],
        order=1,
    )
    ProjectTemplateSection.objects.create(template=template, key="notes", heading="Notes", prompt="p", order=2)

    generation_row = TemplateGeneration.objects.create(
        project=project,
        workspace=workspace,
        template=template,
        source_text="THE ORIGINAL STORED SOURCE",
        status=JOB_DONE,
    )
    for order, section in enumerate(template.sections.all()):
        generation_row.section_runs.create(
            key=section.key, heading=section.heading, order=order, status=STATUS_DONE, data={"0": {"cards": []}}
        )
    return project, template, generation_row, create_user


def _regenerate_url(workspace, project, template, run, key):
    return reverse(
        "template-generation-section-regenerate",
        kwargs={
            "slug": workspace.slug,
            "project_id": str(project.id),
            "template_id": str(template.id),
            "generation_id": str(run.id),
            "key": key,
        },
    )


@pytest.mark.contract
class TestRegenerateSection:
    @pytest.mark.django_db
    def test_it_uses_the_stored_source(self, monkeypatch, session_client, workspace, run):
        project, template, generation_row, user = run
        session_client.force_authenticate(user=user)
        seen = {}

        def fake(provider, section, source, earlier=None):
            seen["source"] = source
            return {"data": {"0": {"cards": [{"title": "R1", "fields": []}]}}, "error": None, "attempts": 1}

        monkeypatch.setattr(generation, "generate_section", fake)
        monkeypatch.setattr("plane.app.views.template_generation.resolve_provider", lambda user, task=None: _provider())

        response = session_client.post(
            _regenerate_url(workspace, project, template, generation_row, "requests"), {}, format="json"
        )

        assert response.status_code == status.HTTP_200_OK, response.data
        # The saved source, not a re-paste.
        assert seen["source"] == "THE ORIGINAL STORED SOURCE"

    @pytest.mark.django_db
    def test_it_reports_the_sections_that_may_be_out_of_date(self, monkeypatch, session_client, workspace, run):
        project, template, generation_row, user = run
        session_client.force_authenticate(user=user)
        monkeypatch.setattr(
            generation,
            "generate_section",
            lambda provider, section, source, earlier=None: {
                "data": {"0": {"cards": []}},
                "error": None,
                "attempts": 1,
            },
        )
        monkeypatch.setattr("plane.app.views.template_generation.resolve_provider", lambda user, task=None: _provider())

        response = session_client.post(
            _regenerate_url(workspace, project, template, generation_row, "requests"), {}, format="json"
        )

        assert response.status_code == status.HTTP_200_OK
        assert response.data["may_be_out_of_date"] == [{"key": "tests", "heading": "Tests"}]

    @pytest.mark.django_db
    def test_a_section_with_no_dependants_says_so(self, monkeypatch, session_client, workspace, run):
        project, template, generation_row, user = run
        session_client.force_authenticate(user=user)
        monkeypatch.setattr(
            generation, "generate_free_text", lambda *a, **k: {"markdown": "Some notes.", "error": None}
        )
        monkeypatch.setattr("plane.app.views.template_generation.resolve_provider", lambda user, task=None: _provider())

        response = session_client.post(
            _regenerate_url(workspace, project, template, generation_row, "notes"), {}, format="json"
        )

        assert response.status_code == status.HTTP_200_OK
        assert response.data["dependants"] == []

    @pytest.mark.django_db
    def test_a_failed_regeneration_keeps_the_old_content(self, monkeypatch, session_client, workspace, run):
        project, template, generation_row, user = run
        session_client.force_authenticate(user=user)
        monkeypatch.setattr(
            generation,
            "generate_section",
            lambda provider, section, source, earlier=None: {"data": None, "error": ["bad"], "attempts": 3},
        )
        monkeypatch.setattr("plane.app.views.template_generation.resolve_provider", lambda user, task=None: _provider())

        before = generation_row.section_runs.get(key="requests").html
        response = session_client.post(
            _regenerate_url(workspace, project, template, generation_row, "requests"), {}, format="json"
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert generation_row.section_runs.get(key="requests").html == before

    @pytest.mark.django_db
    def test_unknown_section_is_a_404(self, monkeypatch, session_client, workspace, run):
        project, template, generation_row, user = run
        session_client.force_authenticate(user=user)
        monkeypatch.setattr(
            "plane.app.views.template_generation.resolve_provider", lambda user, task=None: _provider()
        )
        response = session_client.post(
            _regenerate_url(workspace, project, template, generation_row, "nope"), {}, format="json"
        )
        assert response.status_code == status.HTTP_404_NOT_FOUND


@pytest.mark.contract
class TestRegenerateDependants:
    @pytest.mark.django_db
    def test_it_regenerates_each_dependant_in_order(self, monkeypatch, session_client, workspace, run):
        project, template, generation_row, user = run
        session_client.force_authenticate(user=user)
        order = []

        def fake(provider, section, source, earlier=None):
            order.append(section["key"])
            return {"data": {"0": {"rows": []}}, "error": None, "attempts": 1}

        monkeypatch.setattr(generation, "generate_section", fake)
        monkeypatch.setattr("plane.app.views.template_generation.resolve_provider", lambda user, task=None: _provider())

        url = reverse(
            "template-generation-dependants-regenerate",
            kwargs={
                "slug": workspace.slug,
                "project_id": str(project.id),
                "template_id": str(template.id),
                "generation_id": str(generation_row.id),
                "key": "requests",
            },
        )
        response = session_client.post(url, {}, format="json")

        assert response.status_code == status.HTTP_200_OK, response.data
        assert order == ["tests"]
        assert [item["key"] for item in response.data["regenerated"]] == ["tests"]

    @pytest.mark.django_db
    def test_a_section_without_dependants_returns_an_empty_list(self, session_client, workspace, run):
        project, template, generation_row, user = run
        session_client.force_authenticate(user=user)
        url = reverse(
            "template-generation-dependants-regenerate",
            kwargs={
                "slug": workspace.slug,
                "project_id": str(project.id),
                "template_id": str(template.id),
                "generation_id": str(generation_row.id),
                "key": "notes",
            },
        )
        response = session_client.post(url, {}, format="json")
        assert response.status_code == status.HTTP_200_OK
        assert response.data["regenerated"] == []


def _provider():
    from plane.utils.ai_provider import ResolvedAIProvider

    return ResolvedAIProvider(
        base_url="http://localhost:9/v1", model="stub", api_key="k", label="Stub", source="user"
    )
