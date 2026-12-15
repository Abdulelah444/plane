# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Vault text-preview endpoint: streams text files same-origin for fetch().

Proves the fix for "every non-PDF preview fails": content is gated by the file
*extension*, not the stored MIME (which is ``application/octet-stream`` for most
browser uploads), and is served as plain text with non-executable headers.
"""

import pytest
from django.urls import reverse
from rest_framework import status

from plane.db.models import FileAsset, Project, ProjectMember, ProjectVaultFile

TEXT_FILES = {
    "page.html": ("text/html", "<!doctype html><html><body>hi</body></html>"),
    "readme.md": ("application/octet-stream", "# Title\n\n- a\n- b"),
    "data.csv": ("application/octet-stream", "name,age\nAlice,1\nBob,2"),
    "config.json": ("application/octet-stream", '{"a": 1, "b": [1, 2]}'),
}


@pytest.fixture
def vault_project(workspace, create_user):
    project = Project.objects.create(name="Vault", identifier="VLT", workspace=workspace)
    ProjectMember.objects.create(workspace=workspace, project=project, member=create_user, role=20, is_active=True)
    return project


def _vault_file(project, workspace, user, name, content_type, content):
    asset = FileAsset.objects.create(
        attributes={"name": name, "type": content_type, "size": len(content.encode("utf-8"))},
        asset=f"key-{name}",
        size=len(content.encode("utf-8")),
        user=user,
        created_by=user,
        entity_type=FileAsset.EntityTypeContext.PROJECT_VAULT,
        project=project,
        workspace=workspace,
        is_uploaded=True,
    )
    return ProjectVaultFile.objects.create(project=project, workspace=workspace, asset=asset, name=name)


def _content_url(workspace, project, file_id):
    return reverse(
        "project-vault-file-content",
        kwargs={"slug": workspace.slug, "project_id": str(project.id), "file_id": str(file_id)},
    )


class _FakeStorage:
    def __init__(self, request=None):
        self.request = request

    def get_object_content(self, object_name, max_bytes=5 * 1024 * 1024):
        name = object_name.rsplit("key-", 1)[-1]
        content = _FakeStorage.contents.get(name)
        if content is None:
            return None
        data = content.encode("utf-8")
        return data[:max_bytes]


_FakeStorage.contents = {name: text for name, (_type, text) in TEXT_FILES.items()}


@pytest.mark.contract
class TestProjectVaultContentEndpoint:
    @pytest.mark.django_db
    @pytest.mark.parametrize("name", sorted(TEXT_FILES))
    def test_text_streams_with_safe_headers(
        self, session_client, create_user, workspace, vault_project, monkeypatch, name
    ):
        from plane.app.views import vault as vault_views

        content_type, expected = TEXT_FILES[name]
        monkeypatch.setattr(vault_views, "S3Storage", _FakeStorage)

        vault_file = _vault_file(vault_project, workspace, create_user, name, content_type, expected)
        session_client.force_authenticate(user=create_user)

        response = session_client.get(_content_url(workspace, vault_project, vault_file.id))

        assert response.status_code == status.HTTP_200_OK
        assert response.headers["Content-Type"].startswith("text/plain")
        assert response.headers["X-Content-Type-Options"] == "nosniff"
        assert response.headers["Content-Disposition"] == "attachment"
        assert response.content.decode("utf-8") == expected

    @pytest.mark.django_db
    def test_generic_mime_previews_by_extension(
        self, session_client, create_user, workspace, vault_project, monkeypatch
    ):
        """An octet-stream labelled .json (the common browser-upload case) must not be refused."""
        from plane.app.views import vault as vault_views

        monkeypatch.setattr(vault_views, "S3Storage", _FakeStorage)
        vault_file = _vault_file(
            vault_project, workspace, create_user, "config.json", "application/octet-stream", '{"a": 1}'
        )

        session_client.force_authenticate(user=create_user)
        response = session_client.get(_content_url(workspace, vault_project, vault_file.id))

        assert response.status_code == status.HTTP_200_OK
        assert "a" in response.content.decode("utf-8")

    @pytest.mark.django_db
    def test_binary_file_is_refused(self, session_client, create_user, workspace, vault_project, monkeypatch):
        from plane.app.views import vault as vault_views

        monkeypatch.setattr(vault_views, "S3Storage", _FakeStorage)
        vault_file = _vault_file(vault_project, workspace, create_user, "photo.png", "image/png", "not-an-image")

        session_client.force_authenticate(user=create_user)
        response = session_client.get(_content_url(workspace, vault_project, vault_file.id))

        assert response.status_code == status.HTTP_415_UNSUPPORTED_MEDIA_TYPE

    @pytest.mark.django_db
    def test_oversized_file_is_flagged_truncated(
        self, session_client, create_user, workspace, vault_project, monkeypatch
    ):
        from plane.app.views import vault as vault_views

        _FakeStorage.contents["big.log"] = "line\n"
        monkeypatch.setattr(vault_views, "S3Storage", _FakeStorage)
        vault_file = _vault_file(vault_project, workspace, create_user, "big.log", "text/plain", "line\n")
        vault_file.asset.size = 6 * 1024 * 1024  # above the 5 MB cap
        vault_file.asset.save(update_fields=["size"])

        session_client.force_authenticate(user=create_user)
        response = session_client.get(_content_url(workspace, vault_project, vault_file.id))

        assert response.status_code == status.HTTP_200_OK
        assert response.headers.get("X-Content-Truncated") == "true"

    @pytest.mark.django_db
    def test_foreign_project_file_is_404(self, session_client, create_user, workspace, vault_project, monkeypatch):
        from plane.app.views import vault as vault_views

        monkeypatch.setattr(vault_views, "S3Storage", _FakeStorage)
        other = Project.objects.create(name="Other", identifier="OTH", workspace=workspace)
        foreign = _vault_file(other, workspace, create_user, "readme.md", "text/markdown", "# hi")

        session_client.force_authenticate(user=create_user)
        response = session_client.get(_content_url(workspace, vault_project, foreign.id))

        assert response.status_code == status.HTTP_404_NOT_FOUND
