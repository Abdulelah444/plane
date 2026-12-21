# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""modules Copilot tools."""

from plane.utils.copilot.base import Tool, registry
from plane.db.models import (
    Module,
    ModuleIssue,
    ModuleLink,
    State,
)
from plane.utils.copilot._helpers import (
    _UPDATE_FIELDS,
    _active_workspace_member_ids,
    _bulk_targets,
    _change_fields,
    _is_project_admin,
    _issue_identifier,
    _resolve_issue,
    _resolve_module,
    _resolve_project,
    _resolve_scope,
    _scope_card_label,
)
from django.utils import timezone
from django.db import transaction
from plane.app.serializers import IssueCreateSerializer
from plane.utils.copilot.bulk import bulk_apply
from crum import set_current_user

def _execute_create_module(user, slug, args, project, project_id):
    from rest_framework import serializers

    from plane.app.serializers import ModuleWriteSerializer

    payload = {"name": (args.get("name") or "").strip()}
    if not payload["name"]:
        return {"error": "A module name is required"}
    if args.get("description") is not None:
        payload["description"] = args["description"]
    if args.get("status"):
        payload["status"] = args["status"]
    lead_id = args.get("lead_id")
    if lead_id:
        if str(lead_id) not in _active_workspace_member_ids(slug):
            return {"error": "Lead is not an active workspace member"}
        payload["lead_id"] = lead_id
    member_ids = args.get("member_ids")
    if member_ids is not None:
        allowed = _active_workspace_member_ids(slug)
        payload["member_ids"] = [mid for mid in member_ids if str(mid) in allowed]
    for date_field in ("start_date", "target_date"):
        if args.get(date_field):
            payload[date_field] = args[date_field]

    serializer = ModuleWriteSerializer(data=payload, context={"project": project})
    if not serializer.is_valid():
        return {"error": "Invalid module", "details": serializer.errors}

    set_current_user(user)
    try:
        module = serializer.save()
    except serializers.ValidationError as error:
        return {"error": "Invalid module", "details": error.detail}
    finally:
        set_current_user(None)

    created_items = []
    for item in args.get("items") or []:
        if not isinstance(item, dict):
            continue
        item_name = str(item.get("name") or "").strip()
        if not item_name:
            continue
        issue_payload = {
            "name": item_name[:255],
            "description_html": item.get("description_html") or "<p></p>",
            "priority": (
                item.get("priority")
                if item.get("priority") in ("urgent", "high", "medium", "low", "none")
                else "none"
            ),
            "assignee_ids": [],
            "label_ids": [],
        }
        state_id = item.get("state_id")
        if state_id and State.objects.filter(pk=state_id, project_id=project_id).exists():
            issue_payload["state_id"] = state_id
        issue_serializer = IssueCreateSerializer(
            data=issue_payload,
            context={
                "project_id": project_id,
                "workspace_id": str(project.workspace_id),
                "default_assignee_id": str(project.default_assignee_id) if project.default_assignee_id else None,
            },
        )
        if not issue_serializer.is_valid():
            continue
        set_current_user(user)
        try:
            issue = issue_serializer.save()
        finally:
            set_current_user(None)
        ModuleIssue.objects.create(
            module=module,
            issue=issue,
            project_id=project_id,
            workspace_id=project.workspace_id,
        )
        created_items.append({"id": str(issue.id), "identifier": _issue_identifier(issue), "name": issue.name})

    return {
        "id": str(module.id),
        "name": module.name,
        "created_items": created_items,
        "message": f"Created module “{module.name}”"
        + (f" with {len(created_items)} work item(s)" if created_items else "")
        + ".",
    }


def _execute_create_modules(user, slug, args, project, project_id):
    from rest_framework import serializers

    from plane.app.serializers import ModuleWriteSerializer

    items = args.get("items") or []
    if not isinstance(items, list) or not items:
        return {"error": "There are no modules to create"}

    valid_statuses = {"backlog", "planned", "in-progress", "paused", "completed", "cancelled"}
    active_members = _active_workspace_member_ids(slug)
    created = []
    skipped = []

    def write(item):
        name = str(item.get("name") or "").strip()

        # A name that already exists in this project is skipped (with a note)
        # rather than failing the whole batch, so one duplicate does not stop
        # the other modules from being created.
        if Module.objects.filter(name=name, project=project).exists():
            skipped.append(name)
            return

        payload = {"name": name}
        if item.get("description") is not None:
            payload["description"] = item["description"]
        if item.get("status") and item["status"] in valid_statuses:
            payload["status"] = item["status"]
        lead_id = item.get("lead_id")
        if lead_id:
            if str(lead_id) not in active_members:
                raise ValueError(f"Lead “{str(lead_id)}” is not an active workspace member for “{name}”")
            payload["lead_id"] = lead_id
        member_ids = item.get("member_ids")
        if isinstance(member_ids, list):
            payload["member_ids"] = [mid for mid in member_ids if str(mid) in active_members]
        for date_field in ("start_date", "target_date"):
            if item.get(date_field):
                payload[date_field] = item[date_field]

        serializer = ModuleWriteSerializer(data=payload, context={"project": project})
        if not serializer.is_valid():
            raise ValueError(f"Invalid module “{name}”: {serializer.errors}")

        set_current_user(user)
        try:
            module = serializer.save()
        except serializers.ValidationError as error:
            raise ValueError(f"Invalid module “{name}”: {error.detail}") from error
        finally:
            set_current_user(None)

        created.append({"id": str(module.id), "name": module.name})

    named = [i for i in items if isinstance(i, dict) and str(i.get("name") or "").strip()]
    rollback = bulk_apply(named, write, lambda item: str(item.get("name") or "").strip(), "create")
    if rollback is not None:
        return rollback

    result = {
        "created": created,
        "message": f"Created {len(created)} module(s).",
    }
    if skipped:
        result["skipped"] = skipped
        result["message"] += f" Skipped {len(skipped)} that already exist: {', '.join(skipped)}."
    return result


def _execute_update_module(user, slug, args, project, project_id):
    from rest_framework import serializers

    from plane.app.serializers import ModuleWriteSerializer

    module = _resolve_module(user, slug, project_id, args.get("module_id") or "")
    if module is None:
        return {"error": "Module not found or access denied"}

    updates = {}
    if args.get("name"):
        updates["name"] = args["name"]
    if "description" in args and args["description"] is not None:
        # Modules keep a plain-text description; the rich body is not edited.
        updates["description"] = args["description"]
    if args.get("status"):
        updates["status"] = args["status"]
    for date_field in ("start_date", "target_date"):
        if args.get(date_field):
            updates[date_field] = args[date_field]
    if args.get("lead_id") is not None:
        lead_id = args["lead_id"]
        if lead_id and str(lead_id) not in _active_workspace_member_ids(slug):
            return {"error": "Lead is not an active workspace member"}
        updates["lead_id"] = lead_id or None
    member_ids = args.get("member_ids")
    if member_ids is not None:
        allowed = _active_workspace_member_ids(slug)
        updates["member_ids"] = [mid for mid in member_ids if str(mid) in allowed]

    if not updates:
        return {"error": "Nothing to update"}

    serializer = ModuleWriteSerializer(module, data=updates, partial=True)
    if not serializer.is_valid():
        return {"error": "Invalid module", "details": serializer.errors}
    set_current_user(user)
    try:
        serializer.save()
    except serializers.ValidationError as error:
        return {"error": "Invalid module", "details": error.detail}
    finally:
        set_current_user(None)
    return {"id": str(module.id), "name": module.name, "updated": True}


def _execute_add_module_link(user, slug, args, project, project_id):
    from django.core.exceptions import ValidationError
    from django.core.validators import URLValidator


    module = _resolve_module(user, slug, project_id, args.get("module_id") or "")
    if module is None:
        return {"error": "Module not found or access denied"}
    url = (args.get("url") or "").strip()
    if not url:
        return {"error": "A URL is required"}
    if not url.startswith(("http://", "https://")):
        url = "http://" + url
    try:
        URLValidator()(url)
    except ValidationError:
        return {"error": "That URL is not valid"}
    if ModuleLink.objects.filter(url=url, module_id=module.id).exists():
        return {"error": "That link is already on this module"}
    title = (args.get("title") or "").strip()[:255] or None

    set_current_user(user)
    try:
        link = ModuleLink.objects.create(
            module=module,
            url=url,
            title=title,
            project_id=project_id,
            workspace=project.workspace,
            created_by=user,
            updated_by=user,
        )
    finally:
        set_current_user(None)
    return {"id": str(link.id), "module_id": str(module.id), "url": url, "linked": True}


def _execute_remove_module_link(user, slug, args, project, project_id):

    module = _resolve_module(user, slug, project_id, args.get("module_id") or "")
    if module is None:
        return {"error": "Module not found or access denied"}
    queryset = ModuleLink.objects.filter(module_id=module.id, deleted_at__isnull=True)
    if args.get("link_id"):
        queryset = queryset.filter(pk=args["link_id"])
    elif args.get("url"):
        queryset = queryset.filter(url=(args["url"] or "").strip())
    else:
        return {"error": "Pass link_id or url to remove a link"}
    removed = queryset.count()
    queryset.delete()
    return {"module_id": str(module.id), "removed": removed}


def _execute_remove_work_items_from_module(user, slug, args, project, project_id):
    module = _resolve_module(user, slug, project_id, args.get("module_id") or "")
    if module is None:
        return {"error": "Module not found or access denied"}

    error, identifiers = _bulk_targets(user, slug, project_id, args)
    if error:
        return {"error": error}
    if not identifiers:
        return {"error": "No work items were given to remove from the module"}

    issues, missing = [], []
    for identifier in identifiers:
        issue = _resolve_issue(user, slug, project_id, str(identifier))
        if issue is None:
            missing.append(str(identifier))
        else:
            issues.append(issue)
    if not issues:
        return {"error": "None of the work items were found in this project"}

    removed_count = 0

    def write(issue):
        nonlocal removed_count
        # ``SoftDeletionQuerySet.delete`` returns the affected row count (an int),
        # not Django's ``(total, per-model)`` tuple.
        removed_count += ModuleIssue.objects.filter(
            module=module, issue=issue, deleted_at__isnull=True
        ).delete()

    set_current_user(user)
    try:
        rollback = bulk_apply(issues, write, _issue_identifier, "remove from module")
    finally:
        set_current_user(None)

    if rollback is not None:
        return rollback

    return {"module_id": str(module.id), "removed": removed_count, "missing": missing}


def _execute_move_work_items(user, slug, args, project, project_id):
    source = _resolve_module(user, slug, project_id, args.get("source_module_id") or "")
    if source is None:
        return {"error": "Source module not found or access denied"}
    target = _resolve_module(user, slug, project_id, args.get("target_module_id") or "")
    if target is None:
        return {"error": "Target module not found or access denied"}
    if source.id == target.id:
        return {"error": "The source and target modules are the same"}

    # With no identifiers and no scope, move every work item in the source.
    missing = []
    if args.get("identifiers") or args.get("scope"):
        error, identifiers = _bulk_targets(user, slug, project_id, args)
        if error:
            return {"error": error}
        issue_ids = []
        seen = set()
        for identifier in identifiers:
            issue = _resolve_issue(user, slug, project_id, str(identifier))
            if issue is None:
                missing.append(str(identifier))
            elif issue.id not in seen:
                seen.add(issue.id)
                issue_ids.append(issue.id)
    else:
        issue_ids = list(
            ModuleIssue.objects.filter(module=source, deleted_at__isnull=True).values_list("issue_id", flat=True)
        )

    if not issue_ids:
        if missing:
            return {"error": "None of the work items were found in this project"}
        return {"error": "The source module has no work items to move"}

    moved = 0
    set_current_user(user)
    try:
        # Remove-from-A and add-to-B happen in one transaction, so the move
        # is atomic: either every item lands in B or none do.
        with transaction.atomic():
            for issue_id in issue_ids:
                ModuleIssue.objects.get_or_create(
                    module=target,
                    issue_id=issue_id,
                    project_id=project_id,
                    workspace_id=project.workspace_id,
                )
                moved += ModuleIssue.objects.filter(
                    module=source, issue_id=issue_id, deleted_at__isnull=True
                ).delete()
    finally:
        set_current_user(None)

    return {
        "moved": moved,
        "source_module_id": str(source.id),
        "target_module_id": str(target.id),
        "missing": missing,
    }


def _execute_restore_module(user, slug, args, project, project_id):
    module = _resolve_module(user, slug, project_id, args.get("module_id") or "", include_archived=True)
    if module is None:
        return {"error": "Module not found or access denied"}
    if module.archived_at is None:
        return {"error": "The module is not archived"}
    set_current_user(user)
    try:
        module.archived_at = None
        module.save(update_fields=["archived_at", "updated_at"])
    finally:
        set_current_user(None)
    return {"id": str(module.id), "name": module.name, "restored": True}


def _execute_archive_module(user, slug, args, project, project_id):
    module = _resolve_module(user, slug, project_id, args.get("module_id") or "")
    if module is None:
        return {"error": "Module not found or access denied"}
    if module.status not in ("completed", "cancelled"):
        return {"error": "Only completed or cancelled modules can be archived"}
    set_current_user(user)
    try:
        module.archived_at = timezone.now()
        module.save(update_fields=["archived_at", "updated_at", "sort_order"])
    finally:
        set_current_user(None)
    return {"id": str(module.id), "name": module.name, "archived": True}


def _execute_delete_module(user, slug, args, project, project_id):
    module = _resolve_module(user, slug, project_id, args.get("module_id") or "", include_archived=True)
    if module is None:
        return {"error": "Module not found or access denied"}
    if module.created_by_id != user.id and not _is_project_admin(user, slug, project_id):
        return {"error": "Only the module creator or a project admin can delete it"}
    module_id, name = str(module.id), module.name
    set_current_user(user)
    try:
        module.delete()
        ModuleIssue.objects.filter(module_id=module_id).delete()
    finally:
        set_current_user(None)
    return {"id": module_id, "name": name, "deleted": True}

# ------------------------------------------------------------------
# Saved views
# ------------------------------------------------------------------


def _execute_add_work_items_to_module(user, slug, args, project, project_id):
    module = Module.objects.filter(pk=args.get("module_id"), project_id=project_id).first()
    if module is None:
        return {"error": "Module not found in this project"}

    error, identifiers = _bulk_targets(user, slug, project_id, args)
    if error:
        return {"error": error}
    if not identifiers:
        return {"error": "No work items were given to add to the module"}

    issues, missing = [], []
    for identifier in identifiers:
        issue = _resolve_issue(user, slug, project_id, identifier)
        if issue is None:
            missing.append(identifier)
        else:
            issues.append(issue)
    if not issues:
        return {"error": "None of the work items were found in this project"}

    def write(issue):
        ModuleIssue.objects.get_or_create(
            module=module,
            issue=issue,
            project_id=project_id,
            workspace_id=project.workspace_id,
        )

    set_current_user(user)
    try:
        rollback = bulk_apply(issues, write, _issue_identifier, "add to module")
    finally:
        set_current_user(None)

    if rollback is not None:
        return rollback

    return {"added": len(issues), "missing": missing}


def _describe_create_module(user, slug, args):
    items = args.get("items") or []
    suffix = f" with {len(items)} work item(s)" if items else ""
    return f"Create module “{args.get('name', '')}”{suffix}"


def _describe_create_modules(user, slug, args):
    items = args.get("items") or []
    return f"Create {len(items)} module(s)"


def _describe_update_module(user, slug, args):
    fields = _change_fields("update_module", args)
    return f"Update module {args.get('module_id', '')} ({', '.join(fields) or 'no fields'})"


def _describe_add_module_link(user, slug, args):
    return f"Add a link to module {args.get('module_id', '')}"


def _describe_remove_module_link(user, slug, args):
    return f"Remove a link from module {args.get('module_id', '')}"


def _describe_remove_work_items_from_module(user, slug, args):
    if args.get("scope"):
        resolved = _resolve_scope(user, slug, args.get("project_id", ""), args.get("scope"))
        if resolved is None:
            return "Remove work items from module (scope could not be resolved)"
        count, names = _scope_card_label(resolved["entries"])
        suffix = f" ({names})" if names else ""
        return f"Remove {count} work item(s) from module{suffix}"
    count = len(args.get("identifiers") or [])
    return f"Remove {count} work item(s) from module"


def _describe_move_work_items(user, slug, args):
    # The card must name both modules and how many items move, so resolve
    # each module to its name and work out the count up front.
    project = _resolve_project(user, slug, args.get("project_id", ""))
    project_id = str(project.id) if project is not None else ""
    source = _resolve_module(user, slug, project_id, args.get("source_module_id") or "") if project_id else None
    target = _resolve_module(user, slug, project_id, args.get("target_module_id") or "") if project_id else None
    from_name = source.name if source else (args.get("source_module_id") or "…")
    to_name = target.name if target else (args.get("target_module_id") or "…")
    if args.get("scope"):
        resolved = _resolve_scope(user, slug, args.get("project_id", ""), args.get("scope"))
        count = resolved["count"] if resolved is not None else 0
    elif args.get("identifiers"):
        count = len(args.get("identifiers") or [])
    elif source is not None:
        count = ModuleIssue.objects.filter(module=source, deleted_at__isnull=True).count()
    else:
        count = 0
    return f"Move {count} work item(s) from “{from_name}” to “{to_name}”"


def _describe_restore_module(user, slug, args):
    return f"Restore module {args.get('module_id', '')} from the archive"


def _describe_archive_module(user, slug, args):
    return f"Archive module {args.get('module_id', '')}"


def _describe_delete_module(user, slug, args):
    return f"Delete module “{args.get('module_id', '')}” permanently"


def _describe_add_work_items_to_module(user, slug, args):
    if args.get("scope"):
        resolved = _resolve_scope(user, slug, args.get("project_id", ""), args.get("scope"))
        if resolved is None:
            return "Add work items to module (scope could not be resolved)"
        count, names = _scope_card_label(resolved["entries"])
        suffix = f" ({names})" if names else ""
        return f"Add {count} work item(s) to module{suffix}"
    count = len(args.get("identifiers") or [])
    return f"Add {count} work item(s) to module"


def _validate_update_module(user, slug, args):
    if not _change_fields("update_module", args):
        allowed = ", ".join(_UPDATE_FIELDS["update_module"])
        return f"Nothing to change: name at least one field to update ({allowed})."
    return None


TOOLS = [
    Tool(
        name='create_module',
        tier="mutating",
        area='modules',
        schema={
            "type": "function",
            "function": {
                "name": "create_module",
                "description": (
                    "Propose creating a module in a project. Optionally set its status, lead, "
                    "members (user UUIDs) and dates, and create work items inside it in the same "
                    "step via `items`. Requires approval."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "name": {"type": "string"},
                        "description": {"type": "string", "description": "Optional plain-text description"},
                        "status": {
                            "type": "string",
                            "enum": ["backlog", "planned", "in-progress", "paused", "completed", "cancelled"],
                        },
                        "lead_id": {"type": "string", "description": "Optional user UUID, from get_project_context"},
                        "member_ids": {"type": "array", "items": {"type": "string"}, "description": "User UUIDs"},
                        "start_date": {"type": "string", "description": "YYYY-MM-DD"},
                        "target_date": {"type": "string", "description": "YYYY-MM-DD"},
                        "items": {
                            "type": "array",
                            "description": "Optional work items to create inside the module.",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "name": {"type": "string"},
                                    "description_html": {"type": "string"},
                                    "priority": {
                                        "type": "string",
                                        "enum": ["urgent", "high", "medium", "low", "none"],
                                    },
                                    "state_id": {"type": "string"},
                                },
                                "required": ["name"],
                            },
                        },
                    },
                    "required": ["project_id", "name"],
                },
            },
            },
        execute=_execute_create_module,
        describe=_describe_create_module,
    ),
    Tool(
        name='create_modules',
        tier="mutating",
        area='modules',
        schema={
            "type": "function",
            "function": {
                "name": "create_modules",
                "description": (
                    "Propose creating several modules in a project at once, in a single call "
                    "(one call for all of them). The user can edit each module's name, description, "
                    "status, lead, members and dates on the approval card. Requires approval."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "items": {
                            "type": "array",
                            "description": "The modules to create, in order.",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "name": {"type": "string"},
                                    "description": {"type": "string", "description": "Optional plain-text description"},
                                    "status": {
                                        "type": "string",
                                        "enum": [
                                            "backlog",
                                            "planned",
                                            "in-progress",
                                            "paused",
                                            "completed",
                                            "cancelled",
                                        ],
                                    },
                                    "lead_id": {
                                        "type": "string",
                                        "description": "Optional user UUID, from get_project_context",
                                    },
                                    "member_ids": {
                                        "type": "array",
                                        "items": {"type": "string"},
                                        "description": "User UUIDs",
                                    },
                                    "start_date": {"type": "string", "description": "YYYY-MM-DD"},
                                    "target_date": {"type": "string", "description": "YYYY-MM-DD"},
                                },
                                "required": ["name"],
                            },
                        },
                    },
                    "required": ["project_id", "items"],
                },
            },
            },
        execute=_execute_create_modules,
        describe=_describe_create_modules,
        editable_fields=frozenset(('items',)),
    ),
    Tool(
        name='update_module',
        tier="mutating",
        area='modules',
        schema={
            "type": "function",
            "function": {
                "name": "update_module",
                "description": (
                    "Propose changing a module: name, description, status, lead, members, or dates. "
                    "Fields left out are unchanged. Requires approval."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "module_id": {"type": "string", "description": "Module UUID"},
                        "name": {"type": "string"},
                        "description": {"type": "string"},
                        "status": {
                            "type": "string",
                            "enum": ["backlog", "planned", "in-progress", "paused", "completed", "cancelled"],
                        },
                        "lead_id": {
                            "type": "string",
                            "description": "User UUID; omit to keep the current lead, send null to clear",
                        },
                        "member_ids": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "User UUIDs; replaces the whole member list when provided",
                        },
                        "start_date": {"type": "string", "description": "YYYY-MM-DD"},
                        "target_date": {"type": "string", "description": "YYYY-MM-DD"},
                    },
                    "required": ["project_id", "module_id"],
                },
            },
            },
        execute=_execute_update_module,
        describe=_describe_update_module,
        validate=_validate_update_module,
    ),
    Tool(
        name='add_module_link',
        tier="mutating",
        area='modules',
        schema={
            "type": "function",
            "function": {
                "name": "add_module_link",
                "description": "Propose adding an external link (URL) to a module. Requires approval.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "module_id": {"type": "string"},
                        "url": {"type": "string"},
                        "title": {"type": "string", "description": "Optional short label"},
                    },
                    "required": ["project_id", "module_id", "url"],
                },
            },
            },
        execute=_execute_add_module_link,
        describe=_describe_add_module_link,
    ),
    Tool(
        name='remove_module_link',
        tier="mutating",
        area='modules',
        schema={
            "type": "function",
            "function": {
                "name": "remove_module_link",
                "description": "Propose removing a link from a module. Requires approval.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "module_id": {"type": "string"},
                        "link_id": {"type": "string", "description": "The link's UUID, from get module"},
                        "url": {"type": "string", "description": "Or match by the link's URL"},
                    },
                    "required": ["project_id", "module_id"],
                },
            },
            },
        execute=_execute_remove_module_link,
        describe=_describe_remove_module_link,
    ),
    Tool(
        name='remove_work_items_from_module',
        tier="mutating",
        area='modules',
        schema={
            "type": "function",
            "function": {
                "name": "remove_work_items_from_module",
                "description": (
                    "Propose removing existing work items from a module (they are not "
                    "deleted). Target them by explicit identifiers or by a scope (everything "
                    "in a module, state, saved view, or matching filters) resolved on the "
                    "server. Requires approval."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "module_id": {"type": "string"},
                        "identifiers": {"type": "array", "items": {"type": "string"}},
                        "scope": {
                            "type": "object",
                            "description": (
                                "Instead of listing identifiers, target every matching work item. "
                                "Either a saved view by id or name ({\"view_id\": \"...\"}), or filters: "
                                "module_ids, state_ids, state_group, priority, label_ids, assignee_ids, "
                                "cycle_ids, created_by_ids (arrays) or a query string; the flat names "
                                "module, state, label, assignee, cycle, created_by also work."
                            ),
                            "properties": {
                                "view_id": {"type": "string"},
                                "query": {"type": "string"},
                                "module_ids": {"type": "array", "items": {"type": "string"}},
                                "state_ids": {"type": "array", "items": {"type": "string"}},
                                "state_group": {"type": "array", "items": {"type": "string"}},
                                "priority": {"type": "array", "items": {"type": "string"}},
                                "label_ids": {"type": "array", "items": {"type": "string"}},
                                "assignee_ids": {"type": "array", "items": {"type": "string"}},
                                "cycle_ids": {"type": "array", "items": {"type": "string"}},
                                "created_by_ids": {"type": "array", "items": {"type": "string"}},
                                "module": {"type": "array", "items": {"type": "string"}},
                                "state": {"type": "array", "items": {"type": "string"}},
                                "label": {"type": "array", "items": {"type": "string"}},
                                "assignee": {"type": "array", "items": {"type": "string"}},
                                "cycle": {"type": "array", "items": {"type": "string"}},
                                "created_by": {"type": "array", "items": {"type": "string"}},
                            },
                        },
                    },
                    "required": ["project_id", "module_id"],
                },
            },
            },
        execute=_execute_remove_work_items_from_module,
        describe=_describe_remove_work_items_from_module,
    ),
    Tool(
        name='move_work_items',
        tier="mutating",
        area='modules',
        schema={
            "type": "function",
            "function": {
                "name": "move_work_items",
                "description": (
                    "Propose moving work items from one module to another in a single step. "
                    "With only the module ids given, moves every work item in the source module. "
                    "Target a subset with `identifiers` or a `scope` (a saved view or matching "
                    "filters) resolved on the server. The move is atomic: each item is removed "
                    "from the source and added to the target together. Requires approval."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "source_module_id": {"type": "string", "description": "The module to move work items from"},
                        "target_module_id": {"type": "string", "description": "The module to move work items to"},
                        "identifiers": {"type": "array", "items": {"type": "string"}},
                        "scope": {
                            "type": "object",
                            "description": (
                                "Instead of listing identifiers, target every matching work item. "
                                "Either a saved view by id or name ({\"view_id\": \"...\"}), or filters: "
                                "module_ids, state_ids, state_group, priority, label_ids, assignee_ids, "
                                "cycle_ids, created_by_ids (arrays) or a query string; the flat names "
                                "module, state, label, assignee, cycle, created_by also work."
                            ),
                            "properties": {
                                "view_id": {"type": "string"},
                                "query": {"type": "string"},
                                "module_ids": {"type": "array", "items": {"type": "string"}},
                                "state_ids": {"type": "array", "items": {"type": "string"}},
                                "state_group": {"type": "array", "items": {"type": "string"}},
                                "priority": {"type": "array", "items": {"type": "string"}},
                                "label_ids": {"type": "array", "items": {"type": "string"}},
                                "assignee_ids": {"type": "array", "items": {"type": "string"}},
                                "cycle_ids": {"type": "array", "items": {"type": "string"}},
                                "created_by_ids": {"type": "array", "items": {"type": "string"}},
                                "module": {"type": "array", "items": {"type": "string"}},
                                "state": {"type": "array", "items": {"type": "string"}},
                                "label": {"type": "array", "items": {"type": "string"}},
                                "assignee": {"type": "array", "items": {"type": "string"}},
                                "cycle": {"type": "array", "items": {"type": "string"}},
                                "created_by": {"type": "array", "items": {"type": "string"}},
                            },
                        },
                    },
                    "required": ["project_id", "source_module_id", "target_module_id"],
                },
            },
            },
        execute=_execute_move_work_items,
        describe=_describe_move_work_items,
        editable_fields=frozenset(('target_module_id',)),
    ),
    Tool(
        name='restore_module',
        tier="mutating",
        area='modules',
        schema={
            "type": "function",
            "function": {
                "name": "restore_module",
                "description": "Restore an archived module back to the active modules. Requires approval.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "module_id": {"type": "string"},
                    },
                    "required": ["project_id", "module_id"],
                },
            },
            },
        execute=_execute_restore_module,
        describe=_describe_restore_module,
    ),
    Tool(
        name='archive_module',
        tier="destructive",
        area='modules',
        schema={
            "type": "function",
            "function": {
                "name": "archive_module",
                "description": (
                    "Archive a module (reversible: it leaves the active list and can be restored). "
                    "Only completed or cancelled modules can be archived. Requires a separate destructive approval."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "module_id": {"type": "string"},
                    },
                    "required": ["project_id", "module_id"],
                },
            },
            },
        execute=_execute_archive_module,
        describe=_describe_archive_module,
    ),
    Tool(
        name='delete_module',
        tier="destructive",
        area='modules',
        schema={
            "type": "function",
            "function": {
                "name": "delete_module",
                "description": (
                    "Delete a module permanently. Cannot be undone. Requires a separate destructive "
                    "approval that names the module."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "module_id": {"type": "string"},
                    },
                    "required": ["project_id", "module_id"],
                },
            },
            },
        execute=_execute_delete_module,
        describe=_describe_delete_module,
    ),
    Tool(
        name='add_work_items_to_module',
        tier="mutating",
        area='modules',
        schema={
            "type": "function",
            "function": {
                "name": "add_work_items_to_module",
                "description": (
                    "Propose adding existing work items to a module. Target them by explicit "
                    "identifiers or by a scope (everything in a module, state, saved view, or "
                    "matching filters) resolved on the server. Requires approval."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "module_id": {"type": "string"},
                        "identifiers": {"type": "array", "items": {"type": "string"}},
                        "scope": {
                            "type": "object",
                            "description": (
                                "Instead of listing identifiers, target every matching work item. "
                                "Either a saved view by id or name ({\"view_id\": \"...\"}), or filters: "
                                "module_ids, state_ids, state_group, priority, label_ids, assignee_ids, "
                                "cycle_ids, created_by_ids (arrays) or a query string; the flat names "
                                "module, state, label, assignee, cycle, created_by also work."
                            ),
                            "properties": {
                                "view_id": {"type": "string"},
                                "query": {"type": "string"},
                                "module_ids": {"type": "array", "items": {"type": "string"}},
                                "state_ids": {"type": "array", "items": {"type": "string"}},
                                "state_group": {"type": "array", "items": {"type": "string"}},
                                "priority": {"type": "array", "items": {"type": "string"}},
                                "label_ids": {"type": "array", "items": {"type": "string"}},
                                "assignee_ids": {"type": "array", "items": {"type": "string"}},
                                "cycle_ids": {"type": "array", "items": {"type": "string"}},
                                "created_by_ids": {"type": "array", "items": {"type": "string"}},
                                "module": {"type": "array", "items": {"type": "string"}},
                                "state": {"type": "array", "items": {"type": "string"}},
                                "label": {"type": "array", "items": {"type": "string"}},
                                "assignee": {"type": "array", "items": {"type": "string"}},
                                "cycle": {"type": "array", "items": {"type": "string"}},
                                "created_by": {"type": "array", "items": {"type": "string"}},
                            },
                        },
                    },
                    "required": ["project_id", "module_id"],
                },
            },
            },
        execute=_execute_add_work_items_to_module,
        describe=_describe_add_work_items_to_module,
    ),
]

for _tool in TOOLS:
    registry.register(_tool)
