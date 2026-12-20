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

    @pytest.mark.django_db
    def test_vault_list_pages_with_a_limit_and_cursor(self, project, create_user):
        for index in range(250):
            _file(project, create_user, None, f"file-{index:03d}.txt", b"x", "text/plain")

        first = copilot_vault.vault_list(project, limit=100)
        assert first["count"] == 250
        assert first["truncated"] is True
        assert first["next_cursor"]
        assert len(first["files"]) == 100

        second = copilot_vault.vault_list(project, limit=100, cursor=first["next_cursor"])
        assert len(second["files"]) == 100
        assert second["truncated"] is True

        third = copilot_vault.vault_list(project, limit=100, cursor=second["next_cursor"])
        assert len(third["files"]) == 50
        assert third["truncated"] is False
        assert third["next_cursor"] is None

        # Every file is seen exactly once across the pages.
        names = [f["name"] for f in first["files"] + second["files"] + third["files"]]
        assert len(names) == 250
        assert len(set(names)) == 250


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


@pytest.mark.contract
class TestVaultWrites:
    @pytest.mark.django_db
    def test_a_folder_is_created_with_its_parents(self, tree, create_user):
        project, _specs, _designs = tree
        result = copilot_vault.vault_create_folder(project, "/Archive/2026", create_user)

        assert result["created"] == "/Archive/2026"
        assert copilot_vault.vault_list(project, "/Archive/2026")["path"] == "/Archive/2026"

    @pytest.mark.django_db
    def test_a_file_is_saved_from_text(self, tree, create_user, monkeypatch):
        project, _specs, _designs = tree
        monkeypatch.setattr(
            "django.core.files.storage.FileSystemStorage.save",
            lambda self, name, content, max_length=None: name,
        )
        result = copilot_vault.vault_save_file(
            project, "/Specs", "new.md", project.created_by, text="# New\n\nBody"
        )

        assert result["saved"] == "/Specs/new.md"
        saved = copilot_vault.vault_file_info(project, "/Specs/new.md")
        assert saved["uploaded"] is True

    @pytest.mark.django_db
    def test_saving_never_overwrites_an_existing_name(self, tree, create_user):
        project, _specs, _designs = tree
        result = copilot_vault.vault_save_file(
            project, "/Specs", "tenancy.md", project.created_by, text="different"
        )
        assert "already exists" in result["error"]

    @pytest.mark.django_db
    def test_rename_and_move_a_file(self, tree, create_user):
        project, _specs, _designs = tree
        renamed = copilot_vault.vault_rename(project, "/Specs/tenancy.md", "tenancy-2.md", create_user)
        assert renamed["path"] == "/Specs/tenancy-2.md"

        moved = copilot_vault.vault_move(project, "/Specs/tenancy-2.md", "/Specs/Designs", create_user)
        assert moved["to"] == "/Specs/Designs"
        assert copilot_vault.vault_file_info(project, "/Specs/Designs/tenancy-2.md")["name"] == "tenancy-2.md"

    @pytest.mark.django_db
    def test_a_folder_cannot_be_moved_inside_itself(self, tree, create_user):
        project, _specs, designs = tree
        result = copilot_vault.vault_move(project, "/Specs", "/Specs/Designs", create_user)
        assert "inside itself" in result["error"]

    @pytest.mark.django_db
    def test_delete_preview_lists_every_file_with_a_count(self, tree):
        project, _specs, _designs = tree
        preview = copilot_vault.vault_delete_preview(project, "/Specs")

        assert preview["kind"] == "folder"
        assert preview["count"] == 2
        assert sorted(preview["files"]) == ["flow.html", "tenancy.md"]

    @pytest.mark.django_db
    def test_deleting_a_folder_removes_its_subtree(self, tree, create_user):
        project, _specs, _designs = tree
        result = copilot_vault.vault_delete(project, "/Specs", create_user)

        assert result["files"] == 2
        assert copilot_vault.vault_list(project)["folders"] == []
        # The root file is untouched.
        assert [f["name"] for f in copilot_vault.vault_list(project)["files"]] == ["root.txt"]

    @pytest.mark.django_db
    def test_deleting_a_single_file(self, tree, create_user):
        project, _specs, _designs = tree
        result = copilot_vault.vault_delete(project, "/Specs/tenancy.md", create_user)

        assert result["files"] == 1
        assert "no file" in copilot_vault.vault_file_info(project, "/Specs/tenancy.md")["error"]

    @pytest.mark.django_db
    def test_the_vault_root_is_never_deleted(self, tree, create_user):
        project, _specs, _designs = tree
        assert "root" in copilot_vault.vault_delete(project, "/", create_user)["error"].lower()


@pytest.mark.contract
class TestVaultWritesThroughTheCopilot:
    @pytest.mark.django_db
    def test_delete_is_the_destructive_tier_and_off_by_default(self, project):
        from plane.utils.ai_copilot import DESTRUCTIVE_TOOLS, disabled_tools_for, is_destructive

        assert is_destructive("vault_delete")
        assert "vault_delete" in DESTRUCTIVE_TOOLS
        # A workspace that never opted in cannot delete.
        assert "vault_delete" in disabled_tools_for(project.workspace)
        assert "vault_save_file" not in disabled_tools_for(project.workspace)

    @pytest.mark.django_db
    def test_the_approval_card_names_the_files_and_the_count(self, tree, create_user):
        from plane.utils.ai_copilot import describe_action

        project, _specs, _designs = tree
        # The acting user is the project member, as in a real turn.
        description = describe_action(
            create_user,
            project.workspace.slug,
            "vault_delete",
            {"project_id": str(project.id), "path": "/Specs"},
        )

        assert "/Specs" in description
        assert "2 files" in description
        assert "flow.html" in description and "tenancy.md" in description

    @pytest.mark.django_db
    def test_a_stranger_cannot_write_to_the_vault(self, tree):
        from plane.utils.ai_copilot import execute_action

        project, _specs, _designs = tree
        outsider = User.objects.create(email="vault-writer@example.com", username="writer")

        result = execute_action(
            outsider,
            project.workspace.slug,
            "vault_delete",
            {"project_id": str(project.id), "path": "/Specs"},
        )

        assert "error" in result
        # Nothing was deleted.
        assert copilot_vault.vault_list(project, "/Specs")["files"]
