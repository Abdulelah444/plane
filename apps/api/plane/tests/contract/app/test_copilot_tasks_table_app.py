# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Create work items from a tasks table, as the Copilot does it."""

import json

import pytest

from plane.db.models import Issue, IssueRelation, Project, ProjectMember
from plane.utils.copilot_tasks_table import create_from_tasks_table, read_tasks_block

TASKS_BLOCK = {
    "kind": "dataTable",
    "role": "tasks",
    "rowIdPrefix": "T",
    "title": "Tasks",
    "columns": [
        {"key": "task", "label": "Task"},
        {"key": "depends_on", "label": "Depends on"},
        {"key": "done_when", "label": "Done when"},
    ],
    "rows": [
        {"id": "T1", "cells": ["Create the module folder", "", "folder_exists"]},
        {"id": "T2", "cells": ["Store memberships", "T1", "member_is_stored"]},
        {"id": "T3", "cells": ["Accept an invitation", "T2", "invitation_accepted"]},
    ],
}


def _block_html(block: dict) -> str:
    data = json.dumps(block).replace('"', "&quot;")
    return (
        f'<div data-block="true" data-block-kind="dataTable" data-block-id="blk-tasks" '
        f'data-block-data="{data}"><div class="data-block-fallback"></div></div>'
    )


@pytest.fixture
def project(workspace, create_user):
    project = Project.objects.create(name="Tasks", identifier="TAS", workspace=workspace)
    ProjectMember.objects.create(workspace=workspace, project=project, member=create_user, role=20, is_active=True)
    return project


@pytest.fixture
def parent(project, create_user):
    return Issue.objects.create(
        project=project,
        workspace=project.workspace,
        name="Tenancy plan",
        description_html=_block_html(TASKS_BLOCK),
        created_by=create_user,
    )


@pytest.mark.contract
class TestReadTasksBlock:
    @pytest.mark.django_db
    def test_it_finds_the_tasks_table(self, parent):
        block = read_tasks_block(parent)
        assert block is not None
        assert block["role"] == "tasks"
        assert len(block["rows"]) == 3

    @pytest.mark.django_db
    def test_it_finds_the_block_by_id(self, parent):
        assert read_tasks_block(parent, "blk-tasks")["kind"] == "dataTable"

    @pytest.mark.django_db
    def test_an_unknown_block_id_returns_nothing(self, parent):
        assert read_tasks_block(parent, "nope") is None

    @pytest.mark.django_db
    def test_a_document_without_a_tasks_table_returns_nothing(self, project, create_user):
        plain = Issue.objects.create(
            project=project,
            workspace=project.workspace,
            name="No table",
            description_html="<p>Just prose.</p>",
            created_by=create_user,
        )
        assert read_tasks_block(plain) is None


@pytest.mark.contract
class TestCreateFromTasksTable:
    @pytest.mark.django_db
    def test_one_sub_item_per_row(self, project, parent, create_user):
        result = create_from_tasks_table(create_user, project.workspace.slug, project, parent)

        assert "error" not in result, result
        assert len(result["created"]) == 3
        children = Issue.issue_objects.filter(parent=parent)
        assert children.count() == 3
        assert sorted(child.name for child in children) == [
            "Accept an invitation",
            "Create the module folder",
            "Store memberships",
        ]

    @pytest.mark.django_db
    def test_each_child_records_its_row(self, project, parent, create_user):
        create_from_tasks_table(create_user, project.workspace.slug, project, parent)
        child = Issue.issue_objects.get(parent=parent, name="Store memberships")
        assert 'data-from-row="T2"' in child.description_html
        # The row's "done when" is carried into the child.
        assert "member_is_stored" in child.description_html

    @pytest.mark.django_db
    def test_dependencies_become_relations(self, project, parent, create_user):
        result = create_from_tasks_table(create_user, project.workspace.slug, project, parent)

        # T2 depends on T1 and T3 depends on T2: two relation edges.
        assert result["relations"] == 2
        assert IssueRelation.objects.filter(project=project).count() == 2
        assert IssueRelation.objects.filter(relation_type="blocked_by").count() == 2

    @pytest.mark.django_db
    def test_running_it_again_creates_nothing_new(self, project, parent, create_user):
        first = create_from_tasks_table(create_user, project.workspace.slug, project, parent)
        second = create_from_tasks_table(create_user, project.workspace.slug, project, parent)

        assert len(first["created"]) == 3
        assert second["created"] == []
        assert sorted(second["already_present"]) == ["T1", "T2", "T3"]
        assert Issue.issue_objects.filter(parent=parent).count() == 3
        # And it does not duplicate the relations either.
        assert second["relations"] == 0

    @pytest.mark.django_db
    def test_a_table_with_no_rows_creates_nothing(self, project, create_user):
        empty = {**TASKS_BLOCK, "rows": []}
        parent = Issue.objects.create(
            project=project,
            workspace=project.workspace,
            name="Empty plan",
            description_html=_block_html(empty),
            created_by=create_user,
        )
        result = create_from_tasks_table(create_user, project.workspace.slug, project, parent)
        assert result["created"] == []

    @pytest.mark.django_db
    def test_a_missing_table_is_a_clear_error(self, project, create_user):
        parent = Issue.objects.create(
            project=project,
            workspace=project.workspace,
            name="No table",
            description_html="<p>prose</p>",
            created_by=create_user,
        )
        result = create_from_tasks_table(create_user, project.workspace.slug, project, parent)
        assert "error" in result
        assert "tasks table" in result["error"]

    @pytest.mark.django_db
    def test_a_row_without_a_task_cell_is_skipped(self, project, create_user):
        block = {
            **TASKS_BLOCK,
            "rows": [
                {"id": "T1", "cells": ["", "", ""]},
                {"id": "T2", "cells": ["Real task", "", ""]},
            ],
        }
        parent = Issue.objects.create(
            project=project,
            workspace=project.workspace,
            name="Plan",
            description_html=_block_html(block),
            created_by=create_user,
        )
        result = create_from_tasks_table(create_user, project.workspace.slug, project, parent)
        assert [item["row"] for item in result["created"]] == ["T2"]

    @pytest.mark.django_db
    def test_a_dependency_on_an_unknown_row_is_ignored(self, project, create_user):
        block = {
            **TASKS_BLOCK,
            "rows": [{"id": "T1", "cells": ["Only task", "T9", ""]}],
        }
        parent = Issue.objects.create(
            project=project,
            workspace=project.workspace,
            name="Plan",
            description_html=_block_html(block),
            created_by=create_user,
        )
        result = create_from_tasks_table(create_user, project.workspace.slug, project, parent)
        assert len(result["created"]) == 1
        assert result["relations"] == 0
