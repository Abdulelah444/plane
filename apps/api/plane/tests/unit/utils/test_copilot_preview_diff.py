# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Readable before/after diffs for update proposals.

``preview_diff`` turns a proposed ``update_work_item``/``update_work_items`` into
per-item rows of ``{field, before, after}`` using names a person recognises
(state names, member names, label names, module/cycle names) — never raw UUIDs.
These tests pin the shape: single vs bulk, name resolution, text diffs for the
description, and the per-item cap on bulk previews.
"""

import pytest

from plane.db.models import Issue, Label, Project, ProjectMember, State
from plane.utils.copilot_diff import BULK_DIFF_ITEM_CAP, preview_diff


@pytest.fixture
def project(workspace, create_user):
    project = Project.objects.create(name="Cap", identifier="CAP", workspace=workspace)
    ProjectMember.objects.create(workspace=workspace, project=project, member=create_user, role=20, is_active=True)
    return project


def _state(project, name="Backlog", group="backlog"):
    return State.objects.create(name=name, project=project, workspace=project.workspace, group=group)


@pytest.mark.django_db
class TestPreviewDiff:
    def test_single_update_resolves_names_not_uuids(self, project, create_user):
        default = _state(project, "Backlog")
        in_progress = _state(project, "In Progress", group="started")
        issue = Issue.objects.create(
            project=project,
            workspace=project.workspace,
            name="Tenancy plan",
            state=default,
            priority="medium",
            description_html="<p>Before text</p>",
            created_by=create_user,
        )

        diff = preview_diff(
            create_user,
            project.workspace.slug,
            "update_work_item",
            {
                "project_id": str(project.id),
                "identifier": str(issue.id),
                "priority": "high",
                "state_id": str(in_progress.id),
                "description_html": "<p>After text</p>",
            },
        )

        assert diff["tool"] == "update_work_item"
        assert len(diff["items"]) == 1
        fields = {row["field"]: row for row in diff["items"][0]["fields"]}
        # Names, not UUIDs.
        assert fields["priority"]["before"] == "medium"
        assert fields["priority"]["after"] == "high"
        assert fields["state"]["before"] == "Backlog"
        assert fields["state"]["after"] == "In Progress"
        # Description is a plain-text pair.
        assert fields["description"]["before"].strip() == "Before text"
        assert fields["description"]["after"].strip() == "After text"
        assert fields["description"]["is_text"] is True

    def test_unchanged_values_are_dropped(self, project, create_user):
        default = _state(project, "Backlog")
        issue = Issue.objects.create(
            project=project,
            workspace=project.workspace,
            name="Tenancy plan",
            state=default,
            priority="high",
            created_by=create_user,
        )

        # Proposing the current priority is a no-op and must not appear.
        diff = preview_diff(
            create_user,
            project.workspace.slug,
            "update_work_item",
            {"project_id": str(project.id), "identifier": str(issue.id), "priority": "high"},
        )

        assert diff["items"] == []

    def test_bulk_diff_lists_per_item_rows_and_a_count(self, project, create_user):
        default = _state(project, "Backlog")
        issues = [
            Issue.objects.create(
                project=project,
                workspace=project.workspace,
                name=f"Item {index}",
                state=default,
                priority="medium",
                created_by=create_user,
            )
            for index in range(2)
        ]

        diff = preview_diff(
            create_user,
            project.workspace.slug,
            "update_work_items",
            {
                "project_id": str(project.id),
                "identifiers": [str(issue.id) for issue in issues],
                "priority": "high",
            },
        )

        assert diff["tool"] == "update_work_items"
        assert diff["count"] == 2
        assert len(diff["items"]) == 2
        for item in diff["items"]:
            assert item["fields"] == [{"field": "priority", "before": "medium", "after": "high"}]

    def test_bulk_preview_caps_items_and_reports_the_full_count(self, project, create_user):
        default = _state(project, "Backlog")
        total = BULK_DIFF_ITEM_CAP + 7
        issues = [
            Issue.objects.create(
                project=project,
                workspace=project.workspace,
                name=f"Item {index}",
                state=default,
                priority="low",
                created_by=create_user,
            )
            for index in range(total)
        ]

        diff = preview_diff(
            create_user,
            project.workspace.slug,
            "update_work_items",
            {
                "project_id": str(project.id),
                "identifiers": [str(issue.id) for issue in issues],
                "priority": "urgent",
            },
        )

        assert diff["count"] == total
        assert len(diff["items"]) == BULK_DIFF_ITEM_CAP

    def test_labels_resolve_to_names(self, project, create_user):
        default = _state(project, "Backlog")
        issue = Issue.objects.create(
            project=project,
            workspace=project.workspace,
            name="Tenancy plan",
            state=default,
            created_by=create_user,
        )
        label = Label.objects.create(project=project, workspace=project.workspace, name="bug")

        diff = preview_diff(
            create_user,
            project.workspace.slug,
            "update_work_item",
            {"project_id": str(project.id), "identifier": str(issue.id), "label_ids": [str(label.id)]},
        )

        fields = {row["field"]: row for row in diff["items"][0]["fields"]}
        assert fields["labels"]["before"] == ""
        assert fields["labels"]["after"] == "bug"

    def test_unknown_tool_returns_empty(self, project, create_user):
        assert (
            preview_diff(create_user, project.workspace.slug, "create_work_item", {"project_id": str(project.id)}) == {}
        )

    @pytest.mark.parametrize("ref_kind", ["identifier", "lowercase_identifier"])
    def test_identifier_provided_as_project_id_does_not_crash(self, project, create_user, ref_kind):
        """The model passes "OWNIT", not the UUID; the preview must still resolve.

        ``project_id`` is a UUIDField, so filtering on the identifier used to
        raise ``ValidationError: ['"CAP" is not a valid UUID.']`` and kill the
        turn. The preview now resolves the project defensively, exactly as the
        write path does.
        """
        default = _state(project, "Backlog")
        issue = Issue.objects.create(
            project=project,
            workspace=project.workspace,
            name="Tenancy plan",
            state=default,
            priority="medium",
            created_by=create_user,
        )
        ref = project.identifier if ref_kind == "identifier" else project.identifier.lower()

        diff = preview_diff(
            create_user,
            project.workspace.slug,
            "update_work_item",
            {"project_id": ref, "identifier": str(issue.id), "priority": "high"},
        )

        assert diff["tool"] == "update_work_item"
        assert diff["count"] == 1
        fields = {row["field"]: row for row in diff["items"][0]["fields"]}
        assert fields["priority"] == {"field": "priority", "before": "medium", "after": "high"}

    def test_identifier_scoped_bulk_update_does_not_crash(self, project, create_user):
        default = _state(project, "Backlog")
        issues = [
            Issue.objects.create(
                project=project,
                workspace=project.workspace,
                name=f"Item {index}",
                state=default,
                priority="low",
                created_by=create_user,
            )
            for index in range(2)
        ]

        diff = preview_diff(
            create_user,
            project.workspace.slug,
            "update_work_items",
            {
                "project_id": project.identifier,
                "identifiers": [str(issue.id) for issue in issues],
                "priority": "high",
            },
        )

        assert diff["count"] == 2
        assert len(diff["items"]) == 2

    def test_unknown_project_returns_empty_not_an_error(self, project, create_user):
        issue = Issue.objects.create(
            project=project,
            workspace=project.workspace,
            name="Tenancy plan",
            created_by=create_user,
        )

        assert (
            preview_diff(
                create_user,
                project.workspace.slug,
                "update_work_item",
                {"project_id": "NOPE", "identifier": str(issue.id), "priority": "high"},
            )
            == {}
        )


@pytest.mark.django_db
class TestRestoreDescriptionPreview:
    """A description revert previews as the same text diff as an update.

    The card shows the live body against the saved version's body plus where
    that version came from, so an overwrite is never approved unseen. A version
    the restore itself would refuse gets no preview rather than a false one.
    """

    def _item(self, project, create_user, html="<p>Current body</p>"):
        return Issue.objects.create(
            project=project,
            workspace=project.workspace,
            name="Tenancy plan",
            description_html=html,
            description_stripped="Current body",
            created_by=create_user,
        )

    def _version(self, project, item, create_user, html="<p>The old tenancy plan</p>"):
        from plane.db.models import IssueDescriptionVersion

        return IssueDescriptionVersion.objects.create(
            project=project,
            workspace=project.workspace,
            issue=item,
            owned_by=create_user,
            description_html=html,
        )

    def test_revert_previews_the_current_body_against_the_version(self, project, create_user):
        item = self._item(project, create_user)
        version = self._version(project, item, create_user)

        diff = preview_diff(
            create_user,
            project.workspace.slug,
            "restore_work_item_description",
            {"project_id": str(project.id), "identifier": str(item.id), "version_id": str(version.id)},
        )

        assert diff["tool"] == "restore_work_item_description"
        assert diff["count"] == 1
        assert len(diff["items"]) == 1
        # The item is named by its identifier, never its UUID.
        assert diff["items"][0]["identifier"].startswith("CAP-")
        assert str(item.id) not in diff["items"][0]["identifier"]

        fields = {row["field"]: row for row in diff["items"][0]["fields"]}
        # The prose row is a text diff: current body before, restored body after.
        assert fields["description"]["is_text"] is True
        assert fields["description"]["before"].strip() == "Current body"
        assert fields["description"]["after"].strip() == "The old tenancy plan"
        # The provenance row names who saved the version, and the card promises
        # the current body is captured before the overwrite.
        assert fields["restoring from"]["after"].startswith("version saved ")
        assert fields["saved by"]["after"] == (create_user.display_name or create_user.email)
        assert fields["current description"]["after"] == "saved as a new version first"

    def test_a_version_of_another_item_gets_no_preview(self, project, create_user):
        item = self._item(project, create_user)
        other = Issue.objects.create(
            project=project,
            workspace=project.workspace,
            name="Other",
            created_by=create_user,
        )
        foreign = self._version(project, other, create_user, html="<p>Not your version</p>")

        assert (
            preview_diff(
                create_user,
                project.workspace.slug,
                "restore_work_item_description",
                {"project_id": str(project.id), "identifier": str(item.id), "version_id": str(foreign.id)},
            )
            == {}
        )

    def test_a_missing_or_malformed_version_gets_no_preview(self, project, create_user):
        item = self._item(project, create_user)
        for version_id in ("not-a-uuid", "00000000-0000-0000-0000-000000000000"):
            assert (
                preview_diff(
                    create_user,
                    project.workspace.slug,
                    "restore_work_item_description",
                    {"project_id": str(project.id), "identifier": str(item.id), "version_id": version_id},
                )
                == {}
            )

    def test_the_preview_matches_what_the_restore_writes(self, project, create_user):
        from plane.utils.ai_copilot import execute_action
        from plane.utils.copilot_text import markdown_of_html

        item = self._item(project, create_user)
        version = self._version(project, item, create_user, html="<p>The <strong>old</strong> plan</p>")
        args = {"project_id": str(project.id), "identifier": str(item.id), "version_id": str(version.id)}

        preview = preview_diff(create_user, project.workspace.slug, "restore_work_item_description", args)
        promised = {row["field"]: row for row in preview["items"][0]["fields"]}["description"]["after"]

        result = execute_action(create_user, project.workspace.slug, "restore_work_item_description", args)
        assert "error" not in result, result
        item.refresh_from_db()
        assert markdown_of_html(item.description_html) == promised
