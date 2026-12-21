# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""pages Copilot tools."""

from plane.utils.copilot.base import Tool, registry
from plane.db.models import (
    Page,
    PageComment,
    PageVersion,
    ProjectPage,
)
from plane.utils.copilot._helpers import (
    MAX_CONTEXT_ITEMS,
    _can_edit_page,
    _is_project_admin,
    _resolve_page,
    _resolve_project,
)
from plane.utils.copilot_registry import (
    page_queryset,
)
from django.db.models import Q
from crum import set_current_user

def _execute_create_page(user, slug, args, project, project_id):
    from plane.utils.content_validator import validate_html_content

    html = args.get("description_html") or "<p></p>"
    is_valid, message, clean_html = validate_html_content(html)
    if not is_valid:
        return {"error": f"Page body rejected: {message}"}

    set_current_user(user)
    try:
        page = Page.objects.create(
            workspace=project.workspace,
            name=args.get("name") or "Untitled",
            description_html=clean_html or html,
            owned_by=user,
        )
        ProjectPage.objects.create(
            project_id=project_id,
            page=page,
            workspace=project.workspace,
            created_by=user,
            updated_by=user,
        )
    finally:
        set_current_user(None)
    return {"id": str(page.id), "name": page.name}


def _execute_update_page(user, slug, args, project, project_id):
    from plane.utils.content_validator import validate_html_content

    page = _resolve_page(user, slug, project_id, args.get("page_id") or "")
    if page is None:
        return {"error": "Page not found or access denied"}
    if not _can_edit_page(page, user):
        return {"error": "Only the owner can edit a private page"}
    if page.is_locked:
        return {"error": "Page is locked"}

    changes = {}
    if args.get("name"):
        changes["name"] = args["name"]
    if args.get("description_html"):
        is_valid, message, clean_html = validate_html_content(args["description_html"])
        if not is_valid:
            return {"error": f"Page body rejected: {message}"}
        changes["description_html"] = clean_html or args["description_html"]

    if not changes:
        return {"error": "Nothing to update"}

    set_current_user(user)
    try:
        for field, value in changes.items():
            setattr(page, field, value)
        page.save()
    finally:
        set_current_user(None)
    return {"id": str(page.id), "name": page.name, "updated": True}


def _execute_append_page_section(user, slug, args, project, project_id):
    from plane.utils.content_validator import validate_html_content
    from plane.utils.markdown_free_text import markdown_to_editor_html

    page = _resolve_page(user, slug, project_id, args.get("page_id") or "")
    if page is None:
        return {"error": "Page not found or access denied"}
    if not _can_edit_page(page, user):
        return {"error": "Only the owner can edit a private page"}
    if page.is_locked:
        return {"error": "Page is locked"}

    heading = (args.get("heading") or "").strip()
    if not heading:
        return {"error": "A heading is required"}
    html = args.get("html")
    markdown = args.get("markdown")
    if html:
        body_html = f"<h2>{heading}</h2>{html}"
    elif markdown:
        body_html = f"<h2>{heading}</h2>{markdown_to_editor_html(markdown, section_heading=heading)}"
    else:
        return {"error": "Pass `markdown` or `html` for the section body"}

    combined = f"{page.description_html or '<p></p>'}{body_html}"
    is_valid, message, clean_html = validate_html_content(combined)
    if not is_valid:
        return {"error": f"Page body rejected: {message}"}

    set_current_user(user)
    try:
        page.description_html = clean_html or combined
        page.save()
    finally:
        set_current_user(None)
    return {"id": str(page.id), "heading": heading, "appended": True}


def _execute_duplicate_page(user, slug, args, project, project_id):
    page = _resolve_page(user, slug, project_id, args.get("page_id") or "")
    if page is None:
        return {"error": "Page not found or access denied"}
    if page.access == 1 and page.owned_by_id != user.id:  # 1 = private
        return {"error": "Permission denied: the page is private"}

    project_ids = list(ProjectPage.objects.filter(page_id=page.id).values_list("project_id", flat=True))
    set_current_user(user)
    try:
        copy = Page.objects.create(
            workspace=page.workspace,
            name=f"{page.name} (Copy)",
            description_html=page.description_html,
            description_json=page.description_json,
            owned_by=user,
            access=page.access,
        )
        for pid in project_ids:
            ProjectPage.objects.get_or_create(
                project_id=pid,
                page=copy,
                workspace=page.workspace,
                defaults={"created_by": user, "updated_by": user},
            )
    finally:
        set_current_user(None)
    return {"id": str(copy.id), "name": copy.name, "duplicated": True}


def _execute_set_page_lock(user, slug, args, project, project_id):
    page = _resolve_page(user, slug, project_id, args.get("page_id") or "")
    if page is None:
        return {"error": "Page not found or access denied"}
    if not _can_edit_page(page, user):
        return {"error": "Only the owner can lock a private page"}
    locked = bool(args.get("locked"))
    set_current_user(user)
    try:
        page.is_locked = locked
        page.save(update_fields=["is_locked", "updated_at"])
    finally:
        set_current_user(None)
    return {"id": str(page.id), "locked": locked}


def _execute_set_page_access(user, slug, args, project, project_id):
    page = _resolve_page(user, slug, project_id, args.get("page_id") or "")
    if page is None:
        return {"error": "Page not found or access denied"}
    if page.owned_by_id != user.id:
        return {"error": "Only the owner can change the page access"}
    access_name = args.get("access")
    if access_name not in ("private", "public"):
        return {"error": "access must be private or public"}
    set_current_user(user)
    try:
        page.access = 1 if access_name == "private" else 0
        page.save(update_fields=["access", "updated_at"])
    finally:
        set_current_user(None)
    return {"id": str(page.id), "access": access_name}


def _execute_archive_page(user, slug, args, project, project_id):
    page = _resolve_page(user, slug, project_id, args.get("page_id") or "")
    if page is None:
        return {"error": "Page not found or access denied"}
    if page.owned_by_id != user.id and not _is_project_admin(user, slug, project_id):
        return {"error": "Only the owner or a project admin can archive the page"}
    from django.utils import timezone as _timezone

    set_current_user(user)
    try:
        page.archived_at = _timezone.now()
        page.save(update_fields=["archived_at", "updated_at"])
    finally:
        set_current_user(None)
    return {"id": str(page.id), "name": page.name, "archived": True}


def _execute_delete_page(user, slug, args, project, project_id):
    page = _resolve_page(user, slug, project_id, args.get("page_id") or "", include_archived=True)
    if page is None:
        return {"error": "Page not found or access denied"}
    if page.archived_at is None:
        return {"error": "The page must be archived before it can be deleted"}
    if page.owned_by_id != user.id and not _is_project_admin(user, slug, project_id):
        return {"error": "Only the owner or a project admin can delete the page"}
    page_id, name = str(page.id), page.name
    set_current_user(user)
    try:
        page.delete()
    finally:
        set_current_user(None)
    return {"id": page_id, "name": name, "deleted": True}


def _execute_restore_page_version(user, slug, args, project, project_id):

    page = _resolve_page(user, slug, project_id, args.get("page_id") or "")
    if page is None:
        return {"error": "Page not found or access denied"}
    if not _can_edit_page(page, user):
        return {"error": "Only the owner can edit a private page"}
    version = PageVersion.objects.filter(
        workspace__slug=slug, page_id=page.id, pk=args.get("version_id"), deleted_at__isnull=True
    ).first()
    if version is None:
        return {"error": "Version not found on this page"}

    set_current_user(user)
    try:
        page.description_html = version.description_html or "<p></p>"
        page.description_json = version.description_json or {}
        page.save()
    finally:
        set_current_user(None)
    return {"id": str(page.id), "version": str(version.id), "restored": True}

# ------------------------------------------------------------------
# Stickies, quick links and drafts
# ------------------------------------------------------------------


def _run_search_pages(user, slug, args):

    project = _resolve_project(user, slug, args.get("project_id"))
    if project is None:
        return {"error": "Project not found or access denied"}

    # Only pages shared into this project, and never someone else's
    # private page.
    page_ids = ProjectPage.objects.filter(project_id=project.id, deleted_at__isnull=True).values_list(
        "page_id", flat=True
    )
    # Same visibility rule as the pages API: your own pages, plus any page
    # someone made public. A private page owned by another member is not
    # visible to the copilot either.
    queryset = Page.objects.filter(
        workspace__slug=slug,
        pk__in=page_ids,
        archived_at__isnull=True,
    ).filter(Q(owned_by=user) | Q(access=Page.PUBLIC_ACCESS))

    query = (args.get("query") or "").strip()
    if query:
        queryset = queryset.filter(name__icontains=query)

    queryset = queryset.order_by("-updated_at")
    total = queryset.count()
    pages = queryset[:MAX_CONTEXT_ITEMS]
    truncated = total > MAX_CONTEXT_ITEMS
    result = {
        "pages": [
            {"id": str(page.id), "name": page.name, "updated_at": page.updated_at.isoformat()} for page in pages
        ],
        "count": total,
        "truncated": truncated,
    }
    if truncated:
        result["hint"] = (
            "Narrow the search with a `query`, or list pages with the `list` tool to page through them."
        )
    return result


def _run_list_page_versions(user, slug, args):

    page = _resolve_page(user, slug, args.get("project_id"), args.get("page_id") or "")
    if page is None:
        return {"error": "Page not found or access denied"}
    queryset = (
        PageVersion.objects.filter(workspace__slug=slug, page_id=page.id, deleted_at__isnull=True)
        .select_related("owned_by")
        .order_by("-created_at")
    )

    def row(version):
        return {
            "id": str(version.id),
            "saved_at": version.last_saved_at.isoformat() if version.last_saved_at else None,
            "owned_by": version.owned_by.email if version.owned_by else None,
            "created_at": version.created_at.isoformat(),
        }

    page = page_queryset(queryset, args.get("cursor"), row_mapper=row)
    result = {
        "versions": page["page"],
        "count": page["count"],
        "truncated": page["truncated"],
        "next_cursor": page["next_cursor"],
    }
    if page["truncated"]:
        result["hint"] = "Pass `next_cursor` to page through the versions."
    return result


def _run_list_page_comments(user, slug, args):
    page = _resolve_page(user, slug, args.get("project_id"), args.get("page_id") or "")
    if page is None:
        return {"error": "Page not found or access denied"}
    queryset = PageComment.objects.filter(page_id=page.id, deleted_at__isnull=True).select_related("actor").order_by(
        "created_at"
    )

    def row(comment):
        return {
            "id": str(comment.id),
            "author": comment.actor.email if comment.actor else None,
            "text": comment.comment_stripped or "",
            "thread_id": comment.thread_id or None,
            "quoted_text": comment.quoted_text or "",
            "created_at": comment.created_at.isoformat(),
        }

    page_result = page_queryset(queryset, args.get("cursor"), row_mapper=row)
    result = {
        "comments": page_result["page"],
        "count": page_result["count"],
        "truncated": page_result["truncated"],
        "next_cursor": page_result["next_cursor"],
    }
    if page_result["truncated"]:
        result["hint"] = "Pass `next_cursor` to page through the comments."
    return result


def _execute_add_page_comment(user, slug, args, project, project_id):
    from plane.utils.content_validator import validate_html_content

    page = _resolve_page(user, slug, project_id, args.get("page_id") or "")
    if page is None:
        return {"error": "Page not found or access denied"}
    if not _can_edit_page(page, user):
        return {"error": "Only the owner can comment on a private page"}
    if page.is_locked:
        return {"error": "Page is locked"}

    is_valid, message, clean_html = validate_html_content(args.get("comment_html") or "")
    if not is_valid:
        return {"error": f"Comment rejected: {message}"}
    if not (clean_html or "").strip() or clean_html in ("<p></p>", ""):
        return {"error": "The comment is empty"}

    thread_id = str(args.get("thread_id") or "").strip() or None
    quoted_text = args.get("quoted_text") or ""
    prefix = args.get("prefix") or ""
    suffix = args.get("suffix") or ""

    set_current_user(user)
    try:
        comment = PageComment.objects.create(
            page=page,
            actor=user,
            comment_html=clean_html,
            thread_id=thread_id,
            quoted_text=quoted_text,
            anchor_prefix=prefix,
            anchor_suffix=suffix,
        )
    finally:
        set_current_user(None)
    return {
        "id": str(comment.id),
        "page_id": str(page.id),
        "thread_id": thread_id,
        "comment": "added",
    }


def _describe_list_page_comments(user, slug, args):
    return "Run list_page_comments"


def _describe_add_page_comment(user, slug, args):
    return f"Comment on page {args.get('page_id', '')}"


def _activity_list_page_comments(args, index, total):
    return "Listing page comments"


def _describe_create_page(user, slug, args):
    return f"Create page “{args.get('name', '')}”"


def _describe_update_page(user, slug, args):
    return f"Update page {args.get('page_id', '')}"


def _describe_append_page_section(user, slug, args):
    return f"Append section “{args.get('heading', '')}” to page"


def _describe_duplicate_page(user, slug, args):
    return f"Duplicate page {args.get('page_id', '')}"


def _describe_set_page_lock(user, slug, args):
    return f"{'Lock' if args.get('locked') else 'Unlock'} page {args.get('page_id', '')}"


def _describe_set_page_access(user, slug, args):
    return f"Make page {args.get('page_id', '')} {args.get('access', 'private')}"


def _describe_archive_page(user, slug, args):
    return f"Archive page {args.get('page_id', '')}"


def _describe_delete_page(user, slug, args):
    return f"Delete page {args.get('page_id', '')} permanently"


def _describe_restore_page_version(user, slug, args):
    return f"Restore page {args.get('page_id', '')} to version {args.get('version_id', '')}"


def _describe_search_pages(user, slug, args):
    return "Run search_pages"


def _describe_list_page_versions(user, slug, args):
    return "Run list_page_versions"


def _activity_search_pages(args, index, total):
    return "Searching pages"


def _activity_list_page_versions(args, index, total):
    return "Listing page versions"


TOOLS = [
    Tool(
        name='create_page',
        tier="mutating",
        area='pages',
        schema={
            "type": "function",
            "function": {
                "name": "create_page",
                "description": (
                    "Propose creating a Page in a project, with a name and an optional HTML body "
                    "(description_html). Returns the created page's id and name. Requires approval."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "name": {"type": "string"},
                        "description_html": {"type": "string"},
                    },
                    "required": ["project_id", "name"],
                },
            },
            },
        execute=_execute_create_page,
        describe=_describe_create_page,
    ),
    Tool(
        name='update_page',
        tier="mutating",
        area='pages',
        schema={
            "type": "function",
            "function": {
                "name": "update_page",
                "description": (
                    "Propose changing a page: rename it, or replace its body with new HTML. Requires approval."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "page_id": {"type": "string"},
                        "name": {"type": "string"},
                        "description_html": {"type": "string"},
                    },
                    "required": ["project_id", "page_id"],
                },
            },
            },
        execute=_execute_update_page,
        describe=_describe_update_page,
    ),
    Tool(
        name='append_page_section',
        tier="mutating",
        area='pages',
        schema={
            "type": "function",
            "function": {
                "name": "append_page_section",
                "description": (
                    "Append a section to a page: a heading followed by Markdown or HTML body, added to "
                    "the end of the page's current content. Requires approval."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "page_id": {"type": "string"},
                        "heading": {"type": "string"},
                        "markdown": {"type": "string", "description": "Section body as Markdown"},
                        "html": {"type": "string", "description": "Section body as HTML, instead of markdown"},
                    },
                    "required": ["project_id", "page_id", "heading"],
                },
            },
            },
        execute=_execute_append_page_section,
        describe=_describe_append_page_section,
    ),
    Tool(
        name='duplicate_page',
        tier="mutating",
        area='pages',
        schema={
            "type": "function",
            "function": {
                "name": "duplicate_page",
                "description": "Propose duplicating a page (creates a copy named \"… (Copy)\"). Requires approval.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "page_id": {"type": "string"},
                    },
                    "required": ["project_id", "page_id"],
                },
            },
            },
        execute=_execute_duplicate_page,
        describe=_describe_duplicate_page,
    ),
    Tool(
        name='set_page_lock',
        tier="mutating",
        area='pages',
        schema={
            "type": "function",
            "function": {
                "name": "set_page_lock",
                "description": (
                    "Propose locking or unlocking a page. A locked page cannot be edited. "
                    "Requires approval."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "page_id": {"type": "string"},
                        "locked": {"type": "boolean"},
                    },
                    "required": ["project_id", "page_id", "locked"],
                },
            },
            },
        execute=_execute_set_page_lock,
        describe=_describe_set_page_lock,
    ),
    Tool(
        name='set_page_access',
        tier="mutating",
        area='pages',
        schema={
            "type": "function",
            "function": {
                "name": "set_page_access",
                "description": (
                    "Propose changing who can see a page: private (owner only) or public (everyone in the "
                    "workspace). Only the owner can change access. Requires approval."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "page_id": {"type": "string"},
                        "access": {"type": "string", "enum": ["private", "public"]},
                    },
                    "required": ["project_id", "page_id", "access"],
                },
            },
            },
        execute=_execute_set_page_access,
        describe=_describe_set_page_access,
    ),
    Tool(
        name='archive_page',
        tier="destructive",
        area='pages',
        schema={
            "type": "function",
            "function": {
                "name": "archive_page",
                "description": (
                    "Archive a page (reversible; it leaves the active list). Requires a separate destructive approval."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "page_id": {"type": "string"},
                    },
                    "required": ["project_id", "page_id"],
                },
            },
            },
        execute=_execute_archive_page,
        describe=_describe_archive_page,
    ),
    Tool(
        name='delete_page',
        tier="destructive",
        area='pages',
        schema={
            "type": "function",
            "function": {
                "name": "delete_page",
                "description": (
                    "Delete a page permanently. Only the page's owner or a workspace admin can delete it, "
                    "and it must be archived first. Requires a separate destructive approval that names the page."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "page_id": {"type": "string"},
                    },
                    "required": ["project_id", "page_id"],
                },
            },
            },
        execute=_execute_delete_page,
        describe=_describe_delete_page,
    ),
    Tool(
        name='restore_page_version',
        tier="destructive",
        area='pages',
        schema={
            "type": "function",
            "function": {
                "name": "restore_page_version",
                "description": (
                    "Restore an older version of a page: rewrites the page's current body with that "
                    "snapshot's content. This overwrites the current body, so it needs a separate destructive approval."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "page_id": {"type": "string"},
                        "version_id": {"type": "string"},
                    },
                    "required": ["project_id", "page_id", "version_id"],
                },
            },
            },
        execute=_execute_restore_page_version,
        describe=_describe_restore_page_version,
    ),
    Tool(
        name='search_pages',
        tier="read",
        area='pages',
        schema={
            "type": "function",
            "function": {
                "name": "search_pages",
                "description": "Search a project's pages by title, or list recent ones.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "query": {"type": "string", "description": "Optional text to match against page names"},
                    },
                    "required": ["project_id"],
                },
            },
            },
        run=_run_search_pages,
        describe=_describe_search_pages,
        activity_line=_activity_search_pages,
    ),
    Tool(
        name='list_page_versions',
        tier="read",
        area='pages',
        schema={
            "type": "function",
            "function": {
                "name": "list_page_versions",
                "description": (
                    "List a page's saved version snapshots, newest first, paged with next_cursor. "
                    "Each version stores the page body as it was when it was saved; use it before "
                    "restoring an older version."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "page_id": {"type": "string", "description": "The page id (UUID)"},
                        "cursor": {"type": "string"},
                    },
                    "required": ["project_id", "page_id"],
                },
            },
            },
        run=_run_list_page_versions,
        describe=_describe_list_page_versions,
        activity_line=_activity_list_page_versions,
    ),
    Tool(
        name='list_page_comments',
        tier="read",
        area='pages',
        schema={
            "type": "function",
            "function": {
                "name": "list_page_comments",
                "description": (
                    "List a page's comments, oldest first, paged with next_cursor. Each comment "
                    "carries its author, text, and (when anchored) the quoted range it refers to."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "page_id": {"type": "string", "description": "The page id (UUID)"},
                        "cursor": {"type": "string"},
                    },
                    "required": ["project_id", "page_id"],
                },
            },
            },
        run=_run_list_page_comments,
        describe=_describe_list_page_comments,
        activity_line=_activity_list_page_comments,
    ),
    Tool(
        name='add_page_comment',
        tier="mutating",
        area='pages',
        schema={
            "type": "function",
            "function": {
                "name": "add_page_comment",
                "description": (
                    "Add a comment to a page. Optionally anchor it to a quoted range by passing "
                    "thread_id and quoted_text. Requires approval."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "page_id": {"type": "string"},
                        "comment_html": {"type": "string", "description": "The comment body as HTML"},
                        "thread_id": {"type": "string", "description": "Optional: reply into an existing thread"},
                        "quoted_text": {"type": "string", "description": "Optional: the exact text to anchor to"},
                        "prefix": {"type": "string", "description": "Optional text just before the quote"},
                        "suffix": {"type": "string", "description": "Optional text just after the quote"},
                    },
                    "required": ["project_id", "page_id", "comment_html"],
                },
            },
            },
        execute=_execute_add_page_comment,
        describe=_describe_add_page_comment,
    ),
]

for _tool in TOOLS:
    registry.register(_tool)
