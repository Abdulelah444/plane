# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""modules Copilot tools."""

from plane.utils.copilot.base import Tool, registry
from plane.db.models import (
    Module,
    ModuleIssue,
    ModuleLink,
    Page,
    State,
)
from plane.utils.copilot._helpers import (
    _UPDATE_FIELDS,
    _active_workspace_member_ids,
    _bulk_targets,
    _can_write_project,
    _change_fields,
    _is_project_admin,
    _issue_identifier,
    _resolve_issue,
    _resolve_module,
    _resolve_project,
    _resolve_scope,
    _scope_card_label,
    scope_schema,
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
                item.get("priority") if item.get("priority") in ("urgent", "high", "medium", "low", "none") else "none"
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
        removed_count += ModuleIssue.objects.filter(module=module, issue=issue, deleted_at__isnull=True).delete()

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
                moved += ModuleIssue.objects.filter(module=source, issue_id=issue_id, deleted_at__isnull=True).delete()
    finally:
        set_current_user(None)

    return {
        "moved": moved,
        "source_module_id": str(source.id),
        "target_module_id": str(target.id),
        "missing": missing,
    }


def _execute_move_work_items_to_project(user, slug, args, project, project_id):
    """Move work items into another project: new project, new sequence, links resolved.

    The acting user must be an active member of *both* projects — the source is
    the calling project, the target is resolved from the caller's own
    membership — and only effective project members (not guests) may move their
    project's items. The move itself is documented in
    :mod:`plane.utils.copilot.transfer`.
    """
    from plane.utils.copilot import transfer

    if not _can_write_project(user, slug, project_id):
        return {"error": "Only project admins or members can move work items between projects"}
    target_project = _resolve_project(user, slug, args.get("target_project_id") or "")
    if target_project is None:
        return {"error": "Target project not found or access denied — you must be a member of it"}
    if str(target_project.id) == str(project_id):
        return {"error": "The source and target projects are the same"}
    if target_project.archived_at:
        return {"error": "The target project is archived; restore it before moving work items into it"}
    if not _can_write_project(user, slug, str(target_project.id)):
        return {"error": "You need write access to the target project to move work items into it"}

    resolved = transfer.resolve_targets(user, slug, project, args)
    if resolved is None:
        return {"error": "The scope (saved view or filters) could not be resolved"}
    if not resolved["ids"]:
        return {"error": "None of the work items were found in this project"}
    claimed = {str(raw) for raw in (args.get("identifiers") or [])}
    missing = [ref for ref in claimed if transfer._find_issue(project, ref) is None]  # noqa: SLF001

    planned = transfer.preview(project, target_project, resolved["entries"])
    try:
        set_current_user(user)
        try:
            outcome = transfer.move_issues(project, target_project, resolved["ids"])
        finally:
            set_current_user(None)
    except transfer.MoveError as error:
        return {"error": str(error)}

    result = {
        "moved": outcome["moved"],
        "count": len(outcome["moved"]),
        # The items as they were before the move, so the post-move snapshot (and
        # so the undo diff) can still find them now that they left the source.
        "resolved": [{"id": row.get("id"), "identifier": row.get("from")} for row in outcome["moved"]],
        "project_id": str(target_project.id),
        "target_project": {"id": str(target_project.id), "identifier": target_project.identifier},
        "dropped": {key: value for key, value in outcome["dropped"].items() if value},
        "message": (
            f"Moved {len(outcome['moved'])} work item(s) from {project.identifier} to {target_project.identifier}."
        ),
    }
    warnings = [warning for row in planned for warning in row["warnings"]]
    if warnings:
        result["warnings"] = sorted(set(warnings))
        result["message"] += " " + " ".join(result["warnings"])
    if missing:
        result["missing"] = missing
    return result


def _describe_move_work_items_to_project(user, slug, args):
    target = _resolve_project(user, slug, args.get("target_project_id") or "")
    source = _resolve_project(user, slug, args.get("project_id") or "")
    resolved = None
    if source is not None:
        from plane.utils.copilot import transfer

        resolved = transfer.resolve_targets(user, slug, source, args)
    count = resolved["count"] if resolved is not None else 0
    source_label = source.identifier if source is not None else (args.get("project_id") or "…")
    target_label = target.identifier if target is not None else (args.get("target_project_id") or "…")
    return f"Move {count} work item(s) from {source_label} to {target_label} (identifiers renumber in the target)"


def _validate_move_work_items_to_project(user, slug, args):
    if not args.get("identifiers") and not args.get("scope"):
        return "Nothing to move: name the work items (identifiers) or a scope."
    return None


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


# ------------------------------------------------------------------
# The module's workspace page
# ------------------------------------------------------------------

MAX_MODULE_PAGE_EXCERPT = 600
MODULE_PAGE_WRITE_ERROR = "Only project admins or members can change a module's page"


def _module_page_target(user, slug, args):
    """``(project, module, error)`` for a write to the module's page."""
    project = _resolve_project(user, slug, args.get("project_id"))
    if project is None:
        return None, None, "Project not found or access denied"
    project_id = str(project.id)
    if not _can_write_project(user, slug, project_id):
        return None, None, MODULE_PAGE_WRITE_ERROR
    module = _resolve_module(user, slug, project_id, args.get("module_id") or "")
    if module is None:
        return None, None, "Module not found or access denied"
    return project, module, None


def _run_get_module_page(user, slug, args):
    from plane.utils import module_page
    from plane.utils.copilot_text import markdown_of_html

    project = _resolve_project(user, slug, args.get("project_id"))
    if project is None:
        return {"error": "Project not found or access denied"}
    module = _resolve_module(user, slug, str(project.id), args.get("module_id") or "")
    if module is None:
        return {"error": "Module not found or access denied"}
    page = module_page.live_page(module)
    if page is None:
        return {
            "module_id": str(module.id),
            "module": module.name,
            "page_id": None,
            "name": None,
            "access": None,
            "excerpt": "",
            "message": "This module has no page.",
        }
    if page.owned_by_id != user.id and page.access != Page.PUBLIC_ACCESS:
        return {"error": "Page not found or access denied"}
    text = markdown_of_html(page.description_html or "").strip()
    excerpt = text[:MAX_MODULE_PAGE_EXCERPT]
    return {
        "module_id": str(module.id),
        "module": module.name,
        "page_id": str(page.id),
        "name": page.name,
        "access": "public" if page.access == Page.PUBLIC_ACCESS else "private",
        "excerpt": excerpt,
        "excerpt_truncated": len(text) > len(excerpt),
    }


def _execute_create_module_page(user, slug, args, project, project_id):
    from plane.utils import module_page

    if not _can_write_project(user, slug, project_id):
        return {"error": MODULE_PAGE_WRITE_ERROR}
    module = _resolve_module(user, slug, project_id, args.get("module_id") or "")
    if module is None:
        return {"error": "Module not found or access denied"}
    if error := module_page.already_linked_error(module):
        return {"error": error}
    name = str(args.get("name") or "").strip() or module.name
    if args.get("template_id"):
        page, error = module_page.create_page_from_template(user, slug, project, args["template_id"], name=name)
        if error:
            return {"error": error}
    else:
        page = module_page.create_blank_page(user, project, name=name)
    module_page.link_page(module, page)
    return {
        "module_id": str(module.id),
        "module": module.name,
        "id": str(page.id),
        "page_id": str(page.id),
        "name": page.name,
        "linked": True,
        "message": f"Created the page “{page.name}” for module “{module.name}”.",
    }


def _execute_link_module_page(user, slug, args, project, project_id):
    from plane.utils import module_page

    if not _can_write_project(user, slug, project_id):
        return {"error": MODULE_PAGE_WRITE_ERROR}
    module = _resolve_module(user, slug, project_id, args.get("module_id") or "")
    if module is None:
        return {"error": "Module not found or access denied"}
    if error := module_page.already_linked_error(module):
        return {"error": error}
    ref = args.get("page_id") or args.get("name")
    if not ref:
        return {"error": "Name the page to link (page_id or name)"}
    page, error = module_page.find_project_page(project, ref, by_name=True)
    if error:
        return {"error": error}
    module_page.link_page(module, page)
    return {
        "module_id": str(module.id),
        "module": module.name,
        "id": str(page.id),
        "page_id": str(page.id),
        "name": page.name,
        "linked": True,
        "message": f"Linked the page “{page.name}” to module “{module.name}”.",
    }


def _execute_unlink_module_page(user, slug, args, project, project_id):
    from plane.utils import module_page

    if not _can_write_project(user, slug, project_id):
        return {"error": MODULE_PAGE_WRITE_ERROR}
    module = _resolve_module(user, slug, project_id, args.get("module_id") or "")
    if module is None:
        return {"error": "Module not found or access denied"}
    if not module.page_id:
        return {"error": "This module has no page to unlink"}
    page = module.page
    page_name = page.name if page is not None else ""
    module_page.unlink_page(module)
    return {
        "module_id": str(module.id),
        "module": module.name,
        "page_id": None,
        "name": page_name,
        "unlinked": True,
        "message": f"Unlinked the page from module “{module.name}”. The page itself is kept.",
    }


def _describe_get_module_page(user, slug, args):
    return "Read the module's page"


def _describe_create_module_page(user, slug, args):
    from plane.utils import copilot_template

    project = _resolve_project(user, slug, args.get("project_id"))
    module = _resolve_module(user, slug, str(project.id), args.get("module_id") or "") if project is not None else None
    label = f"module “{module.name}”" if module is not None else "the module"
    template_id = args.get("template_id")
    if template_id:
        resolved = copilot_template.resolve_template(project, template_id, kind="page") if project else None
        template = resolved if not isinstance(resolved, str) else None
        template_label = f"“{template.name}”" if template else "a template"
        return f"Create a page for {label} from template {template_label}"
    return f"Create a page for {label}"


def _describe_link_module_page(user, slug, args):
    from plane.utils import module_page

    project = _resolve_project(user, slug, args.get("project_id"))
    module = _resolve_module(user, slug, str(project.id), args.get("module_id") or "") if project is not None else None
    module_label = f"module “{module.name}”" if module is not None else "the module"
    page_name = ""
    if project is not None:
        page, _error = module_page.find_project_page(
            project, args.get("page_id") or args.get("name") or "", by_name=True
        )
        page_name = page.name if page is not None else ""
    page_label = f"page “{page_name}”" if page_name else "a page"
    return f"Link {page_label} to {module_label}"


def _describe_unlink_module_page(user, slug, args):
    project = _resolve_project(user, slug, args.get("project_id"))
    module = _resolve_module(user, slug, str(project.id), args.get("module_id") or "") if project is not None else None
    return f"Unlink the page from module “{module.name}”" if module is not None else "Unlink the module's page"


def _validate_create_module_page(user, slug, args):
    from plane.utils import copilot_template, module_page

    project, module, error = _module_page_target(user, slug, args)
    if error:
        return error
    if problem := module_page.already_linked_error(module):
        return problem
    if args.get("template_id"):
        template = copilot_template.resolve_for_target(project, args.get("template_id"), "page")
        if isinstance(template, str):
            return template
        if not template.sections.exists():
            return f"“{template.name}” has no sections to apply."
    return None


def _validate_link_module_page(user, slug, args):
    from plane.utils import module_page

    project, module, error = _module_page_target(user, slug, args)
    if error:
        return error
    if problem := module_page.already_linked_error(module):
        return problem
    ref = args.get("page_id") or args.get("name")
    if not ref:
        return "Name the page to link (page_id or name)."
    _page, error = module_page.find_project_page(project, ref, by_name=True)
    return error


def _validate_unlink_module_page(user, slug, args):
    _project, module, error = _module_page_target(user, slug, args)
    if error:
        return error
    if not module.page_id:
        return "This module has no page to unlink."
    return None


TOOLS = [
    Tool(
        name="create_module",
        tier="mutating",
        area="modules",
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
        name="create_modules",
        tier="mutating",
        area="modules",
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
        editable_fields=frozenset(("items",)),
    ),
    Tool(
        name="update_module",
        tier="mutating",
        area="modules",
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
        name="get_module_page",
        tier="read",
        area="modules",
        schema={
            "type": "function",
            "function": {
                "name": "get_module_page",
                "description": (
                    "Read a module's workspace page: its page id, name, access and a short text "
                    "excerpt. Says the module has no page when none is linked."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "module_id": {"type": "string", "description": "Module UUID or name"},
                    },
                    "required": ["project_id", "module_id"],
                },
            },
        },
        run=_run_get_module_page,
        describe=_describe_get_module_page,
    ),
    Tool(
        name="create_module_page",
        tier="mutating",
        area="modules",
        schema={
            "type": "function",
            "function": {
                "name": "create_module_page",
                "description": (
                    "Propose creating the one page a module owns: a blank page, or one created "
                    "from a page template via `template_id` (page templates only; task templates "
                    "are refused). Named after the module unless `name` is given. Refused when "
                    "the module already has a page — unlink it first. Requires approval."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "module_id": {"type": "string", "description": "Module UUID or name"},
                        "template_id": {
                            "type": "string",
                            "description": "Optional page template id or name; omit for a blank page",
                        },
                        "name": {"type": "string", "description": "Optional page title; defaults to the module's name"},
                    },
                    "required": ["project_id", "module_id"],
                },
            },
        },
        execute=_execute_create_module_page,
        describe=_describe_create_module_page,
        validate=_validate_create_module_page,
    ),
    Tool(
        name="link_module_page",
        tier="mutating",
        area="modules",
        schema={
            "type": "function",
            "function": {
                "name": "link_module_page",
                "description": (
                    "Propose linking an existing page of this project to a module as its "
                    "workspace page. Name the page by `page_id` or by its exact `name` in the "
                    "project. Refused when the module already has a page — unlink it first. "
                    "Requires approval."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "module_id": {"type": "string", "description": "Module UUID or name"},
                        "page_id": {"type": "string", "description": "The page id (UUID)"},
                        "name": {"type": "string", "description": "Or the page's exact name in this project"},
                    },
                    "required": ["project_id", "module_id"],
                },
            },
        },
        execute=_execute_link_module_page,
        describe=_describe_link_module_page,
        validate=_validate_link_module_page,
    ),
    Tool(
        name="unlink_module_page",
        tier="mutating",
        area="modules",
        schema={
            "type": "function",
            "function": {
                "name": "unlink_module_page",
                "description": (
                    "Propose unlinking the page from a module. The page itself is kept in the "
                    "project. Requires approval."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "module_id": {"type": "string", "description": "Module UUID or name"},
                    },
                    "required": ["project_id", "module_id"],
                },
            },
        },
        execute=_execute_unlink_module_page,
        describe=_describe_unlink_module_page,
        validate=_validate_unlink_module_page,
    ),
    Tool(
        name="add_module_link",
        tier="mutating",
        area="modules",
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
        name="remove_module_link",
        tier="mutating",
        area="modules",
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
        name="remove_work_items_from_module",
        tier="mutating",
        area="modules",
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
                        "scope": scope_schema(),
                    },
                    "required": ["project_id", "module_id"],
                },
            },
        },
        execute=_execute_remove_work_items_from_module,
        describe=_describe_remove_work_items_from_module,
    ),
    Tool(
        name="move_work_items",
        tier="mutating",
        area="modules",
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
                        "scope": scope_schema(),
                    },
                    "required": ["project_id", "source_module_id", "target_module_id"],
                },
            },
        },
        execute=_execute_move_work_items,
        describe=_describe_move_work_items,
        editable_fields=frozenset(("target_module_id",)),
    ),
    Tool(
        name="move_work_items_to_project",
        tier="mutating",
        area="modules",
        schema={
            "type": "function",
            "function": {
                "name": "move_work_items_to_project",
                "description": (
                    "Propose moving work items from this project into another project. Each item gets "
                    "the target project's next number, so its identifier changes (PROJ-12 → NEWP-5). The "
                    "approval card lists every old → new identifier. Assignees who are not members of the "
                    "target are removed, and labels, the cycle or the module carry over only when the "
                    "target has one with the same name; the parent item and the estimate are cleared. The "
                    "move is atomic, and it can be undone. You must be a member of both projects. Name the "
                    "items with `identifiers` or a `scope` (a saved view or matching filters)."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string", "description": "The source project (UUID or identifier)"},
                        "target_project_id": {
                            "type": "string",
                            "description": "The target project (UUID or identifier)",
                        },
                        "identifiers": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": (
                                "Work items of the source project: UUIDs, PROJ-12 identifiers or bare numbers"
                            ),
                        },
                        "scope": scope_schema(),
                    },
                    "required": ["project_id", "target_project_id"],
                },
            },
        },
        execute=_execute_move_work_items_to_project,
        describe=_describe_move_work_items_to_project,
        validate=_validate_move_work_items_to_project,
        editable_fields=frozenset(("target_project_id",)),
    ),
    Tool(
        name="restore_module",
        tier="mutating",
        area="modules",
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
        name="archive_module",
        tier="destructive",
        area="modules",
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
        name="delete_module",
        tier="destructive",
        area="modules",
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
        name="add_work_items_to_module",
        tier="mutating",
        area="modules",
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
                        "scope": scope_schema(),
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
