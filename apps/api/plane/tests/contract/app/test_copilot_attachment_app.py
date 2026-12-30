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


@pytest.fixture(autouse=True)
def _reset_default_storage():
    """Drop Django's cached ``default_storage`` after a test replaces S3Storage.

    ``TestSaveAttachmentToVault`` monkeypatches ``plane.settings.storage.S3Storage``.
    Django's lazy ``default_storage`` resolves the backend class on first use and
    caches it (both on the lazy object and in the storage handler); if it resolves
    during that test it would stay bound to the stub for the rest of the process
    and break later tests that store a real file.
    """
    from django.core.files.storage import default_storage, storages
    from django.utils.functional import empty

    yield
    default_storage._wrapped = empty
    storages._storages.pop("default", None)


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


class _ContentStorage:
    """Storage that returns one fixed file body for any object name."""

    content = b""

    def __init__(self, request=None):
        pass

    def get_object_content(self, name):
        return type(self).content

    def generate_filename(self, name):
        return name

    def save(self, name, content, max_length=None):
        return name


@pytest.mark.contract
class TestLongUploadedFilesArePagedToTheLastLine:
    """An uploaded file over the old 200,000-char extraction cap is never cut.

    Extraction returns the whole text; ``read_attachment`` pages it, cursor
    after cursor, all the way to the file's last line — for a plain text file
    and for another supported type (Markdown) alike.
    """

    def _paged_to_end(self, create_user, workspace, asset):
        seen = []
        cursor = None
        for _ in range(500):
            page = copilot_attachment.read_attachment(
                create_user, workspace.slug, str(asset.id), cursor=cursor
            )
            assert "error" not in page, page
            seen.append(page.get("text") or "")
            if not page.get("truncated"):
                break
            cursor = page.get("cursor")
        else:
            raise AssertionError("the attachment never finished paging")
        return "".join(seen)

    @pytest.mark.django_db
    def test_a_text_file_over_200000_characters_reaches_its_last_line(self, workspace, create_user, monkeypatch):
        last_line = "THE VERY LAST LINE OF THE TEXT FILE"
        body = ("line of text\n" * 20_000) + last_line
        assert len(body) > 200_000

        _ContentStorage.content = body.encode("utf-8")
        monkeypatch.setattr("plane.settings.storage.S3Storage", _ContentStorage)
        asset = _attachment(create_user, workspace, name="notes.txt", tag="tests/notes.txt")

        full = self._paged_to_end(create_user, workspace, asset)
        assert last_line in full
        assert full.count("line of text") == 20_000

    @pytest.mark.django_db
    def test_a_markdown_file_over_200000_characters_reaches_its_last_line(self, workspace, create_user, monkeypatch):
        last_line = "THE VERY LAST LINE OF THE MARKDOWN FILE"
        # A realistic Markdown document: a handful of headings and a long body.
        parts = ["# Document"]
        for section in range(10):
            parts.append(f"\n## Section {section}\n\n" + ("paragraph body text. " * 20 + "\n") * 500)
        parts.append(f"\n{last_line}\n")
        body = "".join(parts)
        assert len(body) > 200_000

        _ContentStorage.content = body.encode("utf-8")
        monkeypatch.setattr("plane.settings.storage.S3Storage", _ContentStorage)
        asset = _attachment(create_user, workspace, name="long.md", tag="tests/long.md")

        full = self._paged_to_end(create_user, workspace, asset)
        assert last_line in full
