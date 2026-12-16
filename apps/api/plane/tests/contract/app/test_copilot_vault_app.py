# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The Copilot's vault reads: list, search, inspect, read — with the caller's access."""

import pytest

from plane.db.models import (
    FileAsset,
    Project,
    ProjectMember,
    ProjectVaultFile,
    ProjectVaultFolder,
    User,
)
from plane.utils import copilot_vault


@pytest.fixture
def project(workspace, create_user):
    project = Project.objects.create(name="Vault", identifier="VLT", workspace=workspace)
    ProjectMember.objects.create(workspace=workspace, project=project, member=create_user, role=20, is_active=True)
    return project


def _file(project, user, folder, name, content=b"# doc\n\nbody", content_type="text/markdown"):
    asset = FileAsset.objects.create(
        attributes={"name": name, "type": content_type, "size": len(content)},
        asset=f"tests/{name}",
        size=len(content),
        user=user,
        created_by=user,
        entity_type=FileAsset.EntityTypeContext.PROJECT_VAULT,
        project=project,
        workspace=project.workspace,
        is_uploaded=True,
    )
    return ProjectVaultFile.objects.create(
        project=project, workspace=project.workspace, asset=asset, folder=folder, name=name
    )


@pytest.fixture
def tree(project, create_user):
    specs = ProjectVaultFolder.objects.create(project=project, workspace=project.workspace, name="Specs")
    designs = ProjectVaultFolder.objects.create(
        project=project, workspace=project.workspace, name="Designs", parent=specs
    )
    _file(project, create_user, specs, "tenancy.md", b"# Tenancy\n\nMembers own invitations.", "text/markdown")
    _file(project, create_user, designs, "flow.html", b"<html><body><p>Flow</p></body></html>", "text/html")
    _file(project, create_user, None, "root.txt", b"at the root", "text/plain")
    return project, specs, designs


@pytest.mark.contract
class TestVaultList:
    @pytest.mark.django_db
    def test_the_root_lists_folders_and_files(self, tree):
        project, specs, _designs = tree
        result = copilot_vault.vault_list(project)

        assert result["path"] == "/"
        assert [folder["name"] for folder in result["folders"]] == ["Specs"]
        assert [file["name"] for file in result["files"]] == ["root.txt"]

    @pytest.mark.django_db
    def test_a_folder_lists_its_own_contents(self, tree):
        project, _specs, _designs = tree
        result = copilot_vault.vault_list(project, "/Specs")

        assert [folder["path"] for folder in result["folders"]] == ["/Specs/Designs"]
        assert [file["name"] for file in result["files"]] == ["tenancy.md"]

    @pytest.mark.django_db
    def test_a_nested_folder(self, tree):
        project, _specs, _designs = tree
        result = copilot_vault.vault_list(project, "/Specs/Designs")
        assert [file["name"] for file in result["files"]] == ["flow.html"]

    @pytest.mark.django_db
    def test_an_unknown_folder_says_so(self, tree):
        project, _specs, _designs = tree
        result = copilot_vault.vault_list(project, "/Nope")
        assert "no folder" in result["error"]


@pytest.mark.contract
class TestVaultSearchAndInfo:
    @pytest.mark.django_db
    def test_search_matches_file_names(self, tree):
        project, _specs, _designs = tree
        result = copilot_vault.vault_search(project, "tenancy")
        assert [file["name"] for file in result["files"]] == ["tenancy.md"]

    @pytest.mark.django_db
    def test_search_matches_folders(self, tree):
        project, _specs, _designs = tree
        result = copilot_vault.vault_search(project, "design")
        assert [folder["name"] for folder in result["folders"]] == ["Designs"]

    @pytest.mark.django_db
    def test_info_by_path(self, tree):
        project, _specs, _designs = tree
        result = copilot_vault.vault_file_info(project, "/Specs/tenancy.md")

        assert result["name"] == "tenancy.md"
        assert result["type"] == "text/markdown"
        assert result["uploaded"] is True

    @pytest.mark.django_db
    def test_info_for_a_missing_file_says_so(self, tree):
        project, _specs, _designs = tree
        assert "no file" in copilot_vault.vault_file_info(project, "/Specs/absent.md")["error"]


@pytest.mark.contract
class TestVaultReadFile:
    @pytest.mark.django_db
    def test_it_reads_text_through_internal_storage(self, tree, monkeypatch):
        project, _specs, _designs = tree
        calls = {}

        class Storage:
            def __init__(self, request=None):
                calls["request"] = request

            def get_object_content(self, name):
                calls["name"] = name
                return b"# Tenancy\n\nMembers own invitations."

        monkeypatch.setattr("plane.settings.storage.S3Storage", Storage)

        result = copilot_vault.vault_read_file(project, "/Specs/tenancy.md")

        assert result["name"] == "tenancy.md"
        assert "Members own invitations." in result["text"]
        # Never built from a request host: the internal client is used.
        assert calls["request"] is None

    @pytest.mark.django_db
    def test_a_long_file_comes_back_in_slices(self, tree, monkeypatch):
        project, _specs, _designs = tree
        long_text = ("line of the document\n" * 3000).encode()

        class Storage:
            def __init__(self, request=None):
                pass

            def get_object_content(self, name):
                return long_text

        monkeypatch.setattr("plane.settings.storage.S3Storage", Storage)

        first = copilot_vault.vault_read_file(project, "/Specs/tenancy.md")
        assert first["has_more"] is True
        assert first["next_offset"] == len(first["text"])

        second = copilot_vault.vault_read_file(project, "/Specs/tenancy.md", offset=first["next_offset"])
        assert second["offset"] == first["next_offset"]
        assert second["text"] != first["text"]

    @pytest.mark.django_db
    def test_an_html_file_is_read_as_text_not_markup(self, tree, monkeypatch):
        project, _specs, _designs = tree

        class Storage:
            def __init__(self, request=None):
                pass

            def get_object_content(self, name):
                return b"<html><body><p>Flow</p><script>alert(1)</script></body></html>"

        monkeypatch.setattr("plane.settings.storage.S3Storage", Storage)
        result = copilot_vault.vault_read_file(project, "/Specs/Designs/flow.html")

        assert "Flow" in result["text"]
        assert "alert(1)" not in result["text"]

    @pytest.mark.django_db
    def test_unreachable_storage_is_a_clear_sentence(self, tree, monkeypatch):
        from plane.settings.storage import StorageUnavailable

        project, _specs, _designs = tree

        class Storage:
            def __init__(self, request=None):
                pass

            def get_object_content(self, name):
                raise StorageUnavailable("down")

        monkeypatch.setattr("plane.settings.storage.S3Storage", Storage)
        result = copilot_vault.vault_read_file(project, "/Specs/tenancy.md")

        assert "unreachable" in result["error"]

    @pytest.mark.django_db
    def test_a_caller_outside_the_project_gets_nothing(self, tree):
        """execute_action resolves the project against the caller's membership."""
        from plane.utils.ai_copilot import execute_action

        project, _specs, _designs = tree
        outsider = User.objects.create(email="vault-outsider@example.com", username="outsider")

        result = execute_action(
            outsider,
            project.workspace.slug,
            "vault_list",
            {"project_id": str(project.id)},
        )

        assert "error" in result
        assert "folders" not in result
