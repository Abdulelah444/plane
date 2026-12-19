# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The copilot's document-structure read: headings to modules, bullets to tasks."""

import json
import uuid

import pytest

from plane.db.models import Issue, Project, ProjectMember, User
from plane.utils.ai_copilot import ALL_TOOLS, READ_TOOLS, run_read_tool

TASKS_BLOCK = {
    "kind": "dataTable",
    "role": "tasks",
    "rowIdPrefix": "T",
    "title": "Tasks",
    "columns": [
        {"key": "task", "label": "Task"},
        {"key": "done_when", "label": "Done when"},
    ],
    "rows": [
        {"id": "T1", "cells": ["Create the module folder", "folder_exists"]},
        {"id": "T2", "cells": ["Store memberships", "member_is_stored"]},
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
    project = Project.objects.create(name="Arch", identifier="ARC", workspace=workspace)
    ProjectMember.objects.create(workspace=workspace, project=project, member=create_user, role=20, is_active=True)
    return project


@pytest.fixture
def stranger():
    return User.objects.create(email="stranger-struct@example.com", username=f"stranger-struct-{uuid.uuid4().hex[:6]}")


@pytest.mark.unit
class TestToolRegistry:
    def test_it_is_a_read_tool(self):
        assert "extract_document_structure" in READ_TOOLS
        assert "extract_document_structure" in ALL_TOOLS


@pytest.mark.contract
class TestExtractDocumentStructure:
    @pytest.mark.django_db
    def test_headings_become_modules_and_bullets_become_tasks(self, project, create_user):
        issue = Issue.objects.create(
            project=project,
            workspace=project.workspace,
            name="Architecture",
            description_html=(
                "<h1>Architecture</h1><p>Overview of the system.</p>"
                "<h2>Tenancy</h2><p>How tenants are isolated.</p>"
                "<ul><li>Create the module folder</li><li>Store memberships</li></ul>"
            ),
            created_by=create_user,
        )
        result = run_read_tool(
            create_user,
            project.workspace.slug,
            "extract_document_structure",
            {"project_id": str(project.id), "identifier": str(issue.id)},
        )
        assert "error" not in result, result
        assert [module["title"] for module in result["modules"]] == ["Architecture"]
        assert result["modules"][0]["summary"] == "Overview of the system."
        children = result["modules"][0]["children"]
        assert [child["title"] for child in children] == ["Tenancy"]
        assert [task["title"] for task in result["tasks"]] == [
            "Create the module folder",
            "Store memberships",
        ]
        assert all(task["module"] == "Tenancy" for task in result["tasks"])

    @pytest.mark.django_db
    def test_a_tasks_table_adds_rows_as_tasks(self, project, create_user):
        issue = Issue.objects.create(
            project=project,
            workspace=project.workspace,
            name="Plan",
            description_html=_block_html(TASKS_BLOCK),
            created_by=create_user,
        )
        result = run_read_tool(
            create_user,
            project.workspace.slug,
            "extract_document_structure",
            {"project_id": str(project.id), "identifier": str(issue.id)},
        )
        assert "error" not in result, result
        assert [task["title"] for task in result["tasks"]] == [
            "Create the module folder",
            "Store memberships",
        ]
        assert result["tasks"][0]["row"] == "T1"
        assert result["tasks"][0]["done_when"] == "folder_exists"

    @pytest.mark.django_db
    def test_a_missing_work_item_is_not_found(self, project, create_user):
        result = run_read_tool(
            create_user,
            project.workspace.slug,
            "extract_document_structure",
            {"project_id": str(project.id), "identifier": str(uuid.uuid4())},
        )
        assert "error" in result

    @pytest.mark.django_db
    def test_a_stranger_cannot_read(self, project, stranger):
        result = run_read_tool(
            stranger,
            project.workspace.slug,
            "extract_document_structure",
            {"project_id": str(project.id), "identifier": str(uuid.uuid4())},
        )
        assert "error" in result

    @pytest.mark.django_db
    def test_no_source_is_a_clear_error(self, project, create_user):
        result = run_read_tool(
            create_user,
            project.workspace.slug,
            "extract_document_structure",
            {"project_id": str(project.id)},
        )
        assert "error" in result
        assert "identifier" in result["error"]