# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The copilot's work-item capabilities: ingest, edit, comment, visualise, destroy."""

import pytest

from plane.db.models import (
    FileAsset,
    Issue,
    IssueComment,
    Module,
    ModuleIssue,
    Project,
    ProjectMember,
    ProjectVaultFile,
)
from plane.utils.ai_copilot import (
    ALL_TOOLS,
    DESTRUCTIVE_TOOLS,
    MUTATING_TOOLS,
    READ_TOOLS,
    describe_action,
    disabled_tools_for,
    execute_action,
    is_destructive,
)
from plane.utils.copilot_work_item_reader import read_work_item, text_of


@pytest.fixture
def project(workspace, create_user):
    project = Project.objects.create(name="Cap", identifier="CAP", workspace=workspace)
    ProjectMember.objects.create(workspace=workspace, project=project, member=create_user, role=20, is_active=True)
    return project


@pytest.fixture
def item(project, create_user):
    return Issue.objects.create(
        project=project,
        workspace=project.workspace,
        name="Tenancy plan",
        description_html=(
            "<h2>What it is</h2><p>Membership module.</p>"
            "<table><tr><th>Task</th></tr><tr><td>Create the folder</td></tr></table>"
        ),
        created_by=create_user,
    )


@pytest.mark.unit
class TestToolRegistry:
    def test_the_work_item_tools_are_registered(self):
        for tool in (
            "read_work_item",
            "list_work_item_comments",
            "add_work_item_comment",
            "insert_html_block",
            "archive_work_item",
            "delete_work_item",
            "create_work_items",
        ):
            assert tool in ALL_TOOLS

    def test_create_work_items_is_a_mutating_tool(self):
        assert "create_work_items" in MUTATING_TOOLS

    def test_reading_is_a_read_tool(self):
        assert "read_work_item" in READ_TOOLS

    def test_destruction_is_its_own_tier(self):
        assert is_destructive("delete_work_item")
        assert is_destructive("archive_work_item")
        assert is_destructive("delete_work_items")
        assert is_destructive("archive_work_items")
        assert not is_destructive("update_work_item")
        assert DESTRUCTIVE_TOOLS.isdisjoint(READ_TOOLS)


@pytest.mark.unit
class TestTextExtraction:
    def test_html_becomes_readable_with_structure(self):
        text = text_of("<h2>Title</h2><p>Body</p><table><tr><td>A</td><td>B</td></tr></table>")
        assert "Title" in text and "Body" in text
        assert "A | B" in text

    def test_entities_are_decoded(self):
        assert "&" in text_of("<p>Tom &amp; Jerry</p>")

    def test_an_empty_document_is_empty(self):
        assert text_of("") == ""


@pytest.mark.contract
class TestReadWorkItem:
    @pytest.mark.django_db
    def test_it_returns_the_whole_work_item(self, project, item, create_user):
        IssueComment.objects.create(
            project=project,
            workspace=project.workspace,
            issue=item,
            comment_html="<p>Use Postgres.</p>",
            actor=create_user,
        )
        Issue.objects.create(
            project=project,
            workspace=project.workspace,
            name="Sub task",
            parent=item,
            created_by=create_user,
        )

        payload = read_work_item(create_user, item)

        assert payload["identifier"] == "CAP-1" or payload["identifier"].startswith("CAP-")
        assert "Membership module." in payload["description_text"]
        # The result is clean Markdown with an outline; raw HTML never travels.
        assert "description_html" not in payload
        assert "<table>" not in payload["description_text"]
        assert [entry["name"] for entry in payload["outline"]] == ["What it is"]
        assert "Create the folder" in payload["description_text"]
        assert payload["comments"][0]["text"] == "Use Postgres."
        assert [child["name"] for child in payload["sub_items"]] == ["Sub task"]

    @pytest.mark.django_db
    def test_it_can_be_narrowed(self, project, item, create_user):
        payload = read_work_item(
            create_user, item, include_comments=False, include_activity=False, include_related=False
        )
        assert "comments" not in payload
        assert "description_text" in payload

    @pytest.mark.django_db
    def test_a_missing_item_is_an_error_not_a_crash(self, create_user):
        assert "error" in read_work_item(create_user, None)

    @pytest.mark.django_db
    def test_it_reports_blank_card_values_from_the_stored_html(self, project, create_user):
        # A typed-template card whose rows are filled and one whose rows are not:
        # the Markdown shows only labels for both, the HTML's card markers tell
        # them apart, and the reader must use the markers.
        def card(card_id, value):
            return (
                f'<h3 data-card-id="{card_id}">{card_id}. T</h3><table><tbody>'
                f'<tr data-field-key="a"><th>Name</th><td>{value}</td></tr>'
                f'<tr data-field-key="b"><th>Owner</th><td>{value}</td></tr>'
                "</tbody></table>"
            )

        blank = Issue.objects.create(
            project=project,
            workspace=project.workspace,
            name="Blank card",
            description_html="<h2>Requests</h2>" + card("R1", ""),
            created_by=create_user,
        )
        filled = Issue.objects.create(
            project=project,
            workspace=project.workspace,
            name="Filled card",
            description_html="<h2>Requests</h2>" + card("R1", "a value"),
            created_by=create_user,
        )

        blank_outline = read_work_item(create_user, blank, include_comments=False)["outline"]
        requests = next(entry for entry in blank_outline if entry["name"] == "Requests")
        assert requests["blank_values"] == 2
        assert requests["empty"] is False

        filled_outline = read_work_item(create_user, filled, include_comments=False)["outline"]
        assert all("blank_values" not in entry for entry in filled_outline)


@pytest.mark.contract
class TestExecuteCapabilities:
    @pytest.mark.django_db
    def test_update_assigns_dates_and_parent(self, project, item, create_user):
        parent = Issue.objects.create(
            project=project, workspace=project.workspace, name="Parent", created_by=create_user
        )
        result = execute_action(
            create_user,
            project.workspace.slug,
            "update_work_item",
            {
                "project_id": str(project.id),
                "identifier": str(item.id),
                "target_date": "2026-01-15",
                "parent_id": str(parent.id),
            },
        )
        assert "error" not in result, result
        item.refresh_from_db()
        assert str(item.target_date) == "2026-01-15"
        assert item.parent_id == parent.id

    @pytest.mark.django_db
    def test_a_comment_is_added_and_sanitised(self, project, item, create_user):
        result = execute_action(
            create_user,
            project.workspace.slug,
            "add_work_item_comment",
            {
                "project_id": str(project.id),
                "identifier": str(item.id),
                "comment_html": "<p>Noted</p><script>alert(1)</script>",
            },
        )
        assert "error" not in result, result
        comment = IssueComment.objects.get(issue=item)
        assert "Noted" in comment.comment_html
        assert "<script" not in comment.comment_html

    @pytest.mark.django_db
    def test_an_empty_comment_is_refused(self, project, item, create_user):
        result = execute_action(
            create_user,
            project.workspace.slug,
            "add_work_item_comment",
            {"project_id": str(project.id), "identifier": str(item.id), "comment_html": "<p></p>"},
        )
        assert "error" in result

    @pytest.mark.django_db
    def test_an_html_block_is_inserted_as_a_sandboxed_block(self, project, item, create_user):
        result = execute_action(
            create_user,
            project.workspace.slug,
            "insert_html_block",
            {
                "project_id": str(project.id),
                "identifier": str(item.id),
                "html": "<div><strong>Flow</strong></div>",
            },
        )
        assert "error" not in result, result
        item.refresh_from_db()
        # Stored in the same shape the editor writes, so it opens as a block.
        assert 'data-block-kind="htmlBlock"' in item.description_html
        assert "data-block-data=" in item.description_html
        # The original content survives.
        assert "Membership module." in item.description_html

    @pytest.mark.django_db
    def test_a_script_in_the_html_block_is_not_stored_as_live_html(self, project, item, create_user):
        execute_action(
            create_user,
            project.workspace.slug,
            "insert_html_block",
            {
                "project_id": str(project.id),
                "identifier": str(item.id),
                "html": '<script src="https://evil.test/x.js"></script>',
            },
        )
        item.refresh_from_db()
        # The source is HTML-escaped inside the JSON attribute, so the browser
        # parses no <script> element: nothing executes on load.
        from html.parser import HTMLParser

        class Tags(HTMLParser):
            def __init__(self):
                super().__init__()
                self.tags = []

            def handle_starttag(self, tag, attrs):
                self.tags.append(tag)

        parser = Tags()
        parser.feed(item.description_html)
        assert "script" not in parser.tags
        # And the block is still the html block, holding the source as text.
        assert "data-block-kind=\"htmlBlock\"" in item.description_html

    @pytest.mark.django_db
    def test_a_work_item_with_an_html_block_reads_back_as_a_description(self, project, item, create_user):
        # Insert a visual through the real writer, then read the work item the way
        # the copilot does on its next turn: prose plus a summary, never source.
        execute_action(
            create_user,
            project.workspace.slug,
            "insert_html_block",
            {
                "project_id": str(project.id),
                "identifier": str(item.id),
                "html": '<div class="chart"><button onclick="go()">Next</button></div>',
                "caption": "Renewal flow",
            },
        )
        item.refresh_from_db()
        result = read_work_item(create_user, item, include_comments=False)

        description = result["description_text"]
        assert "Membership module." in description
        assert "Renewal flow" in description
        # None of the source, escaped or otherwise, reaches the model.
        assert "onclick" not in description
        assert "class=" not in description
        assert "&lt;div" not in description
        assert "<div" not in description
        assert "data-block-data" not in description

    @pytest.mark.django_db
    def test_an_html_block_without_a_caption_reads_as_a_placeholder(self, project, item, create_user):
        # A block written before captions existed has an empty fallback; it still
        # must not come back as a wall of markup.
        item.description_html = (
            '<div data-block="true" data-block-kind="htmlBlock" data-block-id="blk-old" '
            'data-block-data="{&quot;kind&quot;:&quot;htmlBlock&quot;,&quot;html&quot;:&quot;x&quot;}">'
            '<div class="data-block-fallback"></div></div>'
        )
        item.save(update_fields=["description_html"])

        result = read_work_item(create_user, item, include_comments=False)
        assert result["description_text"] == "an embedded HTML visual"

    @pytest.mark.django_db
    def test_archive_is_reversible_and_does_not_delete(self, project, item, create_user):
        result = execute_action(
            create_user,
            project.workspace.slug,
            "archive_work_item",
            {"project_id": str(project.id), "identifier": str(item.id)},
        )
        assert "error" not in result, result
        item.refresh_from_db()
        assert item.archived_at is not None
        assert item.deleted_at is None

    @pytest.mark.django_db
    def test_delete_soft_deletes(self, project, item, create_user):
        result = execute_action(
            create_user,
            project.workspace.slug,
            "delete_work_item",
            {"project_id": str(project.id), "identifier": str(item.id)},
        )
        assert "error" not in result, result
        assert Issue.issue_objects.filter(pk=item.pk).exists() is False
        # It is recoverable in the database, which is why it is a soft delete.
        assert Issue.all_objects.filter(pk=item.pk).exists() is True

    @pytest.mark.django_db
    def test_a_stranger_cannot_touch_the_item(self, project, item):
        from plane.db.models import User

        outsider = User.objects.create(email="stranger@example.com", username="stranger")
        result = execute_action(
            outsider,
            project.workspace.slug,
            "delete_work_item",
            {"project_id": str(project.id), "identifier": str(item.id)},
        )
        assert "error" in result
        assert Issue.issue_objects.filter(pk=item.pk).exists() is True


@pytest.mark.contract
class TestBulkDestroy:
    """``archive_work_items`` / ``delete_work_items``: one card, one scope, every
    matching item archived or soft-deleted. They share the single-item logic, so
    archive stays reversible and delete stays a soft delete."""

    @pytest.mark.django_db
    def test_a_module_scope_archives_every_item_in_the_module(self, project, item, create_user):
        module = Module.objects.create(name="API", project=project, workspace=project.workspace)
        inside = Issue.objects.create(
            project=project, workspace=project.workspace, name="Inside", created_by=create_user
        )
        ModuleIssue.objects.create(module=module, issue=item, project=project, workspace=project.workspace)
        ModuleIssue.objects.create(module=module, issue=inside, project=project, workspace=project.workspace)
        outside = Issue.objects.create(
            project=project, workspace=project.workspace, name="Outside", created_by=create_user
        )

        result = execute_action(
            create_user,
            project.workspace.slug,
            "archive_work_items",
            {"project_id": str(project.id), "scope": {"module_ids": [str(module.id)]}},
        )
        assert "error" not in result, result
        assert result["archived"] == 2
        item.refresh_from_db()
        inside.refresh_from_db()
        outside.refresh_from_db()
        assert item.archived_at is not None and inside.archived_at is not None
        assert item.deleted_at is None and inside.deleted_at is None
        assert outside.archived_at is None

    @pytest.mark.django_db
    def test_a_module_scope_soft_deletes_every_item(self, project, item, create_user):
        module = Module.objects.create(name="API", project=project, workspace=project.workspace)
        inside = Issue.objects.create(
            project=project, workspace=project.workspace, name="Inside", created_by=create_user
        )
        ModuleIssue.objects.create(module=module, issue=item, project=project, workspace=project.workspace)
        ModuleIssue.objects.create(module=module, issue=inside, project=project, workspace=project.workspace)
        outside = Issue.objects.create(
            project=project, workspace=project.workspace, name="Outside", created_by=create_user
        )

        result = execute_action(
            create_user,
            project.workspace.slug,
            "delete_work_items",
            {"project_id": str(project.id), "scope": {"module_ids": [str(module.id)]}},
        )
        assert "error" not in result, result
        assert result["deleted"] == 2
        assert Issue.issue_objects.filter(pk=item.pk).exists() is False
        assert Issue.issue_objects.filter(pk=inside.pk).exists() is False
        assert Issue.all_objects.filter(pk=item.pk).exists() is True
        assert Issue.issue_objects.filter(pk=outside.pk).exists() is True

    @pytest.mark.django_db
    def test_explicit_identifiers_are_merged_with_the_scope(self, project, item, create_user):
        module = Module.objects.create(name="API", project=project, workspace=project.workspace)
        ModuleIssue.objects.create(module=module, issue=item, project=project, workspace=project.workspace)
        second = Issue.objects.create(
            project=project, workspace=project.workspace, name="Second", created_by=create_user
        )

        result = execute_action(
            create_user,
            project.workspace.slug,
            "delete_work_items",
            {
                "project_id": str(project.id),
                "identifiers": [str(second.id)],
                "scope": {"module_ids": [str(module.id)]},
            },
        )
        assert "error" not in result, result
        assert result["deleted"] == 2

    @pytest.mark.django_db
    def test_missing_items_are_reported(self, project, item, create_user):
        import uuid

        result = execute_action(
            create_user,
            project.workspace.slug,
            "delete_work_items",
            {"project_id": str(project.id), "identifiers": [str(item.id), str(uuid.uuid4())]},
        )
        assert "error" not in result, result
        assert result["deleted"] == 1
        assert len(result["missing"]) == 1

    @pytest.mark.django_db
    def test_nothing_to_delete_is_refused(self, project, create_user):
        result = execute_action(
            create_user,
            project.workspace.slug,
            "delete_work_items",
            {"project_id": str(project.id), "identifiers": []},
        )
        assert "error" in result

    @pytest.mark.django_db
    def test_an_unresolvable_scope_is_an_error(self, project, item, create_user):
        import uuid

        result = execute_action(
            create_user,
            project.workspace.slug,
            "delete_work_items",
            {"project_id": str(project.id), "scope": {"view_id": str(uuid.uuid4())}},
        )
        assert "error" in result

    @pytest.mark.django_db
    def test_a_stranger_cannot_bulk_delete(self, project, item):
        from plane.db.models import User

        outsider = User.objects.create(email="stranger-bulk@example.com", username="strangerbulk")
        result = execute_action(
            outsider,
            project.workspace.slug,
            "delete_work_items",
            {"project_id": str(project.id), "identifiers": [str(item.id)]},
        )
        assert "error" in result
        assert Issue.issue_objects.filter(pk=item.pk).exists() is True

    @pytest.mark.django_db
    def test_the_card_names_the_scope_with_a_count(self, project, item, create_user):
        module = Module.objects.create(name="API", project=project, workspace=project.workspace)
        inside = Issue.objects.create(
            project=project, workspace=project.workspace, name="Inside", created_by=create_user
        )
        ModuleIssue.objects.create(module=module, issue=item, project=project, workspace=project.workspace)
        ModuleIssue.objects.create(module=module, issue=inside, project=project, workspace=project.workspace)

        description = describe_action(
            create_user,
            project.workspace.slug,
            "delete_work_items",
            {"project_id": str(project.id), "scope": {"module_ids": [str(module.id)]}},
        )
        assert "Delete 2 work items" in description
        assert "CAP-" in description

    @pytest.mark.django_db
    def test_bulk_destroy_is_off_by_default(self, workspace):
        off = disabled_tools_for(workspace)
        assert "archive_work_items" in off
        assert "delete_work_items" in off
        assert "update_work_items" not in off


@pytest.mark.contract
class TestCreateWorkItems:
    @pytest.mark.django_db
    def test_separate_items_link_back_to_the_source(self, project, item, create_user):
        from plane.db.models import IssueRelation

        result = execute_action(
            create_user,
            project.workspace.slug,
            "create_work_items",
            {
                "project_id": str(project.id),
                "source_identifier": str(item.id),
                "items": [
                    {"name": "One"},
                    {"name": "Two", "priority": "high"},
                ],
            },
        )
        assert "error" not in result, result
        assert [entry["name"] for entry in result["created"]] == ["One", "Two"]
        created = Issue.issue_objects.filter(parent__isnull=True, name__in=["One", "Two"])
        assert created.count() == 2
        for child in created:
            assert "From CAP-" in child.description_html
            assert IssueRelation.objects.filter(
                issue=child, related_issue=item, relation_type="relates_to"
            ).exists()

    @pytest.mark.django_db
    def test_sub_items_are_nested_under_the_source(self, project, item, create_user):
        result = execute_action(
            create_user,
            project.workspace.slug,
            "create_work_items",
            {
                "project_id": str(project.id),
                "source_identifier": str(item.id),
                "mode": "sub_items",
                "items": [{"name": "Child one"}, {"name": "Child two"}],
            },
        )
        assert "error" not in result, result
        children = Issue.issue_objects.filter(parent=item)
        assert sorted(child.name for child in children) == ["Child one", "Child two"]

    @pytest.mark.django_db
    def test_sub_items_need_an_existing_source(self, project, create_user):
        result = execute_action(
            create_user,
            project.workspace.slug,
            "create_work_items",
            {"project_id": str(project.id), "mode": "sub_items", "items": [{"name": "X"}]},
        )
        assert "error" in result

    @pytest.mark.django_db
    def test_priority_and_real_state_are_applied(self, project, item, create_user):
        from plane.db.models import State, StateGroup

        state = State.objects.create(project=project, name="Doing", group=StateGroup.STARTED.value, color="#000")
        result = execute_action(
            create_user,
            project.workspace.slug,
            "create_work_items",
            {
                "project_id": str(project.id),
                "items": [{"name": "Prioritised", "priority": "urgent", "state_id": str(state.id)}],
            },
        )
        assert "error" not in result, result
        child = Issue.issue_objects.get(name="Prioritised")
        assert child.priority == "urgent"
        assert str(child.state_id) == str(state.id)

    @pytest.mark.django_db
    def test_an_invented_state_falls_back_to_default(self, project, create_user):
        result = execute_action(
            create_user,
            project.workspace.slug,
            "create_work_items",
            {
                "project_id": str(project.id),
                "items": [{"name": "No state", "state_id": "00000000-0000-0000-0000-000000000000"}],
            },
        )
        assert "error" not in result, result
        assert Issue.issue_objects.filter(name="No state").exists()

    @pytest.mark.django_db
    def test_an_invalid_item_reports_and_keeps_the_rest(self, project, item, create_user):
        result = execute_action(
            create_user,
            project.workspace.slug,
            "create_work_items",
            {
                "project_id": str(project.id),
                "source_identifier": str(item.id),
                "items": [{"name": "Good"}, {"name": "   "}],
            },
        )
        assert "error" not in result, result
        assert [entry["name"] for entry in result["created"]] == ["Good"]

    def _vault_file(self, project, create_user, name="tenancy.md"):
        asset = FileAsset.objects.create(
            attributes={"name": name, "type": "text/markdown", "size": 10},
            asset=f"tests/{name}",
            size=10,
            user=create_user,
            created_by=create_user,
            entity_type=FileAsset.EntityTypeContext.PROJECT_VAULT,
            project=project,
            workspace=project.workspace,
            is_uploaded=True,
        )
        return ProjectVaultFile.objects.create(
            project=project, workspace=project.workspace, asset=asset, folder=None, name=name
        )

    @pytest.mark.django_db
    def test_items_from_a_document_are_linked_back_and_filed_under_modules(self, project, create_user):
        module = Module.objects.create(name="Membership", project=project, workspace=project.workspace)
        self._vault_file(project, create_user)

        result = execute_action(
            create_user,
            project.workspace.slug,
            "create_work_items",
            {
                "project_id": str(project.id),
                "vault_path": "/tenancy.md",
                "items": [
                    {"name": "Send invites", "module_id": str(module.id)},
                    {"name": "Review roles"},
                ],
            },
        )

        assert "error" not in result, result
        assert sorted(entry["name"] for entry in result["created"]) == ["Review roles", "Send invites"]
        by_name = {entry["name"]: entry for entry in result["created"]}
        filed = Issue.issue_objects.get(pk=by_name["Send invites"]["id"])
        assert ModuleIssue.objects.filter(module=module, issue=filed).exists()
        assert "From the document" in filed.description_html
        assert "tenancy.md" in filed.description_html
        assert 'href="/' in filed.description_html
        # The item without a module is still created and back-linked.
        unfiled = Issue.issue_objects.get(pk=by_name["Review roles"]["id"])
        assert "From the document" in unfiled.description_html
        assert "tenancy.md" in unfiled.description_html
        assert not ModuleIssue.objects.filter(issue=unfiled).exists()

    @pytest.mark.django_db
    def test_document_id_origin_resolves_to_the_same_document(self, project, create_user):
        file = self._vault_file(project, create_user)

        result = execute_action(
            create_user,
            project.workspace.slug,
            "create_work_items",
            {
                "project_id": str(project.id),
                "document_id": str(file.id),
                "items": [{"name": "One"}],
            },
        )

        assert "error" not in result, result
        child = Issue.issue_objects.get(name="One")
        assert "From the document" in child.description_html
        assert "tenancy.md" in child.description_html
        assert 'href="/' in child.description_html

    @pytest.mark.django_db
    def test_a_missing_document_is_an_error(self, project, create_user):
        result = execute_action(
            create_user,
            project.workspace.slug,
            "create_work_items",
            {
                "project_id": str(project.id),
                "vault_path": "/missing.md",
                "items": [{"name": "One"}],
            },
        )
        assert "error" in result

    @pytest.mark.django_db
    def test_an_unknown_module_warns_and_keeps_the_item(self, project, create_user):
        result = execute_action(
            create_user,
            project.workspace.slug,
            "create_work_items",
            {
                "project_id": str(project.id),
                "items": [{"name": "One", "module_id": "00000000-0000-0000-0000-000000000000"}],
            },
        )
        assert "error" not in result, result
        assert result["created"][0]["warning"] == "Work item created, but the module was not found"
        assert Issue.issue_objects.filter(name="One").exists()

    def _chat_attachment(self, project, user, name="architecture.md"):
        return FileAsset.objects.create(
            attributes={"name": name, "type": "text/markdown", "size": 10},
            asset="tests/architecture.md",
            size=10,
            user=user,
            created_by=user,
            entity_type=FileAsset.EntityTypeContext.COPILOT_ATTACHMENT,
            workspace=project.workspace,
            is_uploaded=True,
        )

    @staticmethod
    def _storage(monkeypatch):
        class _Storage:
            def __init__(self, request=None):
                pass

            def get_object_content(self, name):
                return b"# Architecture\n\nMembers own invitations."

        monkeypatch.setattr("plane.settings.storage.S3Storage", _Storage)

    @pytest.mark.django_db
    def test_items_from_a_chat_attachment_are_linked_back(self, project, create_user, monkeypatch):
        attachment = self._chat_attachment(project, create_user)
        self._storage(monkeypatch)

        result = execute_action(
            create_user,
            project.workspace.slug,
            "create_work_items",
            {
                "project_id": str(project.id),
                "attachment_id": str(attachment.id),
                "items": [{"name": "One"}, {"name": "Two"}],
            },
        )

        assert "error" not in result, result
        children = Issue.issue_objects.filter(name__in=["One", "Two"])
        assert children.count() == 2
        for child in children:
            # No dead "From the chat attachment …" text line.
            assert "From the chat attachment" not in child.description_html
            assert child.parent_id is None
            # The source file is copied onto the item as a real attachment.
            assert FileAsset.objects.filter(
                issue=child, entity_type=FileAsset.EntityTypeContext.ISSUE_ATTACHMENT
            ).count() == 1
        # Each result entry tells the model what provenance was added.
        for entry in result["created"]:
            assert entry["provenance"] == "attachment"
            assert entry["attachment"] == "architecture.md"

    @pytest.mark.django_db
    def test_source_chat_with_attachment_id_is_accepted(self, project, create_user, monkeypatch):
        attachment = self._chat_attachment(project, create_user, name="stack-decisions.html")
        self._storage(monkeypatch)

        result = execute_action(
            create_user,
            project.workspace.slug,
            "create_work_items",
            {
                "project_id": str(project.id),
                "source": "chat",
                "attachment_id": str(attachment.id),
                "items": [{"name": "One"}],
            },
        )

        assert "error" not in result, result
        child = Issue.issue_objects.get(name="One")
        assert "From the chat attachment" not in child.description_html
        assert FileAsset.objects.filter(
            issue=child, entity_type=FileAsset.EntityTypeContext.ISSUE_ATTACHMENT
        ).count() == 1
        assert result["created"][0]["provenance"] == "attachment"
        assert result["created"][0]["attachment"] == "stack-decisions.html"

    @pytest.mark.django_db
    def test_a_failed_attachment_copy_still_creates_the_item(self, project, create_user, monkeypatch):
        attachment = self._chat_attachment(project, create_user)
        self._storage(monkeypatch)

        # The copy step fails (e.g. the stored file is gone), but the item must
        # still be created and the failure reported on that item's entry.
        monkeypatch.setattr(
            "plane.utils.copilot_attachment.attachment_asset",
            lambda user, slug, attachment_id: {"error": "The stored file could not be found."},
        )

        result = execute_action(
            create_user,
            project.workspace.slug,
            "create_work_items",
            {
                "project_id": str(project.id),
                "attachment_id": str(attachment.id),
                "items": [{"name": "One"}],
            },
        )

        assert "error" not in result, result
        child = Issue.issue_objects.get(name="One")
        assert "From the chat attachment" not in child.description_html
        assert not FileAsset.objects.filter(
            issue=child, entity_type=FileAsset.EntityTypeContext.ISSUE_ATTACHMENT
        ).exists()
        assert result["created"][0]["provenance"] == "attachment_failed"
        assert "stored file" in result["created"][0]["warning"]

    @pytest.mark.django_db
    def test_a_missing_chat_attachment_is_refused(self, project, create_user):
        result = execute_action(
            create_user,
            project.workspace.slug,
            "create_work_items",
            {
                "project_id": str(project.id),
                "attachment_id": "00000000-0000-0000-0000-000000000000",
                "items": [{"name": "One"}],
            },
        )
        assert "error" in result

    @pytest.mark.django_db
    def test_someone_elses_chat_attachment_is_refused(self, project, create_user, monkeypatch):
        from plane.db.models import User

        other = User.objects.create(email="tools-other@example.com", username="tools-other")
        attachment = self._chat_attachment(project, other, name="private.md")
        self._storage(monkeypatch)

        result = execute_action(
            create_user,
            project.workspace.slug,
            "create_work_items",
            {
                "project_id": str(project.id),
                "attachment_id": str(attachment.id),
                "items": [{"name": "One"}],
            },
        )
        assert "error" in result

    @pytest.mark.django_db
    def test_conflicting_origins_are_rejected(self, project, item, create_user):
        result = execute_action(
            create_user,
            project.workspace.slug,
            "create_work_items",
            {
                "project_id": str(project.id),
                "source_identifier": str(item.id),
                "attachment_id": "00000000-0000-0000-0000-000000000000",
                "items": [{"name": "One"}],
            },
        )
        assert "error" in result
        assert "exactly one origin" in result["error"]

    @pytest.mark.django_db
    def test_source_chat_without_attachment_id_is_refused(self, project, create_user):
        result = execute_action(
            create_user,
            project.workspace.slug,
            "create_work_items",
            {
                "project_id": str(project.id),
                "source": "chat",
                "items": [{"name": "One"}],
            },
        )
        assert "error" in result
        assert "attachment_id" in result["error"]

    @pytest.mark.django_db
    def test_the_card_names_the_attachment_for_a_chat_origin(self, project, create_user):
        attachment = self._chat_attachment(project, create_user)

        label = describe_action(
            create_user,
            project.workspace.slug,
            "create_work_items",
            {"items": [{}, {}], "attachment_id": str(attachment.id)},
        )

        assert label == "Create 2 work item(s) from architecture.md"
