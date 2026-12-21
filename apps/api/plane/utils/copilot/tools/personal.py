# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""personal Copilot tools."""

from plane.utils.copilot.base import Tool, registry
from plane.db.models import (
    Label,
    ProjectMember,
    State,
)
from plane.utils.copilot._helpers import (
    _can_write_project,
    _is_workspace_member,
    _issue_identifier,
    _resolve_draft,
    _resolve_quick_link,
    _resolve_sticky,
    _resolve_workspace,
)
from plane.app.serializers import IssueCreateSerializer
from crum import set_current_user

def _execute_create_sticky(user, slug, args, project, project_id):
    from plane.app.serializers import StickySerializer as _StickySerializer

    workspace = _resolve_workspace(slug)
    if workspace is None or not _is_workspace_member(user, slug):
        return {"error": "Workspace not found or access denied"}
    payload = {}
    for field in ("name", "description_html", "color", "background_color"):
        if args.get(field) is not None:
            payload[field] = args[field]
    serializer = _StickySerializer(data=payload)
    if not serializer.is_valid():
        return {"error": "Invalid sticky", "details": serializer.errors}
    set_current_user(user)
    try:
        sticky = serializer.save(workspace_id=workspace.id, owner_id=user.id)
    finally:
        set_current_user(None)
    return {"id": str(sticky.id), "name": sticky.name or ""}


def _execute_update_sticky(user, slug, args, project, project_id):
    from plane.app.serializers import StickySerializer as _StickySerializer

    sticky = _resolve_sticky(user, slug, args.get("sticky_id") or "")
    if sticky is None:
        return {"error": "Sticky not found or access denied"}
    payload = {}
    for field in ("name", "description_html", "color", "background_color"):
        if args.get(field) is not None:
            payload[field] = args[field]
    if not payload:
        return {"error": "Nothing to update"}
    serializer = _StickySerializer(sticky, data=payload, partial=True)
    if not serializer.is_valid():
        return {"error": "Invalid sticky", "details": serializer.errors}
    set_current_user(user)
    try:
        serializer.save()
    finally:
        set_current_user(None)
    return {"id": str(sticky.id), "updated": True}


def _execute_delete_sticky(user, slug, args, project, project_id):
    sticky = _resolve_sticky(user, slug, args.get("sticky_id") or "")
    if sticky is None:
        return {"error": "Sticky not found or access denied"}
    sticky_id, name = str(sticky.id), sticky.name or ""
    set_current_user(user)
    try:
        sticky.delete()
    finally:
        set_current_user(None)
    return {"id": sticky_id, "name": name, "deleted": True}


def _execute_sticky_to_work_item(user, slug, args, project, project_id):
    sticky = _resolve_sticky(user, slug, args.get("sticky_id") or "")
    if sticky is None:
        return {"error": "Sticky not found or access denied"}
    if not _can_write_project(user, slug, project_id):
        return {"error": "You don't have permission to create work items in this project"}
    name = (args.get("name") or "").strip() or (sticky.name or "").strip() or "Untitled"
    body = (sticky.description_html or "").strip()
    if not body and sticky.description_stripped:
        import html as _html

        body = f"<p>{_html.escape(sticky.description_stripped)}</p>"
    body = body or "<p></p>"
    valid_priorities = ("urgent", "high", "medium", "low", "none")
    priority = args.get("priority") if args.get("priority") in valid_priorities else "none"
    payload = {
        "name": name[:255],
        "description_html": body,
        "priority": priority,
        "assignee_ids": [],
        "label_ids": [],
    }
    state_id = args.get("state_id")
    if state_id and State.objects.filter(pk=state_id, project_id=project_id).exists():
        payload["state_id"] = state_id
    serializer = IssueCreateSerializer(
        data=payload,
        context={
            "project_id": project_id,
            "workspace_id": str(project.workspace_id),
            "default_assignee_id": str(project.default_assignee_id) if project.default_assignee_id else None,
        },
    )
    if not serializer.is_valid():
        return {"error": "Invalid work item", "details": serializer.errors}
    set_current_user(user)
    try:
        issue = serializer.save()
        sticky.delete()
    finally:
        set_current_user(None)
    return {"id": str(issue.id), "identifier": _issue_identifier(issue), "from_sticky": str(sticky.id)}


def _execute_create_quick_link(user, slug, args, project, project_id):
    from rest_framework import serializers

    from plane.app.serializers import WorkspaceUserLinkSerializer as _LinkSerializer

    workspace = _resolve_workspace(slug)
    if workspace is None or not _is_workspace_member(user, slug):
        return {"error": "Workspace not found or access denied"}
    title = (args.get("title") or "").strip()
    url = (args.get("url") or "").strip()
    if not title or not url:
        return {"error": "A title and a URL are required"}
    serializer = _LinkSerializer(data={"title": title, "url": url})
    if not serializer.is_valid():
        return {"error": "Invalid quick link", "details": serializer.errors}
    set_current_user(user)
    try:
        link = serializer.save(workspace_id=workspace.id, owner_id=user.id)
    except serializers.ValidationError as error:
        return {"error": "Invalid quick link", "details": error.detail}
    finally:
        set_current_user(None)
    return {"id": str(link.id), "title": link.title, "url": link.url}


def _execute_update_quick_link(user, slug, args, project, project_id):
    from rest_framework import serializers

    from plane.app.serializers import WorkspaceUserLinkSerializer as _LinkSerializer

    link = _resolve_quick_link(user, slug, args.get("quick_link_id") or "")
    if link is None:
        return {"error": "Quick link not found or access denied"}
    payload = {}
    if args.get("title") is not None:
        payload["title"] = args["title"]
    if args.get("url") is not None:
        payload["url"] = args["url"]
    if not payload:
        return {"error": "Nothing to update"}
    serializer = _LinkSerializer(link, data=payload, partial=True)
    if not serializer.is_valid():
        return {"error": "Invalid quick link", "details": serializer.errors}
    set_current_user(user)
    try:
        serializer.save()
    except serializers.ValidationError as error:
        return {"error": "Invalid quick link", "details": error.detail}
    finally:
        set_current_user(None)
    return {"id": str(link.id), "title": link.title, "url": link.url, "updated": True}


def _execute_delete_quick_link(user, slug, args, project, project_id):
    link = _resolve_quick_link(user, slug, args.get("quick_link_id") or "")
    if link is None:
        return {"error": "Quick link not found or access denied"}
    link_id, title = str(link.id), link.title or ""
    set_current_user(user)
    try:
        link.delete()
    finally:
        set_current_user(None)
    return {"id": link_id, "title": title, "deleted": True}


def _execute_create_draft(user, slug, args, project, project_id):
    from plane.app.serializers import DraftIssueCreateSerializer

    if not _can_write_project(user, slug, project_id):
        return {"error": "You don't have permission to create work items in this project"}
    payload = {}
    for field in ("name", "description_html", "priority", "start_date", "target_date"):
        if args.get(field) is not None:
            payload[field] = args[field]
    state_id = args.get("state_id")
    if state_id:
        if not State.objects.filter(pk=state_id, project_id=project_id).exists():
            return {"error": "State not found in this project"}
        payload["state_id"] = state_id
    serializer = DraftIssueCreateSerializer(
        data=payload,
        context={"workspace_id": str(project.workspace_id), "project_id": project_id},
    )
    if not serializer.is_valid():
        return {"error": "Invalid draft", "details": serializer.errors}
    set_current_user(user)
    try:
        draft = serializer.save()
    finally:
        set_current_user(None)
    return {"id": str(draft.id), "name": draft.name or "", "project_id": project_id}


def _execute_update_draft(user, slug, args, project, project_id):
    from plane.app.serializers import DraftIssueCreateSerializer

    draft = _resolve_draft(user, slug, args.get("draft_id") or "")
    if draft is None:
        return {"error": "Draft not found or access denied"}
    payload = {}
    for field in ("name", "description_html", "priority", "start_date", "target_date"):
        if args.get(field) is not None:
            payload[field] = args[field]
    state_id = args.get("state_id")
    if state_id:
        if not State.objects.filter(pk=state_id, project_id=draft.project_id).exists():
            return {"error": "State not found in this project"}
        payload["state_id"] = state_id
    if not payload:
        return {"error": "Nothing to update"}
    serializer = DraftIssueCreateSerializer(
        draft,
        data=payload,
        partial=True,
        context={"project_id": draft.project_id, "cycle_id": "not_provided"},
    )
    if not serializer.is_valid():
        return {"error": "Invalid draft", "details": serializer.errors}
    set_current_user(user)
    try:
        serializer.save()
    finally:
        set_current_user(None)
    return {"id": str(draft.id), "updated": True}


def _execute_delete_draft(user, slug, args, project, project_id):
    draft = _resolve_draft(user, slug, args.get("draft_id") or "")
    if draft is None:
        return {"error": "Draft not found or access denied"}
    draft_id, name = str(draft.id), draft.name or ""
    set_current_user(user)
    try:
        draft.delete()
    finally:
        set_current_user(None)
    return {"id": draft_id, "name": name, "deleted": True}


def _execute_draft_to_work_item(user, slug, args, project, project_id):

    draft = _resolve_draft(user, slug, args.get("draft_id") or "")
    if draft is None:
        return {"error": "Draft not found or access denied"}
    # A project_id override must name a project the caller can write to;
    # otherwise the draft keeps its own project.
    if project is None:
        project = draft.project
        project_id = str(draft.project_id)
    if not project or not project_id:
        return {"error": "The draft has no project to create a work item in"}
    if not _can_write_project(user, slug, project_id):
        return {"error": "You don't have permission to create work items in this project"}

    name = (args.get("name") or "").strip() or (draft.name or "").strip() or "Untitled"
    description_html = args.get("description_html") or draft.description_html or "<p></p>"
    priority = (
        args.get("priority")
        if args.get("priority") in ("urgent", "high", "medium", "low", "none")
        else (draft.priority or "none")
    )
    payload = {"name": name[:255], "description_html": description_html, "priority": priority, "label_ids": []}
    assignee_ids = list(
        ProjectMember.objects.filter(
            workspace__slug=slug,
            project_id=project_id,
            member_id__in=draft.assignees.values_list("id", flat=True),
            role__gte=15,
            is_active=True,
        ).values_list("member_id", flat=True)
    )
    payload["assignee_ids"] = [str(mid) for mid in assignee_ids]
    label_ids = list(
        Label.objects.filter(project_id=project_id, id__in=draft.labels.values_list("id", flat=True)).values_list(
            "id", flat=True
        )
    )
    payload["label_ids"] = [str(lid) for lid in label_ids]
    state_id = args.get("state_id")
    if state_id is None and draft.state_id:
        state_id = str(draft.state_id)
    if state_id and State.objects.filter(pk=state_id, project_id=project_id).exists():
        payload["state_id"] = state_id
    if draft.start_date:
        payload["start_date"] = draft.start_date
    if draft.target_date:
        payload["target_date"] = draft.target_date
    if draft.parent_id:
        from plane.db.models import Issue as _Issue

        if _Issue.objects.filter(pk=draft.parent_id, project_id=project_id).exists():
            payload["parent_id"] = str(draft.parent_id)

    serializer = IssueCreateSerializer(
        data=payload,
        context={
            "project_id": project_id,
            "workspace_id": str(project.workspace_id),
            "default_assignee_id": str(project.default_assignee_id) if project.default_assignee_id else None,
        },
    )
    if not serializer.is_valid():
        return {"error": "Invalid work item", "details": serializer.errors}
    set_current_user(user)
    try:
        issue = serializer.save()
        draft.delete()
    finally:
        set_current_user(None)
    return {"id": str(issue.id), "identifier": _issue_identifier(issue), "from_draft": str(draft.id)}

# ------------------------------------------------------------------
# Notifications
# ------------------------------------------------------------------


def _describe_create_sticky(user, slug, args):
    return f"Create sticky note “{((args.get('name') or '').strip()[:40])}”"


def _describe_update_sticky(user, slug, args):
    return f"Update sticky {args.get('sticky_id', '')}"


def _describe_delete_sticky(user, slug, args):
    sticky = _resolve_sticky(user, slug, args.get("sticky_id") or "")
    label = (
        f"“{(sticky.name or '').strip()[:40]}”"
        if sticky and getattr(sticky, "name", None)
        else args.get("sticky_id", "this sticky")
    )
    return f"Delete sticky note {label} permanently"


def _describe_sticky_to_work_item(user, slug, args):
    return f"Turn sticky note into a work item in {args.get('project_id', 'the project')}"


def _describe_create_quick_link(user, slug, args):
    return f"Add quick link “{(args.get('title') or '').strip()}”"


def _describe_update_quick_link(user, slug, args):
    return f"Update quick link {args.get('quick_link_id', '')}"


def _describe_delete_quick_link(user, slug, args):
    link = _resolve_quick_link(user, slug, args.get("quick_link_id") or "")
    label = (
        f"“{(link.title or '').strip()[:40]}”"
        if link and getattr(link, "title", None)
        else args.get("quick_link_id", "this quick link")
    )
    return f"Delete quick link {label} permanently"


def _describe_create_draft(user, slug, args):
    return f"Create draft work item “{((args.get('name') or '').strip())[:40]}”"


def _describe_update_draft(user, slug, args):
    return f"Update draft {args.get('draft_id', '')}"


def _describe_delete_draft(user, slug, args):
    draft = _resolve_draft(user, slug, args.get("draft_id") or "")
    label = (
        f"“{(draft.name or '').strip()[:40]}”"
        if draft and getattr(draft, "name", None)
        else args.get("draft_id", "this draft")
    )
    return f"Delete draft work item {label} permanently"


def _describe_draft_to_work_item(user, slug, args):
    return "Turn draft into a work item"


TOOLS = [
    Tool(
        name='create_sticky',
        tier="mutating",
        area='personal',
        schema={
            "type": "function",
            "function": {
                "name": "create_sticky",
                "description": (
                    "Propose creating a personal sticky note on the user's canvas. Fields: a "
                    "title (name), an HTML body (description_html), and optionally color and a "
                    "background_color. Requires approval."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string", "description": "Short title for the sticky"},
                        "description_html": {"type": "string", "description": "HTML body"},
                        "color": {"type": "string"},
                        "background_color": {"type": "string"},
                    },
                    "required": [],
                },
            },
            },
        execute=_execute_create_sticky,
        describe=_describe_create_sticky,
        workspace=True,
    ),
    Tool(
        name='update_sticky',
        tier="mutating",
        area='personal',
        schema={
            "type": "function",
            "function": {
                "name": "update_sticky",
                "description": (
                    "Propose changing the user's own sticky note: title, body, color or background. "
                    "Fields left out are unchanged. Requires approval."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "sticky_id": {"type": "string"},
                        "name": {"type": "string"},
                        "description_html": {"type": "string"},
                        "color": {"type": "string"},
                        "background_color": {"type": "string"},
                    },
                    "required": ["sticky_id"],
                },
            },
            },
        execute=_execute_update_sticky,
        describe=_describe_update_sticky,
        workspace=True,
    ),
    Tool(
        name='delete_sticky',
        tier="destructive",
        area='personal',
        schema={
            "type": "function",
            "function": {
                "name": "delete_sticky",
                "description": (
                    "Delete the user's own sticky note permanently. Requires a separate destructive approval."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {"sticky_id": {"type": "string"}},
                    "required": ["sticky_id"],
                },
            },
            },
        execute=_execute_delete_sticky,
        describe=_describe_delete_sticky,
        workspace=True,
    ),
    Tool(
        name='sticky_to_work_item',
        tier="mutating",
        area='personal',
        schema={
            "type": "function",
            "function": {
                "name": "sticky_to_work_item",
                "description": (
                    "Turn a sticky note into a work item in a project: the sticky's title and body "
                    "become the item's name and description, then the sticky is removed. Pass "
                    "project_id (UUID or identifier). Optionally override name, priority or state_id. "
                    "Requires approval."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "sticky_id": {"type": "string"},
                        "project_id": {"type": "string"},
                        "name": {"type": "string", "description": "Optional title override"},
                        "priority": {"type": "string", "enum": ["urgent", "high", "medium", "low", "none"]},
                        "state_id": {"type": "string"},
                    },
                    "required": ["sticky_id", "project_id"],
                },
            },
            },
        execute=_execute_sticky_to_work_item,
        describe=_describe_sticky_to_work_item,
    ),
    Tool(
        name='create_quick_link',
        tier="mutating",
        area='personal',
        schema={
            "type": "function",
            "function": {
                "name": "create_quick_link",
                "description": "Propose adding a quick link to the user's home. Requires approval.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "title": {"type": "string", "description": "Short label for the link"},
                        "url": {"type": "string", "description": "The URL; http:// is added if missing"},
                    },
                    "required": ["title", "url"],
                },
            },
            },
        execute=_execute_create_quick_link,
        describe=_describe_create_quick_link,
        workspace=True,
    ),
    Tool(
        name='update_quick_link',
        tier="mutating",
        area='personal',
        schema={
            "type": "function",
            "function": {
                "name": "update_quick_link",
                "description": "Propose changing the user's own quick link: its title or URL. Requires approval.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "quick_link_id": {"type": "string"},
                        "title": {"type": "string"},
                        "url": {"type": "string"},
                    },
                    "required": ["quick_link_id"],
                },
            },
            },
        execute=_execute_update_quick_link,
        describe=_describe_update_quick_link,
        workspace=True,
    ),
    Tool(
        name='delete_quick_link',
        tier="destructive",
        area='personal',
        schema={
            "type": "function",
            "function": {
                "name": "delete_quick_link",
                "description": (
                    "Delete the user's own quick link permanently. Requires a separate destructive approval."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {"quick_link_id": {"type": "string"}},
                    "required": ["quick_link_id"],
                },
            },
            },
        execute=_execute_delete_quick_link,
        describe=_describe_delete_quick_link,
        workspace=True,
    ),
    Tool(
        name='create_draft',
        tier="mutating",
        area='personal',
        schema={
            "type": "function",
            "function": {
                "name": "create_draft",
                "description": (
                    "Propose creating a draft work item in a project for the user to refine and "
                    "promote later. Fields: name, description_html, priority, state_id, start_date, "
                    "target_date. Requires approval."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "name": {"type": "string"},
                        "description_html": {"type": "string"},
                        "priority": {"type": "string", "enum": ["urgent", "high", "medium", "low", "none"]},
                        "state_id": {"type": "string"},
                        "start_date": {"type": "string", "description": "YYYY-MM-DD"},
                        "target_date": {"type": "string", "description": "YYYY-MM-DD"},
                    },
                    "required": ["project_id"],
                },
            },
            },
        execute=_execute_create_draft,
        describe=_describe_create_draft,
    ),
    Tool(
        name='update_draft',
        tier="mutating",
        area='personal',
        schema={
            "type": "function",
            "function": {
                "name": "update_draft",
                "description": (
                    "Propose changing the user's own draft work item. Fields left out are unchanged. "
                    "Requires approval."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "draft_id": {"type": "string"},
                        "name": {"type": "string"},
                        "description_html": {"type": "string"},
                        "priority": {"type": "string", "enum": ["urgent", "high", "medium", "low", "none"]},
                        "state_id": {"type": "string"},
                        "start_date": {"type": "string", "description": "YYYY-MM-DD"},
                        "target_date": {"type": "string", "description": "YYYY-MM-DD"},
                    },
                    "required": ["draft_id"],
                },
            },
            },
        execute=_execute_update_draft,
        describe=_describe_update_draft,
        workspace=True,
    ),
    Tool(
        name='delete_draft',
        tier="destructive",
        area='personal',
        schema={
            "type": "function",
            "function": {
                "name": "delete_draft",
                "description": (
                    "Delete the user's own draft work item permanently. Requires a separate destructive approval."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {"draft_id": {"type": "string"}},
                    "required": ["draft_id"],
                },
            },
            },
        execute=_execute_delete_draft,
        describe=_describe_delete_draft,
        workspace=True,
    ),
    Tool(
        name='draft_to_work_item',
        tier="mutating",
        area='personal',
        schema={
            "type": "function",
            "function": {
                "name": "draft_to_work_item",
                "description": (
                    "Turn the user's draft work item into a real work item (its name, description, "
                    "priority, dates, state, assignees and labels are copied over), then delete the "
                    "draft. Pass an optional project_id to move it to another project. Requires approval."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "draft_id": {"type": "string"},
                        "project_id": {"type": "string", "description": "Optional; default the draft's project"},
                        "name": {"type": "string"},
                        "priority": {"type": "string", "enum": ["urgent", "high", "medium", "low", "none"]},
                        "state_id": {"type": "string"},
                    },
                    "required": ["draft_id"],
                },
            },
            },
        execute=_execute_draft_to_work_item,
        describe=_describe_draft_to_work_item,
        workspace=True,
    ),
]

for _tool in TOOLS:
    registry.register(_tool)
