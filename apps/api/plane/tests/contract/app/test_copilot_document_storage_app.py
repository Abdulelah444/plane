# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""One rule for where an interactive document lives: inline, or in the Vault.

Small document -> stored in the block (`html`). Large document -> written to the
project Vault and the block holds `ref: "vault:<file id>"`. The reference must
resolve to the document URL the app loads in its sandboxed frame.
"""

import json

import pytest
from bs4 import BeautifulSoup
from django.urls import reverse

from plane.db.models import Project, ProjectMember, ProjectVaultFile
from plane.utils import vault_preview
from plane.utils.content_validator import validate_html_content
from plane.utils.copilot import document_storage, visuals


@pytest.fixture
def project(workspace, create_user):
    project = Project.objects.create(name="Documents", identifier="DOC", workspace=workspace)
    ProjectMember.objects.create(workspace=workspace, project=project, member=create_user, role=20, is_active=True)
    return project


@pytest.fixture
def no_storage_io(monkeypatch):
    """Storage is not reachable in tests; the vault writer only needs the key.

    Mirrors the existing vault tests: the asset's own `save` is a no-op that keeps
    the name it was given, so a row is created without touching a bucket.
    """
    monkeypatch.setattr(
        "django.core.files.storage.FileSystemStorage.save",
        lambda self, name, content, max_length=None: name,
    )


def _payload_of(block: str) -> dict:
    """The JSON a stored block carries, after the sanitizer, as the editor reads it."""
    valid, _message, clean = validate_html_content(block)
    assert valid
    element = BeautifulSoup(clean, "html.parser").find("div")
    assert element is not None
    return json.loads(element["data-block-data"])


def _document(pages: int) -> str:
    """An interactive document of roughly `pages` KB."""
    body = "".join(f'<section id="p{i}"><h2>Page {i}</h2><p>{"x" * 1000}</p></section>' for i in range(pages))
    return (
        "<!doctype html><html><head><style>body{font-family:sans-serif}</style></head><body>"
        f'{body}<script>document.querySelectorAll("section").forEach(function (s) {{ s.hidden = true; }});'
        "</script></body></html>"
    )


@pytest.mark.contract
class TestTheThreshold:
    def test_a_document_at_the_limit_is_inline(self):
        source = "x" * document_storage.INLINE_DOCUMENT_LIMIT
        assert document_storage.is_inline(source) is True

    def test_one_byte_over_the_limit_is_not(self):
        source = "x" * (document_storage.INLINE_DOCUMENT_LIMIT + 1)
        assert document_storage.is_inline(source) is False

    def test_the_limit_is_counted_in_utf8_bytes(self):
        # 64 KB of two-byte characters is 32 768 characters, not 65 536.
        source = "é" * (document_storage.INLINE_DOCUMENT_LIMIT // 2)
        assert document_storage.is_inline(source) is True
        assert document_storage.is_inline(source + "é") is False


@pytest.mark.contract
class TestVaultReference:
    def test_a_reference_round_trips(self):
        ref = document_storage.vault_ref("4c1f4f38-0000-4000-8000-000000000001")
        assert ref.startswith("vault:")
        assert document_storage.parse_ref(ref) == "4c1f4f38-0000-4000-8000-000000000001"

    @pytest.mark.parametrize(
        "ref",
        [
            None,
            42,
            "",
            "vault:",
            "vault:not-a-uuid",
            "https://example.com/x.html",
            # A path is not an id: it must never become a URL.
            "vault:../../etc/passwd",
        ],
    )
    def test_anything_else_is_not_a_reference(self, ref):
        assert document_storage.parse_ref(ref) is None

    def test_a_file_name_is_readable_and_safe(self):
        assert document_storage.document_file_name("Signup / renewal: flow") == "Signup renewal flow.html"
        assert document_storage.document_file_name("") == "Visual.html"
        assert document_storage.document_file_name("Flow.html") == "Flow.html"
        assert "/" not in document_storage.document_file_name("a/b")


@pytest.mark.contract
class TestInline:
    def test_a_small_document_stays_in_the_block_and_round_trips(self):
        source = "<!doctype html><script>go()</script>"
        payload = visuals.build_payload("html", html=source, caption="Small")

        block = visuals.render_visual_block(payload)

        stored = _payload_of(block)
        assert stored["html"] == source
        assert "ref" not in stored
        # A reload is exactly this: rebuild the node from the stored JSON.
        assert visuals.visual_kind_of_payload(stored) == "html"


@pytest.mark.contract
class TestVaulted:
    @pytest.mark.django_db
    def test_a_large_document_becomes_a_reference(self, project, create_user, no_storage_io):
        source = _document(80)
        assert document_storage.document_bytes(source) > document_storage.INLINE_DOCUMENT_LIMIT

        payload = visuals.split_large_document(
            visuals.build_payload("html", html=source, caption="Onboarding"), block_id="blk-1",
            project=project, user=create_user,
        )

        assert "html" not in payload
        assert document_storage.parse_ref(payload["ref"]) is not None
        assert payload["caption"] == "Onboarding"

        file = ProjectVaultFile.objects.get(id=document_storage.parse_ref(payload["ref"]))
        assert file.name == "Onboarding.html"
        assert (file.asset.attributes or {}).get("type").startswith("text/html")

    @pytest.mark.django_db
    def test_the_reference_survives_the_sanitizer_and_resolves(self, project, create_user, no_storage_io):
        source = _document(80)
        payload = visuals.split_large_document(
            visuals.build_payload("html", html=source), block_id="blk-2", project=project, user=create_user
        )

        stored = _payload_of(visuals.render_visual_block(payload))
        file_id = document_storage.parse_ref(stored["ref"])

        assert ProjectVaultFile.objects.filter(id=file_id, project=project).exists()

    @pytest.mark.django_db
    def test_a_document_just_over_the_limit_is_vaulted_and_one_under_is_not(
        self, project, create_user, no_storage_io
    ):
        small = "y" * (document_storage.INLINE_DOCUMENT_LIMIT - 100)
        large = "y" * (document_storage.INLINE_DOCUMENT_LIMIT + 100)

        kept = visuals.split_large_document(
            visuals.build_payload("html", html=small), block_id="blk-3", project=project, user=create_user
        )
        moved = visuals.split_large_document(
            visuals.build_payload("html", html=large), block_id="blk-4", project=project, user=create_user
        )

        assert kept.get("html") == small and "ref" not in kept
        assert "ref" in moved and "html" not in moved
        assert ProjectVaultFile.objects.filter(project=project).count() == 1

    @pytest.mark.django_db
    def test_a_failed_vault_write_is_an_error_not_a_silent_inline_store(self, project, create_user, monkeypatch):
        monkeypatch.setattr(
            "plane.utils.copilot_vault.vault_save_file",
            lambda *args, **kwargs: {"error": "The file could not be written to storage."},
        )

        with pytest.raises(visuals.VisualError) as error:
            visuals.split_large_document(
                visuals.build_payload("html", html=_document(80)),
                block_id="blk-5",
                project=project,
                user=create_user,
            )

        assert "could not be saved" in str(error.value)

    def test_without_a_project_a_large_document_is_refused_rather_than_stored(self):
        # Nowhere to save it: the block's size check is the honest answer.
        payload = visuals.build_payload("html", html=_document(80))
        with pytest.raises(visuals.VisualError) as error:
            visuals.render_visual_block(payload)
        assert "Vault" in str(error.value)

    @pytest.mark.django_db
    def test_render_visual_block_vaults_when_it_is_given_the_project(self, project, create_user, no_storage_io):
        block = visuals.render_visual_block(
            visuals.build_payload("html", html=_document(80), caption="Big"),
            project=project,
            user=create_user,
        )

        stored = _payload_of(block)
        assert "ref" in stored
        # The reader-facing fallback is still the caption, never the source.
        assert "Page 0" not in block
        assert "<p>Big</p>" in block


@pytest.mark.contract
class TestPayloadContract:
    def test_a_reference_is_accepted_as_the_html_source(self):
        payload = visuals.build_payload("html", ref="vault:4c1f4f38-0000-4000-8000-000000000001")
        assert payload["ref"] == "vault:4c1f4f38-0000-4000-8000-000000000001"
        assert "html" not in payload

    def test_source_and_reference_together_are_refused(self):
        with pytest.raises(visuals.VisualError):
            visuals.build_payload("html", html="<p>x</p>", ref="vault:4c1f4f38-0000-4000-8000-000000000001")

    def test_a_reference_is_only_for_html(self):
        with pytest.raises(visuals.VisualError):
            visuals.build_payload(
                "mermaid", mermaid="flowchart TD\n a-->b", ref="vault:4c1f4f38-0000-4000-8000-000000000001"
            )

    def test_a_malformed_reference_is_refused(self):
        with pytest.raises(visuals.VisualError):
            visuals.build_payload("html", ref="vault:../../x")


@pytest.mark.contract
@pytest.mark.django_db
class TestTheServedDocument:
    """The frame loads the referenced document from its own URL, as the Vault does."""

    def test_a_stored_document_is_served_with_the_preview_csp(
        self, project, create_user, no_storage_io, session_client
    ):
        payload = visuals.split_large_document(
            visuals.build_payload("html", html=_document(80)), block_id="blk-6", project=project, user=create_user
        )
        file_id = document_storage.parse_ref(payload["ref"])

        response = session_client.get(
            reverse(
                "project-vault-file-document",
                kwargs={"slug": project.workspace.slug, "project_id": project.id, "file_id": file_id},
            )
        )

        assert response.status_code == 200, response.content[:400]
        assert response["Content-Type"].startswith("text/html")
        csp = response["Content-Security-Policy"]
        assert csp == vault_preview.preview_csp(vault_preview_ancestors())
        # Never same-origin: the frame keeps an opaque origin.
        assert "allow-same-origin" not in csp


def vault_preview_ancestors():
    from plane.app.views.vault import _preview_ancestors

    return _preview_ancestors()


@pytest.mark.contract
@pytest.mark.django_db
class TestCopilotVaultWriteIsReused:
    def test_the_document_writer_goes_through_the_one_vault_writer(self, project, create_user, monkeypatch):
        # A second storage path would be a second set of bugs; this pins the rule.
        seen = {}

        def fake_save(project, folder, name, user, **kwargs):
            seen.update({"folder": folder, "name": name, "kwargs": kwargs})
            return {"error": "stop here"}

        monkeypatch.setattr("plane.utils.copilot_vault.vault_save_file", fake_save)
        result = document_storage.store_document(project, "<p>x</p>", title="T", user=create_user)

        assert "error" in result
        assert seen["folder"] == document_storage.DOCUMENT_FOLDER
        assert seen["name"] == "T.html"
        assert seen["kwargs"]["content_type"].startswith("text/html")
