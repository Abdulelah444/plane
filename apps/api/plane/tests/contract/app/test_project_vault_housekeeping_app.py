# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Vault housekeeping: batch moves, reorder, clash resolution, trash, links."""

import pytest
from django.urls import reverse
from rest_framework import status

from plane.db.models import (
    FileAsset,
    Project,
    ProjectMember,
    ProjectVaultFile,
    ProjectVaultFolder,
)


@pytest.fixture
def vault_project(workspace, create_user):
    project = Project.objects.create(name="Vault", identifier="VLT", workspace=workspace)
    ProjectMember.objects.create(workspace=workspace, project=project, member=create_user, role=20, is_active=True)
    return project


def _folder_url(workspace, project):
    return reverse("project-vault-folders", kwargs={"slug": workspace.slug, "project_id": str(project.id)})


def _file_url(workspace, project):
    return reverse("project-vault-files", kwargs={"slug": workspace.slug, "project_id": str(project.id)})


def _batch_url(workspace, project):
    return reverse("project-vault-batch", kwargs={"slug": workspace.slug, "project_id": str(project.id)})


def _reorder_url(workspace, project):
    return reverse("project-vault-reorder", kwargs={"slug": workspace.slug, "project_id": str(project.id)})


def _trash_url(workspace, project):
    return reverse("project-vault-trash", kwargs={"slug": workspace.slug, "project_id": str(project.id)})


def _trash_action_url(workspace, project, action):
    return reverse(
        "project-vault-trash-action",
        kwargs={"slug": workspace.slug, "project_id": str(project.id), "action": action},
    )


def _file_detail_url(workspace, project, file_id):
    return reverse(
        "project-vault-file",
        kwargs={"slug": workspace.slug, "project_id": str(project.id), "file_id": str(file_id)},
    )


def _folder_detail_url(workspace, project, folder_id):
    return reverse(
        "project-vault-folder",
        kwargs={"slug": workspace.slug, "project_id": str(project.id), "folder_id": str(folder_id)},
    )


def _vault_asset(project, workspace, user, name="doc.pdf"):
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


def _file(project, workspace, user, name, folder=None):
    asset = _vault_asset(project, workspace, user, name=name)
    return ProjectVaultFile.objects.create(project=project, workspace=workspace, asset=asset, folder=folder, name=name)


@pytest.mark.contract
class TestVaultBatchMove:
    @pytest.mark.django_db
    def test_move_a_file_a_folder_and_a_mixed_selection(self, session_client, create_user, workspace, vault_project):
        session_client.force_authenticate(user=create_user)
        dest = session_client.post(_folder_url(workspace, vault_project), {"name": "Dest"}, format="json").data
        folder = session_client.post(_folder_url(workspace, vault_project), {"name": "A"}, format="json").data
        f = _file(vault_project, workspace, create_user, "x.pdf")
        f.save()

        response = session_client.post(
            _batch_url(workspace, vault_project),
            {
                "operations": [
                    {"action": "move", "type": "folder", "id": folder["id"], "folder_id": dest["id"]},
                    {"action": "move", "type": "file", "id": str(f.id), "folder_id": dest["id"]},
                ]
            },
            format="json",
        )

        assert response.status_code == status.HTTP_200_OK
        assert response.data["moved"] == 2
        assert str(ProjectVaultFolder.objects.get(id=folder["id"]).parent_id) == str(dest["id"])
        assert str(ProjectVaultFile.objects.get(id=f.id).folder_id) == str(dest["id"])

    @pytest.mark.django_db
    def test_a_folder_cannot_be_moved_into_its_own_child(
        self, session_client, create_user, workspace, vault_project
    ):
        session_client.force_authenticate(user=create_user)
        parent = session_client.post(_folder_url(workspace, vault_project), {"name": "P"}, format="json").data
        child = session_client.post(
            _folder_url(workspace, vault_project), {"name": "C", "parent_id": parent["id"]}, format="json"
        ).data

        response = session_client.post(
            _batch_url(workspace, vault_project),
            {"operations": [{"action": "move", "type": "folder", "id": parent["id"], "folder_id": child["id"]}]},
            format="json",
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST

    @pytest.mark.django_db
    def test_batch_is_atomic_on_failure(self, session_client, create_user, workspace, vault_project):
        """If one operation is invalid, none of the batch is applied."""
        session_client.force_authenticate(user=create_user)
        folder = session_client.post(_folder_url(workspace, vault_project), {"name": "A"}, format="json").data
        f = _file(vault_project, workspace, create_user, "x.pdf")

        response = session_client.post(
            _batch_url(workspace, vault_project),
            {
                "operations": [
                    {"action": "move", "type": "file", "id": str(f.id), "folder_id": folder["id"]},
                    {"action": "move", "type": "folder", "id": folder["id"], "folder_id": folder["id"]},
                ]
            },
            format="json",
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        # The file was not moved: the whole batch rolled back.
        assert ProjectVaultFile.objects.get(id=f.id).folder_id is None


@pytest.mark.contract
class TestVaultReorder:
    @pytest.mark.django_db
    def test_my_order_persists_and_is_shared(self, session_client, create_user, workspace, vault_project):
        session_client.force_authenticate(user=create_user)
        a = session_client.post(_folder_url(workspace, vault_project), {"name": "A"}, format="json").data
        b = session_client.post(_folder_url(workspace, vault_project), {"name": "B"}, format="json").data
        c = session_client.post(_folder_url(workspace, vault_project), {"name": "C"}, format="json").data

        response = session_client.post(
            _reorder_url(workspace, vault_project),
            {"folder_id": None, "folder_ids": [c["id"], a["id"], b["id"]], "file_ids": []},
            format="json",
        )

        assert response.status_code == status.HTTP_200_OK
        # The order is saved server-side: a fresh list (any viewer) sees it.
        listed = session_client.get(_folder_url(workspace, vault_project)).data
        assert [folder["name"] for folder in listed] == ["C", "A", "B"]

    @pytest.mark.django_db
    def test_files_are_reordered_within_their_folder(self, session_client, create_user, workspace, vault_project):
        session_client.force_authenticate(user=create_user)
        folder = session_client.post(_folder_url(workspace, vault_project), {"name": "F"}, format="json").data
        f1 = _file(vault_project, workspace, create_user, "1.txt", folder=None)
        f2 = _file(vault_project, workspace, create_user, "2.txt", folder=None)
        f1.folder_id = folder["id"]
        f2.folder_id = folder["id"]
        f1.save(update_fields=["folder"])
        f2.save(update_fields=["folder"])

        session_client.post(
            _reorder_url(workspace, vault_project),
            {"folder_id": folder["id"], "folder_ids": [], "file_ids": [str(f2.id), str(f1.id)]},
            format="json",
        )

        listed = session_client.get(_file_url(workspace, vault_project)).data
        names_in_folder = [f["name"] for f in listed if str(f["folder_id"]) == str(folder["id"])]
        assert names_in_folder == ["2.txt", "1.txt"]


@pytest.mark.contract
class TestVaultRenameClash:
    @pytest.mark.django_db
    def test_keep_both(self, session_client, create_user, workspace, vault_project):
        session_client.force_authenticate(user=create_user)
        _file(vault_project, workspace, create_user, "report.pdf")
        target = _file(vault_project, workspace, create_user, "other.pdf")

        response = session_client.patch(
            _file_detail_url(workspace, vault_project, target.id),
            {"name": "report.pdf", "on_clash": "keep_both"},
            format="json",
        )

        assert response.status_code == status.HTTP_200_OK
        assert response.data["name"] == "report (2).pdf"

    @pytest.mark.django_db
    def test_replace(self, session_client, create_user, workspace, vault_project):
        session_client.force_authenticate(user=create_user)
        existing = _file(vault_project, workspace, create_user, "report.pdf")
        target = _file(vault_project, workspace, create_user, "other.pdf")

        response = session_client.patch(
            _file_detail_url(workspace, vault_project, target.id),
            {"name": "report.pdf", "on_clash": "replace"},
            format="json",
        )

        assert response.status_code == status.HTTP_200_OK
        assert response.data["name"] == "report.pdf"
        # The replaced file moved to trash.
        assert ProjectVaultFile.objects.filter(id=existing.id).exists() is False

    @pytest.mark.django_db
    def test_skip_leaves_both_unchanged(self, session_client, create_user, workspace, vault_project):
        session_client.force_authenticate(user=create_user)
        _file(vault_project, workspace, create_user, "report.pdf")
        target = _file(vault_project, workspace, create_user, "other.pdf")

        response = session_client.patch(
            _file_detail_url(workspace, vault_project, target.id),
            {"name": "report.pdf", "on_clash": "skip"},
            format="json",
        )

        assert response.status_code == status.HTTP_200_OK
        # Both files keep their names.
        assert ProjectVaultFile.objects.get(id=target.id).name == "other.pdf"


@pytest.mark.contract
class TestVaultTrash:
    @pytest.mark.django_db
    def test_delete_folder_with_content_restores_everything(
        self, session_client, create_user, workspace, vault_project
    ):
        session_client.force_authenticate(user=create_user)
        folder = session_client.post(_folder_url(workspace, vault_project), {"name": "A"}, format="json").data
        child = session_client.post(
            _folder_url(workspace, vault_project), {"name": "B", "parent_id": folder["id"]}, format="json"
        ).data
        f = _file(vault_project, workspace, create_user, "in-a.txt", folder=None)
        f.folder_id = folder["id"]
        f.save(update_fields=["folder"])
        g = _file(vault_project, workspace, create_user, "in-b.txt", folder=None)
        g.folder_id = child["id"]
        g.save(update_fields=["folder"])

        assert session_client.delete(_folder_detail_url(workspace, vault_project, folder["id"])).status_code == 204

        trash = session_client.get(_trash_url(workspace, vault_project)).data
        assert [x["name"] for x in trash["folders"]] == ["A"]
        assert trash["folders"][0]["files"] == 2

        response = session_client.post(
            _trash_action_url(workspace, vault_project, "restore"),
            {"items": [{"type": "folder", "id": folder["id"]}]},
            format="json",
        )

        assert response.status_code == status.HTTP_200_OK
        # The subtree is back in place.
        assert ProjectVaultFolder.objects.filter(id=child["id"]).exists()
        assert ProjectVaultFile.objects.filter(id=f.id).exists()
        assert ProjectVaultFile.objects.filter(id=g.id).exists()

    @pytest.mark.django_db
    def test_delete_forever_removes_a_trashed_file(self, session_client, create_user, workspace, vault_project):
        session_client.force_authenticate(user=create_user)
        f = _file(vault_project, workspace, create_user, "gone.txt")
        session_client.delete(_file_detail_url(workspace, vault_project, f.id))

        response = session_client.post(
            _trash_action_url(workspace, vault_project, "delete-forever"),
            {"items": [{"type": "file", "id": str(f.id)}]},
            format="json",
        )

        assert response.status_code == status.HTTP_200_OK
        assert ProjectVaultFile.all_objects.filter(id=f.id).exists() is False

    @pytest.mark.django_db
    def test_empty_trash_removes_everything(self, session_client, create_user, workspace, vault_project):
        session_client.force_authenticate(user=create_user)
        f = _file(vault_project, workspace, create_user, "one.txt")
        session_client.delete(_file_detail_url(workspace, vault_project, f.id))

        response = session_client.delete(_trash_url(workspace, vault_project))

        assert response.status_code == status.HTTP_200_OK
        assert response.data["emptied"] >= 1
        assert ProjectVaultFile.all_objects.filter(id=f.id).exists() is False


@pytest.mark.contract
class TestVaultIdLinks:
    @pytest.mark.django_db
    def test_a_file_link_still_resolves_after_move_and_rename(
        self, session_client, create_user, workspace, vault_project, monkeypatch
    ):
        from plane.app.views import vault as vault_views

        session_client.force_authenticate(user=create_user)
        folder = session_client.post(_folder_url(workspace, vault_project), {"name": "Dest"}, format="json").data
        asset = FileAsset.objects.create(
            attributes={"name": "note.md", "type": "text/markdown", "size": 5},
            asset="key-note.md",
            size=5,
            user=create_user,
            created_by=create_user,
            entity_type=FileAsset.EntityTypeContext.PROJECT_VAULT,
            project=vault_project,
            workspace=workspace,
            is_uploaded=True,
        )
        file = ProjectVaultFile.objects.create(project=vault_project, workspace=workspace, asset=asset, name="note.md")

        # Move and rename — the id is what a link points at, so it must keep working.
        session_client.patch(_file_detail_url(workspace, vault_project, file.id), {"name": "renamed.md"}, format="json")
        session_client.patch(
            _file_detail_url(workspace, vault_project, file.id), {"folder_id": folder["id"]}, format="json"
        )

        class Storage:
            def __init__(self, request=None):
                pass

            def get_object_content(self, name):
                return b"# Body"

        monkeypatch.setattr(vault_views, "S3Storage", Storage)

        content_url = reverse(
            "project-vault-file-content",
            kwargs={"slug": workspace.slug, "project_id": str(vault_project.id), "file_id": str(file.id)},
        )
        response = session_client.get(content_url)

        assert response.status_code == status.HTTP_200_OK


@pytest.mark.contract
class TestVaultPermissions:
    @pytest.mark.django_db
    def test_a_guest_is_refused_every_write_action(self, workspace, vault_project):
        from plane.db.models import User

        guest = User.objects.create(email="vault-guest3@example.com", username="vaultguest3")
        ProjectMember.objects.create(workspace=workspace, project=vault_project, member=guest, role=5, is_active=True)

        from rest_framework.test import APIClient

        client = APIClient()
        client.force_authenticate(user=guest)

        for url, payload in [
            (_batch_url(workspace, vault_project), {"operations": []}),
            (_reorder_url(workspace, vault_project), {"folder_ids": [], "file_ids": []}),
            (_trash_url(workspace, vault_project), None),
        ]:
            if payload is None:
                response = client.delete(url)
            else:
                response = client.post(url, payload, format="json")
            assert response.status_code == status.HTTP_403_FORBIDDEN

    @pytest.mark.django_db
    def test_guest_can_read_trash_and_activity(self, workspace, vault_project):
        from plane.db.models import User

        guest = User.objects.create(email="vault-guest4@example.com", username="vaultguest4")
        ProjectMember.objects.create(workspace=workspace, project=vault_project, member=guest, role=5, is_active=True)

        from rest_framework.test import APIClient

        client = APIClient()
        client.force_authenticate(user=guest)

        assert client.get(_trash_url(workspace, vault_project)).status_code == status.HTTP_200_OK
        activity_url = reverse(
            "project-vault-activity", kwargs={"slug": workspace.slug, "project_id": str(vault_project.id)}
        )
        assert client.get(activity_url).status_code == status.HTTP_200_OK


@pytest.mark.contract
class TestVaultActivity:
    @pytest.mark.django_db
    def test_actions_are_recorded(self, session_client, create_user, workspace, vault_project):
        session_client.force_authenticate(user=create_user)
        folder = session_client.post(_folder_url(workspace, vault_project), {"name": "A"}, format="json").data
        f = _file(vault_project, workspace, create_user, "x.txt")
        session_client.patch(_file_detail_url(workspace, vault_project, f.id), {"name": "y.txt"}, format="json")
        session_client.delete(_folder_detail_url(workspace, vault_project, folder["id"]))

        activity_url = reverse(
            "project-vault-activity", kwargs={"slug": workspace.slug, "project_id": str(vault_project.id)}
        )
        activities = session_client.get(activity_url).data

        verbs = [entry["verb"] for entry in activities]
        assert "created" in verbs
        assert "renamed" in verbs
        assert "deleted" in verbs
        # Every action names the actor.
        assert all(entry["actor"] is not None for entry in activities)

    @pytest.mark.django_db
    def test_duplicating_a_file_creates_a_copy(self, session_client, create_user, workspace, vault_project):
        session_client.force_authenticate(user=create_user)
        f = _file(vault_project, workspace, create_user, "report.pdf")

        url = reverse(
            "project-vault-file-duplicate",
            kwargs={"slug": workspace.slug, "project_id": str(vault_project.id), "file_id": str(f.id)},
        )
        response = session_client.post(url, {}, format="json")

        assert response.status_code == status.HTTP_201_CREATED
        assert response.data["name"] == "report (copy).pdf"
        assert ProjectVaultFile.objects.filter(name="report.pdf").exists()
        assert ProjectVaultFile.objects.filter(name="report (copy).pdf").exists()