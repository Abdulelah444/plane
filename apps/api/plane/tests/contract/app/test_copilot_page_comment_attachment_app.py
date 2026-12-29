# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Page comment edit/delete/resolve and file attachments for the Copilot.

Covers the gap the card names: page comments were add/list only, and no tool
could attach a file to a comment or a page. The tests pin the app's own rules —
edit/delete by the author, the page owner or a project admin, a locked page
refusing every comment write, resolve written to every comment of the thread —
and check the attachment round trip: the attached file is the same stored byte
key, bound the way the editor's upload binds it, readable back through
``read_attachment``.
"""

import uuid

import pytest

from plane.db.models import (
    FileAsset,
    Issue,
    IssueComment,
    Page,
    PageComment,
    Project,
    ProjectMember,
    ProjectPage,
    ProjectVaultFile,
    User,
)
from plane.utils import copilot_assets, copilot_undo
from plane.utils.ai_copilot import (
    ALL_TOOLS,
    DESTRUCTIVE_TOOLS,
    MUTATING_TOOLS,
    READ_TOOLS,
    execute_action,
    is_destructive,
    run_read_tool,
)


@pytest.fixture
def project(workspace, create_user):
    project = Project.objects.create(name="Comments", identifier="CMT", workspace=workspace)
    ProjectMember.objects.create(workspace=workspace, project=project, member=create_user, role=20, is_active=True)
    return project


@pytest.fixture
def page(project, create_user):
    page = Page.objects.create(workspace=project.workspace, name="Handbook", owned_by=create_user)
    ProjectPage.objects.create(project=project, page=page, workspace=project.workspace)
    return page


@pytest.fixture
def item(project, create_user):
    return Issue.objects.create(project=project, workspace=project.workspace, name="Plan", created_by=create_user)


@pytest.fixture
def page_comment(page, create_user):
    return PageComment.objects.create(
        page=page,
        actor=create_user,
        comment_html="<p>Original note</p>",
        comment_stripped="Original note",
        anchor_kind="range",
        quoted_text="Friday at noon",
    )


@pytest.fixture
def item_comment(project, item, create_user):
    return IssueComment.objects.create(
        project=project,
        workspace=project.workspace,
        issue=item,
        comment_html="<p>Original</p>",
        actor=create_user,
        created_by=create_user,
        updated_by=create_user,
    )


def _vault_file(project, user, name="architecture.md", key="tests/architecture.md", content=b"# Architecture"):
    asset = FileAsset.objects.create(
        attributes={"name": name, "type": "text/markdown", "size": len(content)},
        asset=key,
        size=len(content),
        user=user,
        created_by=user,
        entity_type=FileAsset.EntityTypeContext.PROJECT_VAULT,
        project=project,
        workspace=project.workspace,
        is_uploaded=True,
    )
    ProjectVaultFile.objects.create(project=project, workspace=project.workspace, asset=asset, folder=None, name=name)
    return asset, content


class _Storage:
    """The internal storage client, serving whatever bytes the fixture stored."""

    content: dict = {}

    def __init__(self, request=None):
        self.content = dict(_Storage.content)

    def get_object_content(self, name):
        return self.content.get(name, b"")

    def generate_filename(self, name):
        return name

    def save(self, name, content, max_length=None):
        return name


def _member(project, email):
    user = User.objects.create(email=email, username=email.split("@")[0])
    ProjectMember.objects.create(workspace=project.workspace, project=project, member=user, role=15, is_active=True)
    return user


# ---------------------------------------------------------------------------
# Registry / tiers
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestRegistration:
    def test_the_tools_are_registered(self):
        for tool in (
            "edit_page_comment",
            "delete_page_comment",
            "set_page_comment_resolved",
            "attach_file_to_page",
            "add_comment_attachment",
        ):
            assert tool in ALL_TOOLS, tool

    def test_tier_placement(self):
        for tool in ("edit_page_comment", "set_page_comment_resolved", "attach_file_to_page", "add_comment_attachment"):
            assert tool in MUTATING_TOOLS, tool
        assert "delete_page_comment" in DESTRUCTIVE_TOOLS
        assert is_destructive("delete_page_comment")
        assert "delete_page_comment" not in READ_TOOLS

    def test_every_new_write_is_undoable(self):
        from plane.utils.copilot import registry

        for tool in (
            "edit_page_comment",
            "set_page_comment_resolved",
            "attach_file_to_page",
            "add_comment_attachment",
        ):
            entry = registry.get(tool)
            assert entry.inverse is not None and entry.undoable is True, tool
            assert entry.snapshot is not None, tool


# ---------------------------------------------------------------------------
# Page comment edit
# ---------------------------------------------------------------------------


@pytest.mark.contract
class TestEditPageComment:
    @pytest.mark.django_db
    def test_the_author_edits_and_the_body_is_sanitised(self, project, page, page_comment, create_user):
        result = execute_action(
            create_user,
            project.workspace.slug,
            "edit_page_comment",
            {
                "project_id": str(project.id),
                "page_id": str(page.id),
                "comment_id": str(page_comment.id),
                "comment_html": "<p>Edited note</p><script>alert(1)</script>",
            },
        )
        assert "error" not in result, result
        assert result["edited"] is True
        page_comment.refresh_from_db()
        assert "Edited note" in page_comment.comment_html
        assert "<script" not in page_comment.comment_html
        assert page_comment.comment_stripped == "Edited note"

    @pytest.mark.django_db
    def test_the_page_owner_edits_someone_elses_comment(self, project, page, page_comment):
        owner = User.objects.create(email="page-owner@example.com", username="page-owner")
        # The app lets the page's owner remove a comment; the same right edits it.
        page_comment.page.owned_by = owner
        page_comment.page.save(update_fields=["owned_by"])
        ProjectMember.objects.create(
            workspace=project.workspace, project=project, member=owner, role=15, is_active=True
        )
        result = execute_action(
            owner,
            project.workspace.slug,
            "edit_page_comment",
            {
                "project_id": str(project.id),
                "page_id": str(page.id),
                "comment_id": str(page_comment.id),
                "comment_html": "<p>Owner edit</p>",
            },
        )
        assert "error" not in result, result
        page_comment.refresh_from_db()
        assert "Owner edit" in page_comment.comment_html

    @pytest.mark.django_db
    def test_another_member_cannot_edit(self, project, page, page_comment):
        member = _member(project, "no-edit@example.com")
        result = execute_action(
            member,
            project.workspace.slug,
            "edit_page_comment",
            {
                "project_id": str(project.id),
                "page_id": str(page.id),
                "comment_id": str(page_comment.id),
                "comment_html": "<p>Hijack</p>",
            },
        )
        assert "error" in result
        page_comment.refresh_from_db()
        assert "Original note" in page_comment.comment_html

    @pytest.mark.django_db
    def test_a_locked_page_refuses_the_edit(self, project, page, page_comment, create_user):
        page.is_locked = True
        page.save(update_fields=["is_locked"])
        result = execute_action(
            create_user,
            project.workspace.slug,
            "edit_page_comment",
            {
                "project_id": str(project.id),
                "page_id": str(page.id),
                "comment_id": str(page_comment.id),
                "comment_html": "<p>Locked edit</p>",
            },
        )
        assert "error" in result
        page_comment.refresh_from_db()
        assert "Original note" in page_comment.comment_html

    @pytest.mark.django_db
    def test_an_empty_body_is_refused(self, project, page, page_comment, create_user):
        result = execute_action(
            create_user,
            project.workspace.slug,
            "edit_page_comment",
            {
                "project_id": str(project.id),
                "page_id": str(page.id),
                "comment_id": str(page_comment.id),
                "comment_html": "<p></p>",
            },
        )
        assert "error" in result

    @pytest.mark.django_db
    def test_a_comment_from_another_page_is_refused(self, project, page, page_comment, create_user):
        other = Page.objects.create(workspace=project.workspace, name="Other", owned_by=create_user)
        ProjectPage.objects.create(project=project, page=other, workspace=project.workspace)
        result = execute_action(
            create_user,
            project.workspace.slug,
            "edit_page_comment",
            {
                "project_id": str(project.id),
                "page_id": str(other.id),
                "comment_id": str(page_comment.id),
                "comment_html": "<p>Wrong page</p>",
            },
        )
        assert "error" in result


# ---------------------------------------------------------------------------
# Page comment delete
# ---------------------------------------------------------------------------


@pytest.mark.contract
class TestDeletePageComment:
    @pytest.mark.django_db
    def test_the_author_soft_deletes(self, project, page, page_comment, create_user):
        result = execute_action(
            create_user,
            project.workspace.slug,
            "delete_page_comment",
            {"project_id": str(project.id), "page_id": str(page.id), "comment_id": str(page_comment.id)},
        )
        assert "error" not in result, result
        assert result["deleted"] is True
        assert not PageComment.objects.filter(pk=page_comment.id, deleted_at__isnull=True).exists()

    @pytest.mark.django_db
    def test_a_project_admin_deletes(self, project, page, page_comment):
        admin = User.objects.create(email="page-admin@example.com", username="page-admin")
        ProjectMember.objects.create(
            workspace=project.workspace, project=project, member=admin, role=20, is_active=True
        )
        result = execute_action(
            admin,
            project.workspace.slug,
            "delete_page_comment",
            {"project_id": str(project.id), "page_id": str(page.id), "comment_id": str(page_comment.id)},
        )
        assert "error" not in result, result
        assert not PageComment.objects.filter(pk=page_comment.id, deleted_at__isnull=True).exists()

    @pytest.mark.django_db
    def test_another_member_cannot_delete(self, project, page, page_comment):
        member = _member(project, "no-delete@example.com")
        result = execute_action(
            member,
            project.workspace.slug,
            "delete_page_comment",
            {"project_id": str(project.id), "page_id": str(page.id), "comment_id": str(page_comment.id)},
        )
        assert "error" in result
        assert PageComment.objects.filter(pk=page_comment.id, deleted_at__isnull=True).exists()

    @pytest.mark.django_db
    def test_a_locked_page_refuses_the_delete(self, project, page, page_comment, create_user):
        page.is_locked = True
        page.save(update_fields=["is_locked"])
        result = execute_action(
            create_user,
            project.workspace.slug,
            "delete_page_comment",
            {"project_id": str(project.id), "page_id": str(page.id), "comment_id": str(page_comment.id)},
        )
        assert "error" in result
        assert PageComment.objects.filter(pk=page_comment.id, deleted_at__isnull=True).exists()


# ---------------------------------------------------------------------------
# Page comment threads
# ---------------------------------------------------------------------------


@pytest.mark.contract
class TestResolvePageCommentThread:
    @pytest.mark.django_db
    def test_resolve_writes_every_comment_of_the_thread(self, project, page, create_user):
        thread = str(uuid.uuid4())
        first = PageComment.objects.create(
            page=page, actor=create_user, comment_html="<p>a</p>", thread_id=thread, anchor_kind="range", quoted_text="text"
        )
        second = PageComment.objects.create(page=page, actor=create_user, comment_html="<p>b</p>", thread_id=thread, anchor_kind="range", quoted_text="text")

        result = execute_action(
            create_user,
            project.workspace.slug,
            "set_page_comment_resolved",
            {"project_id": str(project.id), "page_id": str(page.id), "thread_id": thread},
        )
        assert "error" not in result, result
        assert result["comment_count"] == 2
        first.refresh_from_db()
        second.refresh_from_db()
        assert first.resolved_at is not None and second.resolved_at is not None
        assert first.resolved_by_id == create_user.id

    @pytest.mark.django_db
    def test_an_unknown_thread_is_refused(self, project, page, create_user):
        result = execute_action(
            create_user,
            project.workspace.slug,
            "set_page_comment_resolved",
            {"project_id": str(project.id), "page_id": str(page.id), "thread_id": str(uuid.uuid4())},
        )
        assert "error" in result


# ---------------------------------------------------------------------------
# Attaching a file to a work item comment
# ---------------------------------------------------------------------------


@pytest.mark.contract
class TestCommentAttachment:
    @pytest.mark.django_db
    def test_a_vault_file_is_attached_and_read_back(self, project, item, item_comment, create_user, monkeypatch):
        _, content = _vault_file(project, create_user)
        monkeypatch.setattr("plane.utils.copilot_attachment.read_bytes", lambda asset: content)
        monkeypatch.setattr("plane.settings.storage.S3Storage", _Storage)
        monkeypatch.setitem(_Storage.content, "tests/architecture.md", content)

        result = execute_action(
            create_user,
            project.workspace.slug,
            "add_comment_attachment",
            {
                "project_id": str(project.id),
                "identifier": str(item.id),
                "comment_id": str(item_comment.id),
                "source": "vault",
                "vault_path": "/architecture.md",
            },
        )
        assert "error" not in result, result
        asset = FileAsset.objects.get(pk=result["asset_id"])
        assert asset.entity_type == FileAsset.EntityTypeContext.COMMENT_DESCRIPTION
        assert asset.comment_id == item_comment.id
        assert asset.project_id == project.id
        assert asset.is_uploaded is True
        assert result["url"] == asset.asset_url

        # The comment body links the file, so anyone reading the comment sees it.
        item_comment.refresh_from_db()
        assert result["url"] in item_comment.comment_html

        # Round trip: the same bytes read back through the attachment reader.
        chat_copy = FileAsset.objects.create(
            attributes={"name": "roundtrip.md", "type": "text/markdown", "size": len(content)},
            asset=asset.asset.name,
            size=len(content),
            user=create_user,
            entity_type=FileAsset.EntityTypeContext.COPILOT_ATTACHMENT,
            workspace=project.workspace,
            is_uploaded=True,
        )
        read = run_read_tool(
            create_user, project.workspace.slug, "read_attachment", {"attachment_id": str(chat_copy.id)}
        )
        assert "error" not in read, read
        assert read["name"] == "roundtrip.md"
        assert "Architecture" in read["text"]

    @pytest.mark.django_db
    def test_another_member_cannot_attach(self, project, item, item_comment):
        member = _member(project, "no-attach@example.com")
        _vault_file(project, member)
        result = execute_action(
            member,
            project.workspace.slug,
            "add_comment_attachment",
            {
                "project_id": str(project.id),
                "identifier": str(item.id),
                "comment_id": str(item_comment.id),
                "source": "vault",
                "vault_path": "/architecture.md",
            },
        )
        assert "error" in result
        assert not FileAsset.objects.filter(
            entity_type=FileAsset.EntityTypeContext.COMMENT_DESCRIPTION, comment_id=item_comment.id
        ).exists()

    @pytest.mark.django_db
    def test_a_missing_vault_file_is_refused(self, project, item, item_comment, create_user):
        result = execute_action(
            create_user,
            project.workspace.slug,
            "add_comment_attachment",
            {
                "project_id": str(project.id),
                "identifier": str(item.id),
                "comment_id": str(item_comment.id),
                "source": "vault",
                "vault_path": "/nope.md",
            },
        )
        assert "error" in result


# ---------------------------------------------------------------------------
# Page file attachments
# ---------------------------------------------------------------------------


@pytest.mark.contract
class TestAttachFileToPage:
    @pytest.mark.django_db
    def test_the_file_becomes_a_page_asset_and_is_inserted(self, project, page, create_user):
        _vault_file(project, create_user)
        result = execute_action(
            create_user,
            project.workspace.slug,
            "attach_file_to_page",
            {
                "project_id": str(project.id),
                "page_id": str(page.id),
                "source": "vault",
                "vault_path": "/architecture.md",
            },
        )
        assert "error" not in result, result
        asset = FileAsset.objects.get(pk=result["asset_id"])
        assert asset.entity_type == FileAsset.EntityTypeContext.PAGE_DESCRIPTION
        assert asset.page_id == page.id
        page.refresh_from_db()
        assert result["url"] in page.description_html
        assert "image-component" in page.description_html

    @pytest.mark.django_db
    def test_a_section_inserts_a_heading_before_the_file(self, project, page, create_user):
        _vault_file(project, create_user)
        result = execute_action(
            create_user,
            project.workspace.slug,
            "attach_file_to_page",
            {
                "project_id": str(project.id),
                "page_id": str(page.id),
                "source": "vault",
                "vault_path": "/architecture.md",
                "section": "Attachments",
            },
        )
        assert "error" not in result, result
        page.refresh_from_db()
        assert "<h2>Attachments</h2>" in page.description_html

    @pytest.mark.django_db
    def test_a_locked_page_is_refused(self, project, page, create_user):
        _vault_file(project, create_user)
        page.is_locked = True
        page.save(update_fields=["is_locked"])
        result = execute_action(
            create_user,
            project.workspace.slug,
            "attach_file_to_page",
            {
                "project_id": str(project.id),
                "page_id": str(page.id),
                "source": "vault",
                "vault_path": "/architecture.md",
            },
        )
        assert "error" in result

    @pytest.mark.django_db
    def test_a_file_can_go_on_a_page_comment(self, project, page, page_comment, create_user):
        _vault_file(project, create_user)
        result = execute_action(
            create_user,
            project.workspace.slug,
            "attach_file_to_page",
            {
                "project_id": str(project.id),
                "page_id": str(page.id),
                "source": "vault",
                "vault_path": "/architecture.md",
                "target": "comment",
                "comment_id": str(page_comment.id),
            },
        )
        assert "error" not in result, result
        asset = FileAsset.objects.get(pk=result["asset_id"])
        assert asset.entity_type == FileAsset.EntityTypeContext.PAGE_DESCRIPTION
        page_comment.refresh_from_db()
        assert result["url"] in page_comment.comment_html


# ---------------------------------------------------------------------------
# Undo
# ---------------------------------------------------------------------------


@pytest.mark.contract
class TestUndo:
    @pytest.mark.django_db
    def test_undoing_a_page_comment_edit_restores_the_body(self, project, page, page_comment, create_user):
        args = {
            "project_id": str(project.id),
            "page_id": str(page.id),
            "comment_id": str(page_comment.id),
            "comment_html": "<p>Edited</p>",
        }
        before = copilot_undo.capture(create_user, project.workspace.slug, "edit_page_comment", args)
        result = execute_action(create_user, project.workspace.slug, "edit_page_comment", args)
        assert "error" not in result, result
        plan = copilot_undo.build_plan("edit_page_comment", args, before, result)
        assert plan["undoable"] is True
        assert plan["steps"][0]["op"] == "set_page_comment"

        copilot_undo.apply_plan(create_user, project.workspace.slug, plan)
        page_comment.refresh_from_db()
        assert "Original note" in page_comment.comment_html

    @pytest.mark.django_db
    def test_undoing_a_page_attachment_removes_only_its_block(self, project, page, create_user):
        _vault_file(project, create_user)
        args = {
            "project_id": str(project.id),
            "page_id": str(page.id),
            "source": "vault",
            "vault_path": "/architecture.md",
        }
        before = copilot_undo.capture(create_user, project.workspace.slug, "attach_file_to_page", args)
        result = execute_action(create_user, project.workspace.slug, "attach_file_to_page", args)
        assert "error" not in result, result
        asset_id = result["asset_id"]

        plan = copilot_undo.build_plan("attach_file_to_page", args, before, result)
        assert plan["undoable"] is True
        copilot_undo.apply_plan(create_user, project.workspace.slug, plan)

        page.refresh_from_db()
        assert result["url"] not in page.description_html
        assert not FileAsset.objects.filter(pk=asset_id).exists()
        assert copilot_assets.page_assets(page) == []

    @pytest.mark.django_db
    def test_undoing_a_comment_attachment_restores_the_comment(self, project, item, item_comment, create_user):
        _vault_file(project, create_user)
        args = {
            "project_id": str(project.id),
            "identifier": str(item.id),
            "comment_id": str(item_comment.id),
            "source": "vault",
            "vault_path": "/architecture.md",
        }
        before = copilot_undo.capture(create_user, project.workspace.slug, "add_comment_attachment", args)
        result = execute_action(create_user, project.workspace.slug, "add_comment_attachment", args)
        assert "error" not in result, result

        plan = copilot_undo.build_plan("add_comment_attachment", args, before, result)
        assert plan["undoable"] is True
        copilot_undo.apply_plan(create_user, project.workspace.slug, plan)
        item_comment.refresh_from_db()
        assert result["url"] not in item_comment.comment_html

    @pytest.mark.django_db
    def test_undoing_a_thread_resolve_reopens_it(self, project, page, create_user):
        thread = str(uuid.uuid4())
        comment = PageComment.objects.create(page=page, actor=create_user, comment_html="<p>a</p>", thread_id=thread, anchor_kind="range", quoted_text="Friday at noon")
        args = {"project_id": str(project.id), "page_id": str(page.id), "thread_id": thread}
        before = copilot_undo.capture(create_user, project.workspace.slug, "set_page_comment_resolved", args)
        result = execute_action(create_user, project.workspace.slug, "set_page_comment_resolved", args)
        assert "error" not in result, result
        comment.refresh_from_db()
        assert comment.resolved_at is not None

        plan = copilot_undo.build_plan("set_page_comment_resolved", args, before, result)
        assert plan["undoable"] is True
        copilot_undo.apply_plan(create_user, project.workspace.slug, plan)
        comment.refresh_from_db()
        assert comment.resolved_at is None
