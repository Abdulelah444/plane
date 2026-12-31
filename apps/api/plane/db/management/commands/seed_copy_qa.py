# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Idempotent seed for the page-copy QA run.

Creates one page on top of ``seed_vault_local`` whose body holds every node the
copy path must serialise: a heading, a paragraph with bold/italic, a list, a
plain table, a templated section, a cards data block, a data-table data block,
a comment highlight and a comment spot. Selecting all and copying that page is
what reproduces the "copy gives blank space" bug (the selection-context walk
crashed on a full-document selection over a data block, the error boundary
destroyed the editor, and the copy then wrote nothing).

Safe to re-run: the page is found by name and only created when missing.
"""

import json

from django.core.management.base import BaseCommand, CommandError

from plane.db.models import Page, Project, ProjectPage, User, Workspace

PAGE_NAME = "Copy test page"

CARDS_DATA = {
    "kind": "cards",
    "title": "Requests",
    "cards": [
        {"id": "R1", "title": "Create an invitation", "fields": [{"key": "who", "label": "Who may call", "value": "Admin"}]},
    ],
}

TABLE_DATA = {
    "kind": "dataTable",
    "title": "Tasks",
    "rowIdPrefix": "T",
    "columns": [{"key": "task", "label": "Task"}, {"key": "dep", "label": "Depends on"}],
    "rows": [{"id": "T1", "cells": ["Create the module folder", ""]}],
}


def _esc(value: str) -> str:
    return value.replace("&", "&amp;").replace('"', "&quot;")


def _page_html() -> str:
    return (
        "<h1>Copy test page</h1>"
        "<p>First paragraph with <strong>bold</strong> and <em>italic</em> text.</p>"
        "<ul><li>item one</li><li>item two</li></ul>"
        "<table><thead><tr><th>Col A</th><th>Col B</th></tr></thead>"
        "<tbody><tr><td>cell1</td><td>cell2</td></tr></tbody></table>"
        '<section data-template-section="true" data-template-id="tpl-1" data-section-id="sec-1" data-status="empty">'
        "<h2>Template section heading</h2><p>Template section body text.</p></section>"
        f'<div data-block="true" data-block-kind="cards" data-block-id="blk-1" data-block-data="{_esc(json.dumps(CARDS_DATA))}">'
        '<div class="data-block-fallback" data-parsed="false"><h3 data-card-id="R1">R1. Create an invitation</h3>'
        '<table><tbody><tr data-field-key="who"><th>Who may call</th><td>Admin</td></tr></tbody></table></div></div>'
        f'<div data-block="true" data-block-kind="dataTable" data-block-id="blk-2" data-block-data="{_esc(json.dumps(TABLE_DATA))}">'
        '<div class="data-block-fallback" data-parsed="false"><table><thead><tr><th>#</th><th>Task</th><th>Depends on</th></tr></thead>'
        '<tbody><tr data-row-id="T1"><td>T1</td><td>Create the module folder</td><td></td></tr></tbody></table></div></div>'
        '<p>Paragraph with a <mark data-comment-thread-id="thread-1">comment highlight</mark> in it.</p>'
        '<p>Paragraph with a spot<comment-spot data-comment-thread-id="thread-2"></comment-spot> here.</p>'
        "<p>Last line of the page.</p>"
    )


class Command(BaseCommand):
    help = "Seed the page the page-copy QA run selects and copies."

    def handle(self, *args, **options):
        user = User.objects.filter(email="qa@example.com").first()
        workspace = Workspace.objects.filter(slug="qa-workspace").first()
        if user is None or workspace is None:
            raise CommandError("Run seed_vault_local first: it creates qa@example.com and qa-workspace.")
        project = Project.objects.filter(workspace=workspace, identifier="QA").first()
        if project is None:
            raise CommandError("Run seed_vault_local first: it creates the QA project.")

        page = Page.objects.filter(workspace=workspace, name=PAGE_NAME, deleted_at__isnull=True).first()
        if page is None:
            page = Page.objects.create(
                workspace=workspace,
                name=PAGE_NAME,
                description_html=_page_html(),
                description_stripped="Copy test page",
                owned_by=user,
            )
        elif page.description_html != _page_html() and page.description_binary is None:
            page.description_html = _page_html()
            page.save(update_fields=["description_html"])

        if not ProjectPage.objects.filter(project=project, page=page, deleted_at__isnull=True).exists():
            ProjectPage.objects.create(workspace=workspace, project=project, page=page)

        self.stdout.write(self.style.SUCCESS(f"Seeded: page '{PAGE_NAME}' ({page.id})"))
