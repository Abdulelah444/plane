# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Reduce a document to candidate modules and tasks."""

import pytest

from plane.utils.copilot_document_structure import extract_document_structure
from plane.utils.copilot_tasks_table import tasks_of_block
from plane.utils.copilot_text import markdown_of_html


@pytest.mark.unit
class TestExtractDocumentStructure:
    def test_headings_become_nested_modules(self):
        markdown = markdown_of_html(
            "<h1>Architecture</h1><p>Overview of the system.</p>"
            "<h2>Tenancy</h2><p>How tenants are isolated.</p>"
            "<h2>Billing</h2><p>How usage is charged.</p>"
        )
        result = extract_document_structure(markdown)
        assert [module["title"] for module in result["modules"]] == ["Architecture"]
        assert result["modules"][0]["summary"] == "Overview of the system."
        children = result["modules"][0]["children"]
        assert [child["title"] for child in children] == ["Tenancy", "Billing"]
        assert children[0]["summary"] == "How tenants are isolated."

    def test_bullets_under_a_heading_become_tasks(self):
        markdown = markdown_of_html(
            "<h2>Tenancy</h2><p>Isolation.</p>"
            "<ul><li>Create the module folder</li><li>Store memberships</li></ul>"
        )
        result = extract_document_structure(markdown)
        assert [task["title"] for task in result["tasks"]] == [
            "Create the module folder",
            "Store memberships",
        ]
        assert all(task["module"] == "Tenancy" for task in result["tasks"])

    def test_a_summary_skips_bullets_and_nested_headings(self):
        markdown = markdown_of_html(
            "<h2>Tenancy</h2>"
            "<ul><li>First bullet</li></ul>"
            "<p>The real summary.</p>"
        )
        result = extract_document_structure(markdown)
        assert result["modules"][0]["summary"] == "The real summary."

    def test_a_tasks_table_adds_rows_as_tasks(self):
        block = {
            "kind": "dataTable",
            "role": "tasks",
            "rowIdPrefix": "T",
            "columns": [
                {"key": "task", "label": "Task"},
                {"key": "done_when", "label": "Done when"},
            ],
            "rows": [
                {"id": "T1", "cells": ["Create the folder", "folder_exists"]},
                {"id": "T2", "cells": ["Store memberships", "member_is_stored"]},
            ],
        }
        result = extract_document_structure("", block)
        assert [task["title"] for task in result["tasks"]] == [
            "Create the folder",
            "Store memberships",
        ]
        assert result["tasks"][0]["row"] == "T1"
        assert result["tasks"][0]["done_when"] == "folder_exists"

    def test_an_empty_document_yields_empty_structure(self):
        result = extract_document_structure("")
        assert result == {"modules": [], "tasks": []}


@pytest.mark.unit
class TestTasksOfBlock:
    def test_a_missing_block_yields_no_tasks(self):
        assert tasks_of_block(None) == []

    def test_a_row_without_a_task_cell_is_skipped(self):
        block = {
            "columns": [{"key": "task"}],
            "rows": [
                {"id": "T1", "cells": [""]},
                {"id": "T2", "cells": ["Real task"]},
            ],
        }
        assert [task["title"] for task in tasks_of_block(block)] == ["Real task"]