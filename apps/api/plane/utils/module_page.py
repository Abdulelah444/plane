# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The one project page a module owns (its workspace page).

Both the REST endpoint and the Copilot tools route through these helpers, so
the rules live in one place: a module has at most one live page, a page from
another project is refused, and unlinking never deletes the page.
"""

import uuid as uuid_lib

from crum import get_current_user, set_current_user

from plane.db.models import Page, ProjectPage

ALREADY_LINKED_ERROR = "Module already has a page. Unlink it first."


def live_page(module):
    """The module's linked page, or ``None`` when it is missing, deleted or archived."""
    page = module.page if module.page_id else None
    if page is None or page.deleted_at is not None or page.archived_at is not None:
        return None
    return page


def already_linked_error(module) -> str | None:
    """Why the module cannot be given another page, or ``None``."""
    return ALREADY_LINKED_ERROR if live_page(module) is not None else None


def link_page(module, page):
    module.page = page
    module.save(update_fields=["page", "updated_at"])
    return page


def unlink_page(module) -> None:
    module.page = None
    module.save(update_fields=["page", "updated_at"])


def create_blank_page(user, project, name=None):
    """A new public project page, named after the module unless a name is given."""
    previous = get_current_user()
    set_current_user(user)
    try:
        page = Page.objects.create(
            workspace=project.workspace,
            name=name or "Untitled",
            description_html="<p></p>",
            access=Page.PUBLIC_ACCESS,
            owned_by=user,
            created_by=user,
            updated_by=user,
        )
        ProjectPage.objects.create(
            project=project,
            page=page,
            workspace=project.workspace,
            created_by=user,
            updated_by=user,
        )
    finally:
        set_current_user(previous)
    return page


def create_page_from_template(user, slug, project, template_id, name=None):
    """``(page, error)`` for a new project page written from a page template."""
    from plane.utils import copilot_template

    result = copilot_template.apply_template(
        user,
        slug,
        project,
        {"target_kind": "page", "template_id": template_id, "name": name or ""},
    )
    if result.get("error"):
        return None, result["error"]
    page = Page.objects.filter(pk=result.get("id"), workspace=project.workspace).first()
    if page is None:
        return None, "The page template did not create a page."
    return page, None


def find_project_page(project, ref, *, by_name=False):
    """``(page, error)`` for a live page of the project, by UUID (or exact name)."""
    ref = str(ref or "").strip()
    if not ref:
        return None, "Invalid page_id."
    try:
        page_uuid = uuid_lib.UUID(ref)
    except (TypeError, ValueError):
        page_uuid = None
    if page_uuid is None and not by_name:
        return None, "Invalid page_id."
    queryset = Page.objects.filter(
        workspace=project.workspace,
        projects=project,
        deleted_at__isnull=True,
        archived_at__isnull=True,
    ).distinct()
    page = queryset.filter(pk=page_uuid).first() if page_uuid is not None else None
    if page is None and by_name:
        page = queryset.filter(name__iexact=ref).first()
    if page is None:
        return None, "Page not found in this project or it is deleted/archived."
    return page, None
