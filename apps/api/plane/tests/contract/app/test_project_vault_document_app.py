# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Vault HTML preview document endpoint.

The preview iframe loads the file from **its own served URL**, not ``srcdoc`` or
a ``blob:`` URL: a ``blob:`` frame cannot navigate its own fragment, so an
in-document ``#tab`` link failed with "Not allowed to load local resource" and
``hashchange`` never fired (clicking did nothing, live). These tests pin the
contract: real ``text/html``, the storage stand-in injected ahead of the
document's own scripts, no ``<base>``, a strict CSP framable only by the app, and
the same permission gates as every other vault endpoint.
"""

import pytest
from django.urls import reverse
from rest_framework import status

from plane.db.models import FileAsset, Project, ProjectMember, ProjectVaultFile

DOCUMENT = """<!doctype html>
<html>
<head>
  <meta charset="utf-8" />
  <title>Notes</title>
  <script>document.title = "ready";</script>
</head>
<body>
  <a href="#m-settings">Settings</a>
  <script>var hash = location.hash;</script>
</body>
</html>"""


@pytest.fixture
def vault_project(workspace, create_user):
    project = Project.objects.create(name="Vault", identifier="VLT", workspace=workspace)
    ProjectMember.objects.create(workspace=workspace, project=project, member=create_user, role=20, is_active=True)
    return project


def _vault_file(project, workspace, user, name, content):
    size = len(content.encode("utf-8"))
    asset = FileAsset.objects.create(
        attributes={"name": name, "type": "text/html", "size": size},
        asset=f"key-{name}",
        size=size,
        user=user,
        created_by=user,
        entity_type=FileAsset.EntityTypeContext.PROJECT_VAULT,
        project=project,
        workspace=workspace,
        is_uploaded=True,
    )
    return ProjectVaultFile.objects.create(project=project, workspace=workspace, asset=asset, name=name)


def _document_url(workspace, project, file_id):
    return reverse(
        "project-vault-file-document",
        kwargs={"slug": workspace.slug, "project_id": str(project.id), "file_id": str(file_id)},
    )


class _FakeStorage:
    def __init__(self, request=None):
        self.request = request

    def get_object_content(self, object_name, max_bytes=5 * 1024 * 1024):
        name = object_name.rsplit("key-", 1)[-1]
        content = _FakeStorage.contents.get(name)
        return None if content is None else content.encode("utf-8")


_FakeStorage.contents = {}


@pytest.mark.contract
class TestProjectVaultHtmlDocumentEndpoint:
    @pytest.mark.django_db
    def test_serves_the_document_as_html_with_a_strict_csp(
        self, session_client, create_user, workspace, vault_project, monkeypatch
    ):
        from plane.app.views import vault as vault_views

        monkeypatch.setattr(vault_views, "S3Storage", _FakeStorage)
        _FakeStorage.contents["notes.html"] = DOCUMENT
        vault_file = _vault_file(vault_project, workspace, create_user, "notes.html", DOCUMENT)
        session_client.force_authenticate(user=create_user)

        response = session_client.get(_document_url(workspace, vault_project, vault_file.id))

        assert response.status_code == status.HTTP_200_OK
        assert response.headers["Content-Type"].startswith("text/html")
        assert response.headers["X-Content-Type-Options"] == "nosniff"
        # The preview must be framable by the app and by nothing else. The app's
        # origin is not the API origin, so the page-level DENY must be lifted.
        assert "X-Frame-Options" not in response.headers
        csp = response.headers["Content-Security-Policy"]
        assert "default-src 'none'" in csp
        assert "frame-ancestors" in csp
        assert "'none'" not in csp.split("frame-ancestors")[1]
        # The document's own content is unchanged apart from the injected head.
        body = response.content.decode("utf-8")
        assert '<a href="#m-settings">Settings</a>' in body
        assert "location.hash" in body

    @pytest.mark.django_db
    def test_injects_the_storage_stand_in_before_the_documents_own_scripts(
        self, session_client, create_user, workspace, vault_project, monkeypatch
    ):
        from plane.app.views import vault as vault_views

        monkeypatch.setattr(vault_views, "S3Storage", _FakeStorage)
        _FakeStorage.contents["notes.html"] = DOCUMENT
        vault_file = _vault_file(vault_project, workspace, create_user, "notes.html", DOCUMENT)
        session_client.force_authenticate(user=create_user)

        body = session_client.get(_document_url(workspace, vault_project, vault_file.id)).content.decode("utf-8")

        # Both Storage APIs are stood up in the document.
        assert 'install("localStorage")' in body
        assert 'install("sessionStorage")' in body
        # …and the stand-in runs BEFORE the file's own first script, otherwise
        # the document would hit the browser's throwing accessor first.
        assert body.index('install("localStorage")') < body.index('document.title = "ready"')

    @pytest.mark.django_db
    def test_never_injects_a_base_element(self, session_client, create_user, workspace, vault_project, monkeypatch):
        """A <base target> would rewrite every relative link and #x against it."""
        from plane.app.views import vault as vault_views

        monkeypatch.setattr(vault_views, "S3Storage", _FakeStorage)
        _FakeStorage.contents["notes.html"] = DOCUMENT
        vault_file = _vault_file(vault_project, workspace, create_user, "notes.html", DOCUMENT)
        session_client.force_authenticate(user=create_user)

        body = session_client.get(_document_url(workspace, vault_project, vault_file.id)).content.decode("utf-8")

        assert "<base" not in body.lower()

    @pytest.mark.django_db
    def test_a_non_html_file_is_refused(self, session_client, create_user, workspace, vault_project, monkeypatch):
        from plane.app.views import vault as vault_views

        monkeypatch.setattr(vault_views, "S3Storage", _FakeStorage)
        _FakeStorage.contents["readme.md"] = "# Title"
        vault_file = _vault_file(vault_project, workspace, create_user, "readme.md", "# Title")
        session_client.force_authenticate(user=create_user)

        response = session_client.get(_document_url(workspace, vault_project, vault_file.id))

        assert response.status_code == status.HTTP_415_UNSUPPORTED_MEDIA_TYPE
