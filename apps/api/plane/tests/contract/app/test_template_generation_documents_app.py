# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""A generated document too large to inline is stored where it has to live.

The template's html block follows the same rule as every other visual writer
(see :mod:`plane.utils.copilot.document_storage`): a small document stays in the
section's data, a large one is written to the Vault and the data holds a
reference. The stored data is what the (future) placement step reads, so a large
document that stayed as source would bloat every write that carries the section.
"""

import pytest

from plane.db.models import Project, ProjectMember, ProjectTemplate, ProjectTemplateSection, ProjectVaultFile
from plane.utils import template_generation_job as job
from plane.utils.ai_provider import ResolvedAIProvider
from plane.utils.copilot import document_storage
from plane.utils.copilot.base import acting_as

PROVIDER = ResolvedAIProvider(base_url="http://localhost:9/v1", model="stub", api_key="k", label="Stub", source="user")


def _document(kilobytes: int) -> str:
    body = "".join(f'<section id="p{i}"><h2>Page {i}</h2><p>{"x" * 1000}</p></section>' for i in range(kilobytes))
    return f"<!doctype html><html><body>{body}<script>var n = 1;</script></body></html>"


@pytest.fixture
def template(workspace, create_user):
    project = Project.objects.create(name="Docs", identifier="DOCS", workspace=workspace)
    ProjectMember.objects.create(workspace=workspace, project=project, member=create_user, role=20, is_active=True)
    tpl = ProjectTemplate.objects.create(project=project, workspace=workspace, name="T", kind="task", rules="r")
    ProjectTemplateSection.objects.create(
        template=tpl,
        key="flow",
        heading="Flow",
        prompt="p",
        blocks=[{"type": "html", "title": "Signup flow"}],
        order=0,
    )
    return project, tpl


def _run(monkeypatch, tpl, document: str, author):
    monkeypatch.setattr(
        job,
        "generate_section",
        lambda provider, section, source, earlier=None: {
            "data": {"0": {"html": document}},
            "error": None,
            "attempts": 1,
        },
    )
    # Storage is not reachable in tests: the key is kept, the bytes are not written.
    monkeypatch.setattr(
        "django.core.files.storage.FileSystemStorage.save",
        lambda self, name, content, max_length=None: name,
    )
    generation = job.TemplateGeneration.objects.create(
        project=tpl.project,
        workspace=tpl.workspace,
        template=tpl,
        source_text="A source.",
        status="running",
    )
    job.prepare_sections(generation)
    # The run happens in the background while the request that started it is still
    # the acting user; that is the person a generated document is stored as.
    with acting_as(author):
        job.run_generation(str(generation.pk), PROVIDER, manage_connections=False)
    generation.refresh_from_db()
    return generation.section_runs.get(key="flow")


@pytest.mark.contract
class TestGeneratedDocuments:
    @pytest.mark.django_db
    def test_a_small_document_stays_in_the_section_data(self, monkeypatch, template, create_user):
        _project, tpl = template
        row = _run(monkeypatch, tpl, "<!doctype html><p>tiny</p>", create_user)

        assert row.data["0"]["html"] == "<!doctype html><p>tiny</p>"
        assert "ref" not in row.data["0"]
        assert ProjectVaultFile.objects.filter(project=tpl.project).count() == 0

    @pytest.mark.django_db
    def test_a_large_document_is_stored_in_the_vault_and_referenced(self, monkeypatch, template, create_user):
        _project, tpl = template
        row = _run(monkeypatch, tpl, _document(70), create_user)

        stored = row.data["0"]
        assert "html" not in stored
        file_id = document_storage.parse_ref(stored["ref"])
        assert file_id is not None
        file = ProjectVaultFile.objects.get(id=file_id)
        assert file.name == "Signup flow.html"

    @pytest.mark.django_db
    def test_the_section_html_never_contains_the_document(self, monkeypatch, template, create_user):
        _project, tpl = template
        row = _run(monkeypatch, tpl, _document(70), create_user)

        assert "Page 0" not in row.html
        assert "script" not in row.html
        # The reader-facing fallback is the block's title.
        assert "Signup flow" in row.html

    def test_a_document_with_nothing_to_store_fails_the_section_honestly(
        self, monkeypatch, template, create_user
    ):
        _project, tpl = template
        monkeypatch.setattr(
            "plane.utils.copilot_vault.vault_save_file",
            lambda *args, **kwargs: {"error": "The file could not be written to storage."},
        )
        row = _run(monkeypatch, tpl, _document(70), create_user)

        assert row.status == "failed"
        assert "Vault" in row.error
        assert "could not be saved" in row.error
        assert row.data is None
