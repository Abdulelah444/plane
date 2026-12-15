# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Project file vault: nested folders and shared files.

The tree guards matter most: a folder must never end up inside itself, and a
folder must never bridge two projects.
"""

import pytest
from django.urls import reverse
from rest_framework import status

from plane.db.models import FileAsset, Project, ProjectMember, ProjectVaultFile, ProjectVaultFolder


@pytest.fixture
def vault_project(workspace, create_user):
    project = Project.objects.create(name="Vault", identifier="VLT", workspace=workspace)
    ProjectMember.objects.create(workspace=workspace, project=project, member=create_user, role=20, is_active=True)
    return project


def _folder_url(workspace, project):
    return reverse("project-vault-folders", kwargs={"slug": workspace.slug, "project_id": str(project.id)})


def _folder_detail_url(workspace, project, folder_id):
    return reverse(
        "project-vault-folder",
        kwargs={"slug": workspace.slug, "project_id": str(project.id), "folder_id": str(folder_id)},
    )


def _file_url(workspace, project):
    return reverse("project-vault-files", kwargs={"slug": workspace.slug, "project_id": str(project.id)})


def _file_detail_url(workspace, project, file_id):
    return reverse(
        "project-vault-file",
        kwargs={"slug": workspace.slug, "project_id": str(project.id), "file_id": str(file_id)},
    )


def _vault_asset(project, workspace, user, name="doc.pdf"):
    """An uploaded asset in the vault entity type, as the upload handshake leaves it."""
    return FileAsset.objects.create(
        attributes={"name": name, "type": "application/pdf", "size": 10},
        asset=f"key-{name}",
        size=10,
        user=user,
        created_by=user,
        entity_type=FileAsset.EntityTypeContext.PROJECT_VAULT,
        project=project,
        workspace=workspace,
        is_uploaded=True,
    )


@pytest.mark.contract
class TestVaultFolders:
    @pytest.mark.django_db
    def test_create_root_folder(self, session_client, create_user, workspace, vault_project):
        session_client.force_authenticate(user=create_user)

        response = session_client.post(_folder_url(workspace, vault_project), {"name": "Design"}, format="json")

        assert response.status_code == status.HTTP_201_CREATED
        assert response.data["parent_id"] is None

    @pytest.mark.django_db
    def test_nested_folder(self, session_client, create_user, workspace, vault_project):
        session_client.force_authenticate(user=create_user)
        parent = session_client.post(_folder_url(workspace, vault_project), {"name": "Design"}, format="json").data

        child = session_client.post(
            _folder_url(workspace, vault_project), {"name": "Icons", "parent_id": parent["id"]}, format="json"
        )

        assert child.status_code == status.HTTP_201_CREATED
        assert str(child.data["parent_id"]) == str(parent["id"])

    @pytest.mark.django_db
    def test_duplicate_name_in_same_place_is_rejected(self, session_client, create_user, workspace, vault_project):
        session_client.force_authenticate(user=create_user)
        session_client.post(_folder_url(workspace, vault_project), {"name": "Design"}, format="json")

        response = session_client.post(_folder_url(workspace, vault_project), {"name": "Design"}, format="json")

        assert response.status_code == status.HTTP_400_BAD_REQUEST

    @pytest.mark.django_db
    def test_same_name_allowed_in_different_folders(self, session_client, create_user, workspace, vault_project):
        session_client.force_authenticate(user=create_user)
        a = session_client.post(_folder_url(workspace, vault_project), {"name": "Design"}, format="json").data
        b = session_client.post(_folder_url(workspace, vault_project), {"name": "Eng"}, format="json").data

        first = session_client.post(
            _folder_url(workspace, vault_project), {"name": "Specs", "parent_id": a["id"]}, format="json"
        )
        second = session_client.post(
            _folder_url(workspace, vault_project), {"name": "Specs", "parent_id": b["id"]}, format="json"
        )

        assert first.status_code == status.HTTP_201_CREATED
        assert second.status_code == status.HTTP_201_CREATED

    @pytest.mark.django_db
    def test_blank_name_is_rejected(self, session_client, create_user, workspace, vault_project):
        session_client.force_authenticate(user=create_user)

        response = session_client.post(_folder_url(workspace, vault_project), {"name": "   "}, format="json")

        assert response.status_code == status.HTTP_400_BAD_REQUEST

    @pytest.mark.django_db
    def test_cannot_move_folder_into_itself(self, session_client, create_user, workspace, vault_project):
        session_client.force_authenticate(user=create_user)
        folder = session_client.post(_folder_url(workspace, vault_project), {"name": "Design"}, format="json").data

        response = session_client.patch(
            _folder_detail_url(workspace, vault_project, folder["id"]), {"parent_id": folder["id"]}, format="json"
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST

    @pytest.mark.django_db
    def test_cannot_move_folder_into_its_own_descendant(self, session_client, create_user, workspace, vault_project):
        """Otherwise the subtree would detach from the root and vanish."""
        session_client.force_authenticate(user=create_user)
        parent = session_client.post(_folder_url(workspace, vault_project), {"name": "A"}, format="json").data
        child = session_client.post(
            _folder_url(workspace, vault_project), {"name": "B", "parent_id": parent["id"]}, format="json"
        ).data
        grandchild = session_client.post(
            _folder_url(workspace, vault_project), {"name": "C", "parent_id": child["id"]}, format="json"
        ).data

        response = session_client.patch(
            _folder_detail_url(workspace, vault_project, parent["id"]),
            {"parent_id": grandchild["id"]},
            format="json",
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST

    @pytest.mark.django_db
    def test_parent_from_another_project_is_rejected(self, session_client, create_user, workspace, vault_project):
        other = Project.objects.create(name="Other", identifier="OTH", workspace=workspace)
        ProjectMember.objects.create(workspace=workspace, project=other, member=create_user, role=20, is_active=True)
        foreign = ProjectVaultFolder.objects.create(project=other, name="Foreign")

        session_client.force_authenticate(user=create_user)
        response = session_client.post(
            _folder_url(workspace, vault_project), {"name": "Bridged", "parent_id": foreign.id}, format="json"
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST

    @pytest.mark.django_db
    def test_deleting_a_folder_soft_deletes_its_subtree(
        self, session_client, create_user, workspace, vault_project
    ):
        session_client.force_authenticate(user=create_user)
        parent = session_client.post(_folder_url(workspace, vault_project), {"name": "A"}, format="json").data
        child = session_client.post(
            _folder_url(workspace, vault_project), {"name": "B", "parent_id": parent["id"]}, format="json"
        ).data

        response = session_client.delete(_folder_detail_url(workspace, vault_project, parent["id"]))

        assert response.status_code == status.HTTP_204_NO_CONTENT
        assert ProjectVaultFolder.objects.filter(id=parent["id"]).exists() is False
        assert ProjectVaultFolder.objects.filter(id=child["id"]).exists() is False
        # Rows survive for recovery.
        assert ProjectVaultFolder.all_objects.filter(id=child["id"]).exists()


@pytest.mark.contract
class TestVaultFiles:
    @pytest.mark.django_db
    def test_register_an_uploaded_file(self, session_client, create_user, workspace, vault_project):
        asset = _vault_asset(vault_project, workspace, create_user)
        session_client.force_authenticate(user=create_user)

        response = session_client.post(
            _file_url(workspace, vault_project), {"name": "Design doc.pdf", "asset_id": str(asset.id)}, format="json"
        )

        assert response.status_code == status.HTTP_201_CREATED
        assert response.data["name"] == "Design doc.pdf"
        assert response.data["size"] == 10
        assert response.data["file_type"] == "application/pdf"

    @pytest.mark.django_db
    def test_file_can_live_in_a_folder(self, session_client, create_user, workspace, vault_project):
        session_client.force_authenticate(user=create_user)
        folder = session_client.post(_folder_url(workspace, vault_project), {"name": "Design"}, format="json").data
        asset = _vault_asset(vault_project, workspace, create_user)

        response = session_client.post(
            _file_url(workspace, vault_project),
            {"name": "a.pdf", "asset_id": str(asset.id), "folder_id": folder["id"]},
            format="json",
        )

        assert response.status_code == status.HTTP_201_CREATED
        assert str(response.data["folder_id"]) == str(folder["id"])

    @pytest.mark.django_db
    def test_unrelated_asset_is_rejected(self, session_client, create_user, workspace, vault_project):
        """A client must not attach any asset id it happens to know."""
        other = Project.objects.create(name="Other2", identifier="OT2", workspace=workspace)
        ProjectMember.objects.create(workspace=workspace, project=other, member=create_user, role=20, is_active=True)
        foreign = _vault_asset(other, workspace, create_user)

        session_client.force_authenticate(user=create_user)
        response = session_client.post(
            _file_url(workspace, vault_project), {"name": "x", "asset_id": str(foreign.id)}, format="json"
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST

    @pytest.mark.django_db
    def test_non_vault_asset_is_rejected(self, session_client, create_user, workspace, vault_project):
        issue_asset = FileAsset.objects.create(
            attributes={"name": "n", "type": "image/png", "size": 1},
            asset="k",
            size=1,
            user=create_user,
            entity_type=FileAsset.EntityTypeContext.ISSUE_ATTACHMENT,
            project=vault_project,
            workspace=workspace,
        )

        session_client.force_authenticate(user=create_user)
        response = session_client.post(
            _file_url(workspace, vault_project), {"name": "x", "asset_id": str(issue_asset.id)}, format="json"
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST

    @pytest.mark.django_db
    def test_move_file_between_folders(self, session_client, create_user, workspace, vault_project):
        session_client.force_authenticate(user=create_user)
        folder = session_client.post(_folder_url(workspace, vault_project), {"name": "Design"}, format="json").data
        asset = _vault_asset(vault_project, workspace, create_user)
        file = session_client.post(
            _file_url(workspace, vault_project), {"name": "a.pdf", "asset_id": str(asset.id)}, format="json"
        ).data

        response = session_client.patch(
            _file_detail_url(workspace, vault_project, file["id"]), {"folder_id": folder["id"]}, format="json"
        )

        assert response.status_code == status.HTTP_200_OK
        assert str(response.data["folder_id"]) == str(folder["id"])

    @pytest.mark.django_db
    def test_move_to_unknown_folder_is_rejected(self, session_client, create_user, workspace, vault_project):
        session_client.force_authenticate(user=create_user)
        asset = _vault_asset(vault_project, workspace, create_user)
        file = session_client.post(
            _file_url(workspace, vault_project), {"name": "a.pdf", "asset_id": str(asset.id)}, format="json"
        ).data

        response = session_client.patch(
            _file_detail_url(workspace, vault_project, file["id"]),
            {"folder_id": "00000000-0000-0000-0000-000000000000"},
            format="json",
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST

    @pytest.mark.django_db
    def test_delete_file_is_soft(self, session_client, create_user, workspace, vault_project):
        session_client.force_authenticate(user=create_user)
        asset = _vault_asset(vault_project, workspace, create_user)
        file = session_client.post(
            _file_url(workspace, vault_project), {"name": "a.pdf", "asset_id": str(asset.id)}, format="json"
        ).data

        response = session_client.delete(_file_detail_url(workspace, vault_project, file["id"]))

        assert response.status_code == status.HTTP_204_NO_CONTENT
        assert ProjectVaultFile.objects.filter(id=file["id"]).exists() is False
        assert ProjectVaultFile.all_objects.filter(id=file["id"]).exists()

    @pytest.mark.django_db
    def test_guest_cannot_upload(self, session_client, workspace, vault_project):
        from plane.db.models import User

        guest = User.objects.create(email="vault-guest@example.com", username="vaultguest")
        ProjectMember.objects.create(workspace=workspace, project=vault_project, member=guest, role=5, is_active=True)

        session_client.force_authenticate(user=guest)
        response = session_client.post(
            reverse(
                "project-vault-upload",
                kwargs={"slug": workspace.slug, "project_id": str(vault_project.id)},
            ),
            {"name": "a.pdf", "type": "application/pdf", "size": 10},
            format="json",
        )

        assert response.status_code == status.HTTP_403_FORBIDDEN

    @pytest.mark.django_db
    def test_guest_can_read_the_vault(self, session_client, workspace, vault_project):
        from plane.db.models import User

        guest = User.objects.create(email="vault-guest2@example.com", username="vaultguest2")
        ProjectMember.objects.create(workspace=workspace, project=vault_project, member=guest, role=5, is_active=True)

        session_client.force_authenticate(user=guest)
        response = session_client.get(_file_url(workspace, vault_project))

        assert response.status_code == status.HTTP_200_OK

    @pytest.mark.django_db
    def test_download_refuses_a_file_that_never_finished_uploading(
        self, session_client, create_user, workspace, vault_project
    ):
        asset = _vault_asset(vault_project, workspace, create_user)
        asset.is_uploaded = False
        asset.save(update_fields=["is_uploaded"])
        ProjectVaultFile.objects.create(project=vault_project, asset=asset, name="a.pdf")

        session_client.force_authenticate(user=create_user)
        response = session_client.get(
            reverse(
                "project-vault-download",
                kwargs={"slug": workspace.slug, "project_id": str(vault_project.id), "asset_id": str(asset.id)},
            )
        )

        assert response.status_code == status.HTTP_404_NOT_FOUND


@pytest.mark.unit
class TestInlineAllowed:
    def test_html_svg_xml_are_never_inline(self):
        from plane.app.views.vault import _inline_allowed

        assert _inline_allowed("text/html") is False
        assert _inline_allowed("image/svg+xml") is False
        assert _inline_allowed("application/xhtml+xml") is False
        assert _inline_allowed("application/xml") is False
        assert _inline_allowed("text/xml") is False

    def test_pdf_images_video_audio_are_inline(self):
        from plane.app.views.vault import _inline_allowed

        assert _inline_allowed("application/pdf") is True
        assert _inline_allowed("image/png") is True
        assert _inline_allowed("video/mp4") is True
        assert _inline_allowed("audio/mpeg") is True

    def test_missing_type_is_not_inline(self):
        from plane.app.views.vault import _inline_allowed

        assert _inline_allowed(None) is False


@pytest.mark.contract
class TestVaultInlineDisposition:
    @pytest.mark.django_db
    def test_html_requested_inline_still_returns_attachment(
        self, session_client, create_user, workspace, vault_project, monkeypatch
    ):
        from plane.app.views import vault as vault_views

        asset = _vault_asset(vault_project, workspace, create_user, name="page.html")
        asset.attributes = {"name": "page.html", "type": "text/html", "size": 10}
        asset.save(update_fields=["attributes"])

        captured = {}

        class _FakeStorage:
            def __init__(self, request=None):
                pass

            def generate_presigned_url(self, object_name, disposition=None, filename=None, **kwargs):
                captured["disposition"] = disposition
                return "https://signed.example/x"

        monkeypatch.setattr(vault_views, "S3Storage", _FakeStorage)

        session_client.force_authenticate(user=create_user)
        session_client.get(
            reverse(
                "project-vault-download",
                kwargs={"slug": workspace.slug, "project_id": str(vault_project.id), "asset_id": str(asset.id)},
            )
            + "?inline=1"
        )

        assert captured["disposition"] == "attachment"

    @pytest.mark.django_db
    def test_pdf_requested_inline_returns_inline(
        self, session_client, create_user, workspace, vault_project, monkeypatch
    ):
        from plane.app.views import vault as vault_views

        asset = _vault_asset(vault_project, workspace, create_user, name="doc.pdf")
        asset.attributes = {"name": "doc.pdf", "type": "application/pdf", "size": 10}
        asset.save(update_fields=["attributes"])

        captured = {}

        class _FakeStorage:
            def __init__(self, request=None):
                pass

            def generate_presigned_url(self, object_name, disposition=None, filename=None, **kwargs):
                captured["disposition"] = disposition
                return "https://signed.example/x"

        monkeypatch.setattr(vault_views, "S3Storage", _FakeStorage)

        session_client.force_authenticate(user=create_user)
        session_client.get(
            reverse(
                "project-vault-download",
                kwargs={"slug": workspace.slug, "project_id": str(vault_project.id), "asset_id": str(asset.id)},
            )
            + "?inline=1"
        )

        assert captured["disposition"] == "inline"
