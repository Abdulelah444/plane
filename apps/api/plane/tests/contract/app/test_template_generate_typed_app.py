# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The generate endpoint must render typed blocks, not raw model Markdown.

Bug: on live, a "Module design document" work item showed tables as literal pipe
text and cards as loose bullets. Cause: ``ProjectTemplateGenerateEndpoint`` ran
the *old* per-section Markdown generator in parallel and never called the typed
block renderer, so a section that declared typed blocks was filled from whatever
Markdown the model happened to return.
"""

import pytest
from django.urls import reverse
from rest_framework import status

from plane.db.models import ProjectTemplate, ProjectTemplateSection
from plane.utils import template_generation
from plane.utils.ai_provider import ResolvedAIProvider


TEMPLATE_PAYLOAD = {
    "name": "Typed blocks",
    "kind": "task",
    "sections": [
        {
            "key": "needs_gives",
            "heading": "Needs and gives",
            "prompt": "One row per module.",
            "blocks": [
                {
                    "type": "table",
                    "columns": [
                        {"key": "from", "label": "From module"},
                        {"key": "what", "label": "What it needs"},
                    ],
                }
            ],
        },
        {
            "key": "requests",
            "heading": "Requests",
            "prompt": "One card per request.",
            "blocks": [
                {
                    "type": "cards",
                    "id_prefix": "R",
                    "title_label": "Name",
                    "fields": [
                        {"key": "who", "label": "Who may call", "kind": "text"},
                        {"key": "refused_when", "label": "Refused when", "kind": "list"},
                    ],
                }
            ],
        },
    ],
}


def _stub_provider(monkeypatch):
    """resolve_provider is imported inside the view; patch it at its module."""
    import plane.utils.ai_provider as module

    monkeypatch.setattr(module, "resolve_provider", lambda user, task=None: FAKE_PROVIDER)


@pytest.fixture
def typed_template(workspace, create_user):
    from plane.db.models import Project, ProjectMember

    project = Project.objects.create(name="Typed", identifier="TYP", workspace=workspace)
    ProjectMember.objects.create(workspace=workspace, project=project, member=create_user, role=20, is_active=True)
    template = ProjectTemplate.objects.create(
        project=project, workspace=workspace, name="Typed blocks", kind="task", rules="Use only the source."
    )
    for order, section in enumerate(TEMPLATE_PAYLOAD["sections"]):
        ProjectTemplateSection.objects.create(
            template=template,
            key=section["key"],
            heading=section["heading"],
            prompt=section["prompt"],
            blocks=section["blocks"],
            order=order,
        )
    return project, template


FAKE_PROVIDER = ResolvedAIProvider(
    base_url="http://localhost:9/v1",
    model="stub-model",
    api_key="stub",
    label="stub-model",
    source="user",
)


def _url(workspace, project, template):
    return reverse(
        "project-template-generate",
        kwargs={"slug": workspace.slug, "project_id": str(project.id), "template_id": str(template.id)},
    )


@pytest.mark.contract
class TestGenerateRendersTypedBlocks:
    @pytest.mark.django_db
    def test_table_section_is_a_real_table_not_pipe_text(
        self, monkeypatch, session_client, create_user, workspace, typed_template
    ):
        """The regression: a typed table reached the editor as `| a | b |` text."""
        project, template = typed_template
        session_client.force_authenticate(user=create_user)

        # The model answers a table section with Markdown pipes (what a weak local
        # model actually does), and a cards section with a JSON card.
        replies = {
            "needs_gives": '```json\n{"0": {"rows": [{"from": "Billing", "what": "invoices"}]}}\n```',
            "requests": '```json\n{"0": {"cards": [{"title": "Create invoice", "who": "Admin", '
            '"refused_when": ["no permission"]}]}}\n```',
        }

        class Completions:
            def create(self, **kwargs):
                messages = kwargs.get("messages") or []
                system = messages[0]["content"] if messages else ""
                content = "ok"
                for key, reply in replies.items():
                    # The system prompt names the section heading + its schema.
                    if template.sections.get(key=key).heading in system:
                        content = reply
                        break
                message = type("M", (), {"content": content})()
                choice = type("C", (), {"message": message})()
                return type("R", (), {"choices": [choice]})()

        fake_client = type(
            "Client", (), {"chat": type("Chat", (), {"completions": Completions()})()}
        )()
        monkeypatch.setattr(template_generation, "_client", lambda provider: fake_client)
        _stub_provider(monkeypatch)

        response = session_client.post(_url(workspace, project, template), {"source": "Tenancy source."}, format="json")

        assert response.status_code == status.HTTP_200_OK, response.data
        by_heading = {section["heading"]: section for section in response.data["sections"]}

        needs = by_heading["Needs and gives"]
        assert "<table>" in needs["html"], needs["html"]
        assert "<th>From module</th>" in needs["html"]
        assert "<td>Billing</td>" in needs["html"]
        assert "|" not in needs["html"]

        requests = by_heading["Requests"]
        # Cards render as an h3 with a code-assigned id + a field table, not bullets.
        assert "<h3 data-card-id=\"R1\">R1. Create invoice</h3>" in requests["html"], requests["html"]
        assert "<th>Who may call</th>" in requests["html"]
        assert "<li>no permission</li>" in requests["html"]

    @pytest.mark.django_db
    def test_free_text_section_still_accepts_markdown(
        self, monkeypatch, session_client, create_user, workspace, typed_template
    ):
        """A section with no typed blocks keeps the Markdown -> HTML path."""
        project, template = typed_template
        ProjectTemplateSection.objects.create(
            template=template, key="notes", heading="Notes", prompt="Say anything.", blocks=[], order=2
        )
        session_client.force_authenticate(user=create_user)

        class Completions:
            def create(self, **kwargs):
                messages = kwargs.get("messages") or []
                system = messages[0]["content"] if messages else ""
                content = "Just a sentence." if "Notes" in system else '```json\n{}\n```'
                message = type("M", (), {"content": content})()
                choice = type("C", (), {"message": message})()
                return type("R", (), {"choices": [choice]})()

        fake_client = type("Client", (), {"chat": type("Chat", (), {"completions": Completions()})()})()
        monkeypatch.setattr(template_generation, "_client", lambda provider: fake_client)
        _stub_provider(monkeypatch)
        _stub_provider(monkeypatch)

        response = session_client.post(_url(workspace, project, template), {"source": "Tenancy source."}, format="json")

        assert response.status_code == status.HTTP_200_OK, response.data
        by_heading = {section["heading"]: section for section in response.data["sections"]}
        assert "Just a sentence." in by_heading["Notes"]["html"]
