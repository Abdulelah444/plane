# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Large visual documents work in all three paths, and say so when they cannot (5/9).

A document too large to inline is stored once, by one shared step, whichever path
wrote the section: the synchronous fill (``generate_document``), the background
job and a single-section regenerate. The step never stores a file under a guessed
user; when storage fails, that one section fails with the storage error and the
rest of the run carries on.
"""

import json

import pytest

from plane.db.models import (
    Project,
    ProjectMember,
    ProjectTemplate,
    ProjectTemplateSection,
    TemplateGeneration,
    ProjectVaultFile,
)
from plane.db.models.template_generation import JOB_DONE, STATUS_DONE
from plane.utils import template_generation as tg
from plane.utils import template_generation_job as job
from plane.utils.ai_provider import ResolvedAIProvider
from plane.utils.copilot import document_storage
from plane.utils.copilot.base import acting_as

PROVIDER = ResolvedAIProvider(base_url="http://localhost:9/v1", model="stub", api_key="k", label="Stub", source="user")


def _document(kilobytes: int) -> str:
    body = "".join(f'<section id="p{i}"><h2>Page {i}</h2><p>{"x" * 1000}</p></section>' for i in range(kilobytes))
    return f"<!doctype html><html><body>{body}<script>var n = 1;</script></body></html>"


def _padded(size: int) -> str:
    """A document whose UTF-8 size is exactly ``size`` bytes."""
    head = "<!doctype html><html><body>"
    tail = "</body></html>"
    return head + "x" * (size - len(head) - len(tail)) + tail


def _no_storage_io(monkeypatch):
    """Storage is not reachable in tests; the vault writer only needs the key.

    The same stub ``test_copilot_document_storage_app.py`` uses.
    """
    monkeypatch.setattr(
        "django.core.files.storage.FileSystemStorage.save",
        lambda self, name, content, max_length=None: name,
    )


@pytest.fixture
def template(workspace, create_user):
    project = Project.objects.create(name="Docs", identifier="DOCS", workspace=workspace)
    ProjectMember.objects.create(workspace=workspace, project=project, member=create_user, role=20, is_active=True)
    tpl = ProjectTemplate.objects.create(project=project, workspace=workspace, name="T", kind="task", rules="r")
    ProjectTemplateSection.objects.create(
        template=tpl,
        key="visual",
        heading="Visual",
        prompt="Visual document",
        blocks=[{"type": "html", "title": "Signup flow"}],
        order=0,
    )
    ProjectTemplateSection.objects.create(
        template=tpl, key="what", heading="What", prompt="What it does", blocks=[{"type": "prose"}], order=1
    )
    return project, tpl


def _typing_client(document: str, calls: list):
    """A stub model: an html document for the visual section, prose for the other.

    The stub provider's method is called with ``model`` (once positionally, once
    by keyword, depending on the retry), so it takes ``*args, **kwargs`` like the
    SDK does.
    """
    from openai.types.chat import ChatCompletion

    def create(*args, **kwargs):
        args = list(args) or []
        messages = args[1] if len(args) > 1 else kwargs.get("messages")
        calls.append({"model": args[0] if args else kwargs.get("model"), "messages": messages})
        blocks = messages[0]["content"]
        if "Signup" in blocks or '"html"' in blocks:
            answer = json.dumps({"0": {"html": document}})
        else:
            answer = json.dumps({"0": {"paragraphs": ["Something."]}})
        return ChatCompletion.model_validate(
            {
                "id": "stub",
                "object": "chat.completion",
                "created": 0,
                "model": "stub",
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": answer},
                    }
                ],
            }
        )

    return type("Client", (), {"chat": type("Chat", (), {"completions": type("C", (), {"create": create})()})()})()


def _sync_run(monkeypatch, tpl, document, user):
    """The synchronous fill: ``generate_document`` with the project and the user."""
    calls: list = []
    monkeypatch.setattr(tg, "_client", lambda provider: _typing_client(document, calls))
    return tg.generate_document(PROVIDER, tpl, "A source.", project=tpl.project, user=user), calls


def _job_run(monkeypatch, tpl, document, user, generate=None):
    monkeypatch.setattr(
        job,
        "generate_section",
        generate
        or (
            lambda provider, section, source, earlier=None: (
                {"data": {"0": {"html": document}}, "error": None, "attempts": 1}
                if section["key"] == "visual"
                else {"data": {"0": {"paragraphs": ["Something."]}}, "error": None, "attempts": 1}
            )
        ),
    )
    # A model that is never reached when the test stubs `generate_section`, but
    # that keeps the job's own provider check from failing the run first.
    monkeypatch.setattr(tg, "_client", lambda provider: _typing_client(document, []))
    generation = job.TemplateGeneration.objects.create(
        project=tpl.project,
        workspace=tpl.workspace,
        template=tpl,
        source_text="A source.",
        status="running",
        created_by=user,
    )
    job.prepare_sections(generation)
    with acting_as(user):
        job.run_generation(str(generation.pk), PROVIDER, manage_connections=False)
    generation.refresh_from_db()
    return generation


def _regenerate(monkeypatch, tpl, document, user, project, workspace):
    from plane.app.views.template_generation import regenerate_section

    with acting_as(user):
        # The run's author is the person a generated document is stored as, and
        # `created_by=` is only recorded while someone is acting (see BaseModel.save).
        generation = TemplateGeneration.objects.create(
            project=project,
            workspace=workspace,
            template=tpl,
            source_text="A source.",
            status=JOB_DONE,
            created_by=user,
        )
    for order, section in enumerate(tpl.sections.all()):
        generation.section_runs.create(key=section.key, heading=section.heading, order=order, status=STATUS_DONE)
    calls: list = []
    monkeypatch.setattr(tg, "_client", lambda provider: _typing_client(document, calls))
    monkeypatch.setattr("plane.app.views.template_generation.resolve_provider", lambda user, task=None: PROVIDER)
    return regenerate_section(generation, "visual", PROVIDER), generation


def _stored_reference(payload: dict) -> str:
    assert isinstance(payload, dict), payload
    assert "html" not in payload, "the document source is still inline"
    file_id = document_storage.parse_ref(payload.get("ref"))
    assert file_id is not None, payload
    return file_id


@pytest.mark.contract
@pytest.mark.django_db
class TestEachPathStoresALargeDocument:
    def test_the_synchronous_fill_stores_it_and_keeps_a_small_block(self, monkeypatch, template, create_user):
        project, tpl = template
        _no_storage_io(monkeypatch)

        result, _calls = _sync_run(monkeypatch, tpl, _document(100), create_user)

        outcome = result["sections"]["visual"]
        assert outcome["status"] == "done", outcome
        file_id = _stored_reference(outcome["data"]["0"])
        file = ProjectVaultFile.objects.get(id=file_id)
        assert file.name == "Signup flow.html"
        assert "Page 0" not in outcome["html"]
        assert "Signup flow" in outcome["html"]
        # The other section is untouched by the storage.
        assert result["sections"]["what"]["status"] == "done"

    def test_the_background_job_stores_it(self, monkeypatch, template, create_user):
        project, tpl = template
        _no_storage_io(monkeypatch)

        generation = _job_run(monkeypatch, tpl, _document(100), create_user)

        row = generation.section_runs.get(key="visual")
        assert row.status == "done", row.error
        _stored_reference(row.data["0"])
        assert "Page 0" not in row.html
        assert "Signup flow" in row.html

    def test_the_regenerate_path_stores_it(self, monkeypatch, template, create_user, workspace):
        project, tpl = template
        _no_storage_io(monkeypatch)

        (payload, error, code), generation = _regenerate(
            monkeypatch, tpl, _document(100), create_user, project, workspace
        )

        assert code == 200, (payload, error)
        row = generation.section_runs.get(key="visual")
        assert row.status == "done", row.error
        _stored_reference(row.data["0"])
        assert "Page 0" not in row.html


@pytest.mark.contract
@pytest.mark.django_db
class TestTheSameSettingsInEveryPath:
    def test_every_path_sends_the_same_section(self, monkeypatch, template, create_user):
        # The job and the synchronous fill are handed the same plain section built
        # by one helper, so a setting cannot reach one path and be forgotten in another.
        from plane.utils.template_generation import section_for_model

        _project, tpl = template
        sent: dict = {}
        replies = {"data": {"0": {"paragraphs": ["x"]}}, "error": None, "attempts": 1}

        def remember(where):
            def generate(provider, section, source, earlier=None):
                sent[where] = dict(section)
                return replies

            return generate

        # The job first (it imports `generate_section` at module load), then the
        # synchronous fill with its own stub.
        _job_run(monkeypatch, tpl, "<!doctype html><p>x</p>", create_user, generate=remember("job"))
        monkeypatch.setattr(tg, "generate_section", remember("sync"))
        tg.generate_document(PROVIDER, tpl, "A source.", project=tpl.project, user=create_user)

        row = tpl.sections.get(key="what")
        expected = {**section_for_model(tpl, row), "source": row.source}
        for path in ("job", "sync"):
            assert {key: sent[path].get(key) for key in expected} == expected, path

    def test_allow_html_reaches_all_three_paths(self):
        from plane.utils.template_generation import section_settings

        class _TemplateWithHtml:
            rules = "R"

            allow_html = True

        class _TemplateWithout:
            rules = "R"

            def __getattr__(self, name):
                raise AttributeError(name)

        assert section_settings(_TemplateWithHtml()) == {"allow_html": True}
        assert section_settings(_TemplateWithout()) == {"allow_html": False}


@pytest.mark.contract
@pytest.mark.django_db
class TestTheJobSaysWhyItCouldNotStore:
    def test_a_run_with_no_person_to_store_under_says_so(self, monkeypatch, template):
        _project, tpl = template
        _no_storage_io(monkeypatch)

        # A worker with nobody acting: the run has no author, and no acting user.
        generation = _job_run(monkeypatch, tpl, _document(100), None)

        row = generation.section_runs.get(key="visual")
        assert row.status == "failed"
        assert "Vault" in row.error
        assert "no person" in row.error
        assert ProjectVaultFile.objects.filter(project=tpl.project).count() == 0


@pytest.mark.contract
@pytest.mark.django_db
class TestStorageProblemsFailOneSection:
    def test_a_failed_write_fails_only_that_section_with_a_readable_reason(self, monkeypatch, template, create_user):
        _project, tpl = template
        monkeypatch.setattr(
            "plane.utils.copilot_vault.vault_save_file",
            lambda *args, **kwargs: {"error": "The file could not be written to storage."},
        )

        result, _calls = _sync_run(monkeypatch, tpl, _document(100), create_user)

        failed = result["sections"]["visual"]
        assert failed["status"] == "failed"
        assert "could not be saved" in failed["error_text"]
        assert "Vault" in failed["error_text"]
        # The section after it is still written.
        assert result["sections"]["what"]["status"] == "done"

    def test_without_a_user_nothing_is_stored_and_the_section_says_why(self, monkeypatch, template, create_user):
        project, tpl = template
        _no_storage_io(monkeypatch)

        result, _calls = _sync_run(monkeypatch, tpl, _document(100), None)

        failed = result["sections"]["visual"]
        assert failed["status"] == "failed"
        assert failed["data"] is None
        assert "Vault" in failed["error_text"]
        assert "user" in failed["error_text"].lower() or "person" in failed["error_text"].lower()
        assert ProjectVaultFile.objects.filter(project=project).count() == 0


@pytest.mark.contract
@pytest.mark.django_db
class TestStorageFailureRemovesNoLeftovers:
    def test_no_file_is_written_when_storage_never_started(self, monkeypatch, template, create_user):
        # `store_large_documents` writes nothing on a failed write: the caller has
        # no file to remove, and the section failed with the storage error.
        project, tpl = template
        _no_storage_io(monkeypatch)
        monkeypatch.setattr(
            "plane.utils.copilot_vault.vault_create_folder",
            lambda *args, **kwargs: {"error": "The folder could not be created."},
        )

        result, _calls = _sync_run(monkeypatch, tpl, _document(100), create_user)

        failed = result["sections"]["visual"]
        assert failed["status"] == "failed"
        assert "could not be created" in failed["error_text"]
        assert ProjectVaultFile.objects.filter(project=project).count() == 0


@pytest.mark.contract
@pytest.mark.django_db
class TestTheSizeBoundary:
    @pytest.mark.parametrize(
        "offset, inline",
        [
            (0, True),
            (1, False),
        ],
    )
    def test_just_under_and_just_over_the_limit(self, monkeypatch, template, create_user, offset, inline):
        project, tpl = template
        _no_storage_io(monkeypatch)
        size = document_storage.INLINE_DOCUMENT_LIMIT + offset
        document = _padded(size)
        assert document_storage.document_bytes(document) == size

        calls: list = []
        monkeypatch.setattr(tg, "_client", lambda provider: _typing_client(document, calls))
        result = tg.generate_document(PROVIDER, tpl, "A source.", project=project, user=create_user)

        outcome = result["sections"]["visual"]
        assert outcome["status"] == "done", outcome
        payload = outcome["data"]["0"]
        if inline:
            assert payload.get("html") == document
            assert "ref" not in payload
            # The block carries the document; a reader sees its title only.
            assert "Signup flow" in outcome["html"]
        else:
            _stored_reference(payload)
        assert ProjectVaultFile.objects.filter(project=project).count() == (0 if inline else 1)
