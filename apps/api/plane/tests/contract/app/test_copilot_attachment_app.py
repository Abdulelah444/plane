# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Chat attachments for the Copilot: reading a dropped file's text and saving it
into the vault on approval, scoped to whoever uploaded it."""

import uuid

import pytest

from plane.db.models import FileAsset, Project, ProjectMember, User
from plane.utils import copilot_attachment
from plane.utils.ai_copilot import execute_action, run_read_tool


@pytest.fixture
def project(workspace, create_user):
    project = Project.objects.create(name="Attach", identifier="ATT", workspace=workspace)
    ProjectMember.objects.create(workspace=workspace, project=project, member=create_user, role=20, is_active=True)
    return project


def _attachment(user, workspace, name="architecture.md", tag="tests/architecture.md"):
    return FileAsset.objects.create(
        attributes={"name": name, "type": "text/markdown", "size": 100},
        asset=tag,
        size=100,
        user=user,
        created_by=user,
        entity_type=FileAsset.EntityTypeContext.COPILOT_ATTACHMENT,
        workspace=workspace,
        is_uploaded=True,
    )


@staticmethod
class _Storage:
    def __init__(self, request=None):
        pass

    def get_object_content(self, name):
        return b"# Architecture\n\nMembers own invitations."

    def generate_filename(self, name):
        return name

    def save(self, name, content, max_length=None):
        return name


@pytest.mark.contract
class TestReadAttachment:
    @pytest.mark.django_db
    def test_it_reads_text_through_internal_storage(self, workspace, create_user, monkeypatch):
        asset = _attachment(create_user, workspace)
        monkeypatch.setattr("plane.settings.storage.S3Storage", _Storage)

        result = copilot_attachment.read_attachment(create_user, workspace.slug, str(asset.id))

        assert result["name"] == "architecture.md"
        assert "Members own invitations." in result["text"]
        assert isinstance(result["outline"], list)

    @pytest.mark.django_db
    def test_it_is_a_read_tool(self, workspace, create_user, monkeypatch):
        asset = _attachment(create_user, workspace)
        monkeypatch.setattr("plane.settings.storage.S3Storage", _Storage)

        result = run_read_tool(create_user, workspace.slug, "read_attachment", {"attachment_id": str(asset.id)})

        assert "error" not in result, result
        assert "Members own invitations." in result["text"]

    @pytest.mark.django_db
    def test_a_missing_attachment_is_refused(self, workspace, create_user):
        result = copilot_attachment.read_attachment(create_user, workspace.slug, str(uuid.uuid4()))
        assert "could not be found" in result["error"]

    @pytest.mark.django_db
    def test_someone_elses_attachment_is_refused(self, workspace, create_user):
        other = User.objects.create(email="attach-other@example.com", username="attach-other")
        asset = _attachment(other, workspace)
        result = copilot_attachment.read_attachment(create_user, workspace.slug, str(asset.id))
        assert "could not be found" in result["error"]


@pytest.mark.contract
class TestSaveAttachmentToVault:
    @pytest.mark.django_db
    def test_the_attachment_is_saved(self, project, create_user, monkeypatch):
        from plane.utils import copilot_vault

        asset = _attachment(create_user, project.workspace)
        monkeypatch.setattr("plane.settings.storage.S3Storage", _Storage)
        monkeypatch.setattr(
            "django.core.files.storage.FileSystemStorage.save",
            lambda self, name, content, max_length=None: name,
        )

        result = execute_action(
            create_user,
            project.workspace.slug,
            "vault_save_file",
            {"project_id": str(project.id), "name": "architecture.md", "attachment_id": str(asset.id)},
        )

        assert "error" not in result, result
        assert result["saved"] == "/architecture.md"
        assert copilot_vault.vault_file_info(project, "/architecture.md")["uploaded"] is True

    @pytest.mark.django_db
    def test_a_missing_attachment_is_refused(self, project, create_user):
        result = execute_action(
            create_user,
            project.workspace.slug,
            "vault_save_file",
            {"project_id": str(project.id), "name": "architecture.md", "attachment_id": str(uuid.uuid4())},
        )
        assert "error" in result
        assert "could not be found" in result["error"]
