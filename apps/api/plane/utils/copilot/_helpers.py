# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Shared resolution, scope and filter helpers for the Copilot tools.

These small functions are the glue every area module uses to resolve a project,
issue, module, page, view, vault file, member or label against the acting user's
own membership. They were lifted verbatim from ``ai_copilot`` when the tools
were split into one module per area; keeping them here (rather than duplicating
them per area) means a resolution rule lives in one place too.
"""

from __future__ import annotations

import re
from datetime import timedelta
from typing import Callable, Optional

from django.db.models import Q
from django.utils import timezone

from plane.db.models import (
    Cycle,
    DraftIssue,
    Issue,
    Label,
    Module,
    Notification,
    Project,
    ProjectMember,
    Sticky,
    WorkspaceMember,
    WorkspaceUserLink,
)
from plane.utils.copilot_registry import apply_issue_filters
from plane.utils.copilot_registry import entity as _registry_entity

# Used by ``get_project_context`` and the list readers to bound context size.
MAX_CONTEXT_ITEMS = 30

# How many identifiers a bulk/scope approval card previews before ellipsising.
_SCOPE_PREVIEW = 8


def _accessible_projects(user, slug: str):
    """Projects in the workspace the user is actually an active member of."""
    project_ids = ProjectMember.objects.filter(
        member=user,
        workspace__slug=slug,
        is_active=True,
    ).values_list("project_id", flat=True)
    return Project.objects.filter(workspace__slug=slug, pk__in=project_ids)


def _resolve_project(user, slug: str, project_ref: str) -> Optional[Project]:
    """Resolve a project the user can access, by UUID or identifier.

    Models frequently pass the project's identifier (``OWNIT``) rather than its
    UUID. ``filter(pk=<non-uuid>)`` raises ``ValidationError`` on a UUIDField,
    so resolve defensively and return None when nothing matches.
    """
    if not project_ref:
        return None
    if not isinstance(project_ref, (str, int)):
        return None
    projects = _accessible_projects(user, slug)
    try:
        project = projects.filter(pk=project_ref).first()
    except Exception:
        project = None
    if project is None:
        project = projects.filter(identifier__iexact=str(project_ref)).first()
    return project


def _chat_attachment_bytes(user, slug: str, attachment_id: str) -> Optional[tuple[bytes, str, str]]:
    """Stored bytes, content type and name of a chat attachment, or ``None``.

    Resolves against the acting user's own uploads in this workspace and reads
    through the internal storage client — never a public URL.
    """
    from plane.utils import copilot_attachment

    attachment = copilot_attachment.resolve(user, slug, attachment_id)
    if attachment is None:
        return None
    content = copilot_attachment.read_bytes(attachment)
    if content is None:
        return None
    attributes = attachment.attributes or {}
    return content, (attributes.get("type") or ""), (attributes.get("name") or "attachment")


def _issue_identifier(issue: Issue) -> str:
    """The human work-item identifier, e.g. ``OWNIT-12``.

    There is no ``identifier`` column on Issue in this fork: the identifier is
    ``project.identifier`` + ``-`` + ``sequence_id``.
    """
    return f"{issue.project.identifier}-{issue.sequence_id}"


def _display_name(user) -> str:
    """A member's readable name, mirroring ``copilot_registry._display``."""
    return getattr(user, "display_name", "") or getattr(user, "email", "") or str(user)


def _resolve_issue(
    user, slug: str, project_ref: str, identifier: str, include_archived: bool = False
) -> Optional[Issue]:
    """Resolve an issue by UUID ("7dad219a-…"), by identifier ("OWNIT-12"), or by
    bare sequence ("12", scoped to the project).

    ``include_archived`` also finds issues on the archive shelf, which the
    default ``issue_objects`` manager hides. Restoring an archived item needs
    this; ordinary reads and writes do not.
    """
    project = _resolve_project(user, slug, project_ref)
    if project is None:
        return None
    if include_archived:
        queryset = Issue.objects.filter(project_id=project.id, workspace__slug=slug).exclude(is_draft=True)
    else:
        queryset = Issue.issue_objects.filter(project_id=project.id, workspace__slug=slug)

    ref = str(identifier or "").strip()
    if not ref:
        return None

    # 1. UUID.
    try:
        issue = queryset.filter(pk=ref).first()
        if issue is not None:
            return issue
    except Exception:
        pass

    # 2. "PROJ-123" -> strip the project-identifier prefix, keep the sequence.
    prefix = project.identifier
    if prefix and ref.upper().startswith(f"{prefix.upper()}-"):
        ref = ref[len(prefix) + 1 :]

    # 3. Bare sequence.
    try:
        sequence = int(ref)
    except (ValueError, TypeError):
        return None
    return queryset.filter(sequence_id=sequence).first()


def _resolve_intake_item(user, slug: str, project_id: str, ref: str):
    """An intake item in the project, by its own UUID or its work item, or None."""
    from plane.db.models import IntakeIssue

    ref = str(ref or "").strip()
    if not ref:
        return None
    queryset = IntakeIssue.objects.filter(workspace__slug=slug, project_id=project_id)
    # 1. The IntakeIssue UUID itself.
    try:
        item = queryset.filter(pk=ref).first()
        if item is not None:
            return item
    except Exception:
        pass
    # 2. The underlying work item, by UUID or "PROJ-123".
    issue = _resolve_issue(user, slug, project_id, ref)
    if issue is None:
        return None
    return queryset.filter(issue_id=issue.id).order_by("-created_at").first()


def _resolve_module(user, slug: str, project_id: str, ref: str, include_archived: bool = False):
    """A module in the project, by UUID or name, or None."""
    queryset = Module.objects.filter(workspace__slug=slug, project_id=project_id)
    if not include_archived:
        queryset = queryset.filter(archived_at__isnull=True)
    ref = str(ref or "").strip()
    if not ref:
        return None
    try:
        module = queryset.filter(pk=ref).first()
        if module is not None:
            return module
    except Exception:
        pass
    return queryset.filter(name__iexact=ref).first()


def _resolve_cycle(user, slug: str, project_id: str, ref: str, include_archived: bool = False):
    """A cycle in the project, by UUID or name, or None."""
    queryset = Cycle.objects.filter(workspace__slug=slug, project_id=project_id)
    if not include_archived:
        queryset = queryset.filter(archived_at__isnull=True)
    ref = str(ref or "").strip()
    if not ref:
        return None
    try:
        cycle = queryset.filter(pk=ref).first()
        if cycle is not None:
            return cycle
    except Exception:
        pass
    return queryset.filter(name__iexact=ref).first()


def _resolve_vault_file(project: Project, *, path: Optional[str] = None, file_id: Optional[str] = None):
    """A file in the project's vault, by id or full path, or None.

    The document origin of a ``create_work_items`` proposal is a vault file:
    the model hands back either the file's ``vault_path`` (e.g. "/Specs/Tenancy.md")
    or its id — the UUID carried as a pinned ``vault_file`` context layer.
    """
    from plane.db.models import ProjectVaultFile

    files = ProjectVaultFile.objects.filter(project=project, deleted_at__isnull=True)
    file_id = (file_id or "").strip() or None
    if file_id:
        try:
            file = files.filter(pk=file_id).first()
        except Exception:
            file = None
        if file is not None:
            return file
    path = (path or "").strip().strip("/")
    if path:
        from plane.utils import copilot_vault

        folder_path, _, name = path.rpartition("/")
        folder = copilot_vault.resolve_folder(project, folder_path)
        if isinstance(folder, str):
            return None
        return files.filter(folder=folder, name=name).first()
    return None


def _resolve_page(user, slug: str, project_ref: str, ref: str, include_archived: bool = False):
    """A page the user can reach in the project, by UUID or name, or None.

    Scoped to pages shared into the project via an active ProjectPage link.
    ``include_archived`` also finds pages that were archived, which delete
    needs (a page must be archived before it can be deleted).
    """
    from plane.db.models import Page as PageModel
    from plane.db.models import ProjectPage as ProjectPageModel

    project = _resolve_project(user, slug, project_ref)
    if project is None:
        return None
    page_ids = ProjectPageModel.objects.filter(project_id=project.id, deleted_at__isnull=True).values_list(
        "page_id", flat=True
    )
    queryset = PageModel.objects.filter(workspace__slug=slug, pk__in=page_ids)
    if not include_archived:
        queryset = queryset.filter(archived_at__isnull=True)
    ref = str(ref or "").strip()
    if not ref:
        return None
    try:
        page = queryset.filter(pk=ref).first()
        if page is not None:
            return page
    except Exception:
        pass
    return queryset.filter(name__iexact=ref).first()


def _resolve_view(user, slug: str, ref: str, project_id: str | None = None):
    """A saved view by UUID or name, scoped to a project or the workspace, or None."""
    from plane.db.models import IssueView as IssueViewModel

    queryset = IssueViewModel.objects.filter(workspace__slug=slug, deleted_at__isnull=True)
    if project_id:
        queryset = queryset.filter(project_id=project_id)
    else:
        queryset = queryset.filter(project_id__isnull=True)
    ref = str(ref or "").strip()
    if not ref:
        return None
    try:
        view = queryset.filter(pk=ref).first()
        if view is not None:
            return view
    except Exception:
        pass
    return queryset.filter(name__iexact=ref).first()


def _resolve_label(user, slug: str, project_id: str, ref: str, include_deleted: bool = False):
    """A label in the project, by UUID or name, or None.

    ``include_deleted`` also finds soft-deleted labels, which the undo of a
    ``delete_label`` needs.
    """
    from plane.db.models import Label as LabelModel

    manager = LabelModel.all_objects if include_deleted else LabelModel.objects
    queryset = manager.filter(project_id=project_id)
    ref = str(ref or "").strip()
    if not ref:
        return None
    try:
        label = queryset.filter(pk=ref).first()
        if label is not None:
            return label
    except Exception:
        pass
    return queryset.filter(name__iexact=ref).first()


def _resolve_state(user, slug: str, project_id: str, ref: str, include_deleted: bool = False):
    """A non-triage workflow state in the project, by UUID or name, or None.

    Triage states are deliberately excluded: the Copilot never edits or deletes
    them, matching the state endpoints (``is_triage=False``). ``include_deleted``
    also finds soft-deleted states for undoing a ``delete_state``.
    """
    from plane.db.models import State as StateModel

    if include_deleted:
        queryset = StateModel.all_state_objects.filter(project_id=project_id, is_triage=False)
    else:
        queryset = StateModel.objects.filter(project_id=project_id)
    ref = str(ref or "").strip()
    if not ref:
        return None
    try:
        state = queryset.filter(pk=ref).first()
        if state is not None:
            return state
    except Exception:
        pass
    return queryset.filter(name__iexact=ref).first()


def _resolve_estimate(user, slug: str, project_id: str, ref: str):
    """An estimate scale in the project, by UUID or name, or None."""
    from plane.db.models import Estimate as EstimateModel

    queryset = EstimateModel.objects.filter(project_id=project_id)
    ref = str(ref or "").strip()
    if not ref:
        return None
    try:
        estimate = queryset.filter(pk=ref).first()
        if estimate is not None:
            return estimate
    except Exception:
        pass
    return queryset.filter(name__iexact=ref).first()


def _resolve_estimate_point(user, slug: str, project_id: str, ref: str):
    """An estimate point in the project, by UUID, or None."""
    from plane.db.models import EstimatePoint as EstimatePointModel

    queryset = EstimatePointModel.objects.filter(project_id=project_id)
    ref = str(ref or "").strip()
    if not ref:
        return None
    try:
        return queryset.filter(pk=ref).first()
    except Exception:
        return None


def _active_workspace_member_ids(slug: str) -> set[str]:
    """The user ids of the active members of a workspace."""
    return set(
        str(member_id)
        for member_id in WorkspaceMember.objects.filter(workspace__slug=slug, is_active=True).values_list(
            "member_id", flat=True
        )
    )


def _is_project_admin(user, slug: str, project_id: str) -> bool:
    return ProjectMember.objects.filter(
        project_id=project_id, member=user, workspace__slug=slug, role=20, is_active=True
    ).exists()


def _is_workspace_admin(user, slug: str) -> bool:
    return WorkspaceMember.objects.filter(workspace__slug=slug, member=user, role=20, is_active=True).exists()


def _can_edit_page(page, user) -> bool:
    """A page can be edited by its owner, or by any member when it is public."""
    return page.owned_by_id == user.id or page.access == 0  # 0 = public


def _resolve_workspace(slug: str):
    """The workspace for a slug, or None."""
    from plane.db.models import Workspace

    return Workspace.objects.filter(slug=slug).first()


def _is_workspace_member(user, slug: str) -> bool:
    return WorkspaceMember.objects.filter(workspace__slug=slug, member=user, is_active=True).exists()


def _can_write_project(user, slug: str, project_id: str) -> bool:
    """Whether the user can create work items in the project.

    Mirrors the drafts view's ``can_write_project``: an active ADMIN/MEMBER of
    the project (which must belong to the URL workspace), or a workspace ADMIN
    who is an active member of the project at any role.
    """
    from plane.db.models import ProjectMember as _ProjectMember

    role = (
        _ProjectMember.objects.filter(member=user, workspace__slug=slug, project_id=project_id, is_active=True)
        .values_list("role", flat=True)
        .first()
    )
    if role is None:
        return False
    if role in (20, 15):  # ADMIN, MEMBER
        return True
    return WorkspaceMember.objects.filter(member=user, workspace__slug=slug, role=20, is_active=True).exists()


def _notification_link(slug: str, entity_name, entity_identifier, project_id, data=None) -> str:
    """A relative deep link to the item an inbox notification is about.

    Work items use Plane's canonical ``/browse/PROJ-123/`` path when the
    notification's data carries the project identifier and sequence; everything
    else falls back to the ``/projects/<id>/…`` route. Redirects a caller to the
    workspace root when there is too little to form a link.
    """
    entity = (entity_name or "").strip().lower()
    eid = str(entity_identifier) if entity_identifier else None
    if entity == "issue" and isinstance(data, dict):
        issue = data.get("issue") or {}
        identifier = issue.get("identifier")
        sequence = issue.get("sequence_id")
        if identifier and sequence is not None:
            return f"/{slug}/browse/{identifier}-{sequence}/"
    if not project_id or not eid:
        return f"/{slug}"
    if entity == "issue":
        return f"/{slug}/projects/{project_id}/issues/{eid}"
    if entity == "module":
        return f"/{slug}/projects/{project_id}/modules/{eid}"
    if entity == "cycle":
        return f"/{slug}/projects/{project_id}/cycles/{eid}"
    if entity == "page":
        return f"/{slug}/projects/{project_id}/pages/{eid}"
    if entity == "project":
        return f"/{slug}/projects/{eid}/issues"
    return f"/{slug}/projects/{project_id}"


def _resolve_sticky(user, slug: str, ref: str):
    """A sticky owned by the user, by id, or None."""
    queryset = Sticky.objects.filter(workspace__slug=slug, owner=user)
    ref = str(ref or "").strip()
    if not ref:
        return None
    try:
        return queryset.filter(pk=ref).first()
    except Exception:
        return None


def _resolve_quick_link(user, slug: str, ref: str):
    """A quick link owned by the user, by id, or None."""
    queryset = WorkspaceUserLink.objects.filter(workspace__slug=slug, owner=user)
    ref = str(ref or "").strip()
    if not ref:
        return None
    try:
        return queryset.filter(pk=ref).first()
    except Exception:
        return None


def _resolve_draft(user, slug: str, ref: str):
    """A draft the user owns, by id. Drafts are private to their creator."""
    queryset = DraftIssue.objects.filter(workspace__slug=slug, created_by=user)
    ref = str(ref or "").strip()
    if not ref:
        return None
    try:
        return queryset.filter(pk=ref).first()
    except Exception:
        return None


def _resolve_notification(user, slug: str, ref: str):
    """A notification addressed to the user, by id, or None."""
    queryset = Notification.objects.filter(workspace__slug=slug, receiver=user)
    ref = str(ref or "").strip()
    if not ref:
        return None
    try:
        return queryset.filter(pk=ref).first()
    except Exception:
        return None


def _resolve_webhook(user, slug: str, ref: str):
    """A webhook in the workspace, by id, or None. Workspace admins only."""
    from plane.db.models import Webhook

    if not _is_workspace_admin(user, slug):
        return None
    ref = str(ref or "").strip()
    if not ref:
        return None
    try:
        return Webhook.objects.filter(workspace__slug=slug, pk=ref).first()
    except Exception:
        return None


def _resolve_workspace_project(user, slug: str, ref: str):
    """A project in the workspace, by UUID or identifier, regardless of the
    caller's project membership. Used by the workspace-admin project tools,
    which operate on any project in the workspace, not just the ones the admin
    is a member of."""
    from plane.db.models import Project as ProjectModel

    if not _is_workspace_admin(user, slug):
        return None
    ref = str(ref or "").strip()
    if not ref:
        return None
    queryset = ProjectModel.objects.filter(workspace__slug=slug)
    try:
        project = queryset.filter(pk=ref).first()
        if project is not None:
            return project
    except Exception:
        pass
    return queryset.filter(identifier__iexact=ref).first()


def _webhook_card(args: dict, prefix: str = "Create webhook") -> str:
    """The approval-card line for a webhook write.

    A webhook sends workspace data to an outside address, so the card must show
    the exact URL and the events before anything is created or changed. The
    signing secret is deliberately absent: it is never shown to the model or
    written to the chat.
    """
    url = (args.get("url") or "").strip()
    events = [name for name in ("project", "issue", "module", "cycle", "issue_comment") if args.get(name) is True]
    if not events:
        events = ["no events selected"]
    return f"{prefix} → {url or '(no url)'} — events: {', '.join(events)}"


def _notification_row(slug: str, notification) -> dict:
    """One notification, shaped for the inbox reads, with a link to its item."""
    data = notification.data if isinstance(notification.data, dict) else {}
    issue = data.get("issue") if isinstance(data.get("issue"), dict) else None
    row = {
        "id": str(notification.id),
        "title": notification.title,
        "entity_name": notification.entity_name,
        "entity_identifier": str(notification.entity_identifier) if notification.entity_identifier else None,
        "project_id": str(notification.project_id) if notification.project_id else None,
        "link": _notification_link(
            slug, notification.entity_name, notification.entity_identifier, notification.project_id, data
        ),
        "sender": notification.sender,
        "read_at": notification.read_at.isoformat() if notification.read_at else None,
        "created_at": notification.created_at.isoformat(),
    }
    if issue is not None:
        row["item_identifier"] = (
            f"{issue.get('identifier')}-{issue.get('sequence_id')}"
            if issue.get("identifier") and issue.get("sequence_id") is not None
            else None
        )
        row["item_name"] = issue.get("name")
    return row


# ---------------------------------------------------------------------------
# Saved-view filter translation. The tool accepts semantic work-item filters
# and produces both the legacy `filters` dict (from which IssueView.save()
# derives a `query`) and the modern `rich_filters` JSON the UI reads back and
# sends through IssueFilterSet as the `filters` query parameter.
# ---------------------------------------------------------------------------

_VIEW_PRIORITIES = ("urgent", "high", "medium", "low", "none")
_VIEW_STATE_GROUPS = ("backlog", "unstarted", "started", "completed", "cancelled")
_ACTIVE_STATE_GROUPS = ("backlog", "unstarted", "started")
_VIEW_DATE_EPOCH = "1970-01-01"
_VIEW_DATE_END = "9999-12-31"


def _rich_in(prop: str, values) -> dict:
    return {f"{prop}__in": ",".join(str(value) for value in values)}


def _rich_range(prop: str, start, end) -> dict:
    return {f"{prop}__range": f"{start},{end}"}


def _rich_exact(prop: str, value) -> dict:
    return {f"{prop}__exact": str(value)}


def _date_conditions(prop: str, value) -> list[dict]:
    """Map one semantic date filter to rich-filter condition dicts."""
    if value is None:
        return []
    if isinstance(value, str):
        token = value.strip().lower()
        today = timezone.now().date()
        if token in ("overdue", "past_due", "past due", "before today"):
            return [_rich_range(prop, _VIEW_DATE_EPOCH, today.isoformat())]
        if token == "today":
            return [_rich_exact(prop, today.isoformat())]
        if token in ("upcoming", "future", "due soon"):
            return [_rich_range(prop, (today + timedelta(days=1)).isoformat(), _VIEW_DATE_END)]
        if token in ("no_due_date", "none", "unset", "null", "any", "all"):
            # rich filters cannot express "is null"; a caller wanting that
            # should pass a concrete range instead.
            return []
        return [_rich_exact(prop, value)]
    if isinstance(value, dict):
        if value.get("range") and isinstance(value["range"], (list, tuple)) and len(value["range"]) == 2:
            return [_rich_range(prop, str(value["range"][0]), str(value["range"][1]))]
        if value.get("before"):
            return [_rich_range(prop, _VIEW_DATE_EPOCH, str(value["before"]))]
        if value.get("after"):
            return [_rich_range(prop, str(value["after"]), _VIEW_DATE_END)]
        if value.get("on"):
            return [_rich_exact(prop, str(value["on"]))]
        return []
    if isinstance(value, (list, tuple)) and len(value) == 2:
        return [_rich_range(prop, str(value[0]), str(value[1]))]
    return []


def _view_filter_payload(filters) -> tuple[dict, dict]:
    """Translate semantic filters into ``(legacy_filters, rich_filters)``."""
    if not isinstance(filters, dict):
        return {}, {}

    legacy: dict = {}
    rich: list[dict] = []

    priority = [p for p in (filters.get("priority") or []) if p in _VIEW_PRIORITIES]
    if priority:
        legacy["priority"] = priority
        rich.append(_rich_in("priority", priority))

    state_group = [g for g in (filters.get("state_group") or []) if g in _VIEW_STATE_GROUPS]
    if state_group:
        legacy["state_group"] = state_group
        rich.append(_rich_in("state_group", state_group))

    for arg_key, rich_prop, legacy_key in (
        ("state_ids", "state_id", "state"),
        ("assignee_ids", "assignee_id", "assignees"),
        ("label_ids", "label_id", "labels"),
        ("module_ids", "module_id", "module"),
        ("cycle_ids", "cycle_id", "cycle"),
        ("created_by_ids", "created_by_id", "created_by"),
        ("subscriber_ids", "subscriber_id", "subscriber"),
    ):
        ids = [str(x) for x in (filters.get(arg_key) or []) if x]
        if ids:
            legacy[legacy_key] = ids
            rich.append(_rich_in(rich_prop, ids))

    for date_key, prop in (("start_date", "start_date"), ("target_date", "target_date")):
        rich.extend(_date_conditions(prop, filters.get(date_key)))

    if filters.get("overdue"):
        today = timezone.now().date()
        # Overdue: due before/on today and still in an active state group
        # (not completed or cancelled).
        rich.append(_rich_range("target_date", _VIEW_DATE_EPOCH, today.isoformat()))
        rich.append(_rich_in("state_group", list(_ACTIVE_STATE_GROUPS)))

    if not rich:
        return legacy, {}
    rich_filters = rich[0] if len(rich) == 1 else {"and": rich}
    return legacy, rich_filters


# ---------------------------------------------------------------------------
# Mass-tool scope. The bulk write tools take a ``scope`` object — "everything in
# module A / state X / saved view Y" — alongside explicit identifiers, and this
# resolves it to a concrete ID list on the server, so the model never paginates
# hundreds of items by hand. ``apply_issue_filters`` (copilot_registry) is the
# engine; ``_view_filter_payload`` translates the semantic ``*_ids`` names that
# ``create_view`` already accepts.
# ---------------------------------------------------------------------------


def _scope_filters(scope: dict) -> dict:
    """Normalize a scope object into the flat filter form ``apply_issue_filters``
    consumes. Accepts the semantic ``*_ids`` names (translated by
    ``_view_filter_payload``) and the flat names the list layer sends
    (``module``, ``state``, ``label``, ``assignee``, ``cycle``, ...).
    """
    scope = scope if isinstance(scope, dict) else {}
    legacy, _ = _view_filter_payload(scope)
    # Flat keys ``_view_filter_payload`` does not already translate — merge them
    # verbatim so a scope can say ``{"module": [<id>], "state": [<name>]}``.
    for key in (
        "state",
        "state_group",
        "priority",
        "label",
        "labels",
        "assignee",
        "assignees",
        "created_by",
        "cycle",
        "module",
    ):
        value = scope.get(key)
        if isinstance(value, (list, tuple)):
            if value:
                legacy.setdefault(key, list(value))
        elif value not in (None, ""):
            legacy.setdefault(key, [value])
    # ``query`` is a single free-text search string, not a list.
    query = scope.get("query")
    if query not in (None, ""):
        if isinstance(query, (list, tuple)):
            query = query[0] if query else ""
        legacy.setdefault("query", str(query))
    return legacy


def _resolve_scope(user, slug: str, project_ref: str, scope) -> Optional[dict]:
    """Resolve a mass-tool scope object into a concrete work-item list.

    ``scope`` is either a saved view by id/name (``{"view_id": …}``) or a dict of
    work-item filters. Returns ``{"ids": [...], "entries": [{"id", "identifier",
    "name"}], "count": N}``; ``None`` when the scope does not resolve (a named
    view that is missing). The scope is scoped to the caller's project, so it can
    only ever resolve items the acting user could already see.
    """
    if not isinstance(scope, dict):
        return None

    project = _resolve_project(user, slug, project_ref)
    if project is None:
        return None
    return _resolve_scope_in_project(user, slug, project, scope)


def _resolve_scope_in_project(user, slug: str, project, scope) -> Optional[dict]:
    """``_resolve_scope`` for a project already resolved by the caller.

    The cross-project move resolves its source project through the acting
    user's membership in that project, which an unresolvable ``project_id``
    reference cannot express; this is the same engine applied to that project.
    """
    if not isinstance(scope, dict) or project is None:
        return None

    view_ref = scope.get("view_id") or scope.get("view")
    if view_ref:
        view = _resolve_view(user, slug, str(view_ref), str(project.id))
        if view is None:
            return None
        filters = view.filters if isinstance(view.filters, dict) else {}
    else:
        filters = _scope_filters(scope)

    queryset = Issue.issue_objects.select_related("project").filter(workspace__slug=slug, project_id=project.id)
    queryset = apply_issue_filters(queryset, filters)

    entries = [
        {"id": str(pk), "identifier": f"{project_identifier}-{sequence_id}", "name": name}
        for pk, project_identifier, sequence_id, name in queryset.values_list(
            "id", "project__identifier", "sequence_id", "name"
        )
    ]
    return {"ids": [entry["id"] for entry in entries], "entries": entries, "count": len(entries)}


def _scope_ids(user, slug: str, project_ref: str, scope) -> tuple[Optional[str], list]:
    """Resolve a scope to its concrete work-item UUIDs.

    Returns ``(error, ids)``: ``error`` is set when the scope could not be
    resolved (a named view that is missing), otherwise ``ids`` holds the matched
    work-item UUIDs.
    """
    if not isinstance(scope, dict):
        return None, []
    resolved = _resolve_scope(user, slug, project_ref, scope)
    if resolved is None:
        return "The scope (saved view or filters) could not be resolved", []
    return None, resolved["ids"]


def _bulk_targets(user, slug: str, project_ref: str, args: dict) -> tuple[Optional[str], list]:
    """Merge a bulk write's ``scope`` and explicit ``identifiers`` into one ordered
    id list (scope UUIDs first). Returns ``(error, identifiers)``; ``error`` is set
    only when a scope was supplied but could not be resolved.
    """
    explicit = args.get("identifiers") or []
    if not isinstance(explicit, list):
        explicit = []
    scope = args.get("scope")
    if not scope:
        return None, list(explicit)
    error, scope_ids = _scope_ids(user, slug, project_ref, scope)
    if error:
        return error, []
    return None, scope_ids + list(explicit)


def _scope_card_label(entries: list[dict]) -> tuple[int, str]:
    """``(count, names)`` for the approval card — ``names`` is a comma list of the
    first few identifiers, ellipsised when there are more."""
    names = [entry["identifier"] for entry in entries[:_SCOPE_PREVIEW]]
    listed = ", ".join(names) + ("…" if len(entries) > _SCOPE_PREVIEW else "")
    return len(entries), listed


def scope_schema() -> dict:
    """The one shared bulk-tool ``scope`` object.

    Advertises only the unambiguous ``*_ids`` filter names (plus ``state_group``,
    ``priority``, ``query`` and ``view_id``). The legacy flat aliases (``module``,
    ``state``, ``label``, ``assignee``, ``cycle``, ``created_by``) are deliberately
    absent from the schema: a bare ``module`` could mean a name or an id, while
    ``module_ids`` is unambiguously ids. ``_scope_filters`` still accepts the flat
    names at runtime as a compatibility shim, so an older, already-in-flight
    proposal keeps working, but the model is steered toward the exact form.
    """
    return {
        "type": "object",
        "description": (
            "Instead of listing identifiers, target every matching work item. "
            'Either a saved view by id or name ({"view_id": "..."}), or filters: '
            "module_ids, state_ids, state_group, priority, label_ids, assignee_ids, "
            "cycle_ids, created_by_ids (arrays) or a query string."
        ),
        "properties": {
            "view_id": {"type": "string"},
            "query": {"type": "string"},
            "module_ids": {"type": "array", "items": {"type": "string"}},
            "state_ids": {"type": "array", "items": {"type": "string"}},
            "state_group": {
                "type": "array",
                "items": {"type": "string", "enum": list(_VIEW_STATE_GROUPS)},
            },
            "priority": {
                "type": "array",
                "items": {"type": "string", "enum": list(_VIEW_PRIORITIES)},
            },
            "label_ids": {"type": "array", "items": {"type": "string"}},
            "assignee_ids": {"type": "array", "items": {"type": "string"}},
            "cycle_ids": {"type": "array", "items": {"type": "string"}},
            "created_by_ids": {"type": "array", "items": {"type": "string"}},
        },
    }


def _date_filter_schema(description: str, tokens: tuple[str, ...]) -> dict:
    """A typed date for a list filter: a semantic token or a range object."""
    return {
        "oneOf": [
            {"type": "string", "enum": list(tokens)},
            {
                "type": "object",
                "properties": {
                    "before": {"type": "string", "description": "YYYY-MM-DD upper bound (inclusive)"},
                    "after": {"type": "string", "description": "YYYY-MM-DD lower bound (inclusive)"},
                    "on": {"type": "string", "description": "YYYY-MM-DD exact day"},
                    "range": {
                        "type": "array",
                        "items": {"type": "string"},
                        "minItems": 2,
                        "maxItems": 2,
                        "description": "[start, end] both YYYY-MM-DD",
                    },
                },
            },
        ],
        "description": description,
    }


def work_item_filters_schema() -> dict:
    """The typed ``filters`` object for ``search_work_items``.

    Shared by the search and list paths: state, priority, assignee, label, cycle
    and module filters, plus dates (``target_date``/``start_date`` with the
    ``overdue`` / ``due this week`` tokens) and created/updated ranges.
    """
    return {
        "type": "object",
        "description": (
            "Optional filters in the same flat form the on-screen list reports. "
            "Pass ids (or, for state/assignee/label, names/emails) as arrays. "
            "Dates accept a semantic token or a {before, after, on, range} object."
        ),
        "properties": {
            "query": {"type": "string", "description": "Free text matched against work-item titles"},
            "state": {"type": "array", "items": {"type": "string"}, "description": "State UUIDs or names"},
            "state_group": {
                "type": "array",
                "items": {"type": "string", "enum": list(_VIEW_STATE_GROUPS)},
            },
            "priority": {
                "type": "array",
                "items": {"type": "string", "enum": list(_VIEW_PRIORITIES)},
            },
            "assignee": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Member ids, emails or display names",
            },
            "label": {"type": "array", "items": {"type": "string"}, "description": "Label UUIDs or names"},
            "cycle": {"type": "array", "items": {"type": "string"}, "description": "Cycle UUIDs or names"},
            "module": {"type": "array", "items": {"type": "string"}, "description": "Module UUIDs or names"},
            "created_by": {"type": "array", "items": {"type": "string"}, "description": "Creator user UUIDs"},
            "start_date": _date_filter_schema(
                "Work-item start date — a token or a {before, after, on, range} object.",
                ("today", "past", "upcoming", "no_start_date"),
            ),
            "target_date": _date_filter_schema(
                "Work-item due date — a token or a {before, after, on, range} object.",
                ("overdue", "today", "upcoming", "due_this_week", "due_this_month", "no_due_date"),
            ),
            "created_at": _date_filter_schema(
                "When the work item was created — a {before, after, on, range} object.",
                ("today",),
            ),
            "updated_at": _date_filter_schema(
                "When the work item was last updated — a {before, after, on, range} object.",
                ("today",),
            ),
            "overdue": {
                "type": "boolean",
                "description": "Due before/on today and still in an active state group",
            },
            "due_this_week": {
                "type": "boolean",
                "description": "Due this week (today through Sunday) and not completed",
            },
            "order_by": {"type": "string", "description": "e.g. -created_at, -updated_at, target_date, priority"},
        },
    }


def _is_uuid(value) -> bool:
    """True when ``value`` parses as a UUID (mirrors ``copilot_registry._is_uuid``)."""
    from uuid import UUID

    try:
        UUID(str(value))
        return True
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Activity lines. A read tool's step line names what it is reading, in plain
# English: the work item's identifier, the project, the search words. The
# pieces below are shared by the general tools (list/get/search/describe) and
# by the area tools, so every line is grammatical, free of raw ids and bounded
# to one short line.
# ---------------------------------------------------------------------------

# One step line never exceeds this; the panel shows a single line per step.
STEP_LINE_MAX = 100

# The plural a general tool's line reads against, e.g. "Listing pages".
_ENTITY_PLURALS = {
    "work_item": "work items",
    "comment": "comments",
    "module": "modules",
    "view": "views",
    "cycle": "cycles",
    "page": "pages",
    "intake_item": "intake items",
    "sticky": "stickies",
    "quick_link": "quick links",
    "draft": "draft work items",
    "notification": "notifications",
    "memory": "memories",
    "project": "projects",
    "member": "members",
    "export": "exports",
    "webhook": "webhooks",
    "agent_rule": "agent rules",
    "vault_file": "vault files",
    "template": "templates",
    "label": "labels",
    "state": "states",
    "estimate": "estimates",
}

# Keys whose value is a query string worth showing, in the order that reads
# best: the exact target first, then the scope, then the search words.
_TARGET_KEYS = (
    "identifier",
    "id",
    "name",
    "path",
    "work_item",
    "view",
    "module",
    "cycle",
    "label",
    "state",
    "template",
    "query",
    "project_id",
)

# On a work item, these are the item itself — read bare ("Reading OWNIT-12").
_WORK_ITEM_WORDS = ("identifier", "id", "name")

# The keys that name one object by a machine id. A uuid is never printed: it is
# resolved to the object's human name first (or, failing that, its noun).
_ID_KEYS = ("id", "identifier")

# How a resolved id reads in front of its name: "Reading the project \"OWNIT\"".
# The article is already there ("the project"), so the line never repeats it.
# The words that start a noun phrase rather than an object's name.
_ARTICLES = frozenset({"a", "an", "the"})

_NOUN_PHRASE = {
    "work_item": "work item",
    "page": "the page",
    "cycle": "the cycle",
    "view": "the view",
    "label": "the label",
    "state": "the state",
    "project": "the project",
}

# Keys that head a search rather than name one item.
_QUERY_KEYS = ("query",)

# The project a read is scoped to ("pages in OWNIT").
_SCOPE_KEYS = ("project_id",)


def _clean_step_text(value) -> str:
    """A short, one-line, id-free version of a value for an activity line.

    A UUID says nothing to a reader, so it becomes an empty string (and the
    caller falls through to a generic phrase). Everything else is trimmed,
    collapsed to one line and capped, so no value can break the layout.
    """
    if value is None or isinstance(value, (dict, list, tuple, set)):
        return ""
    text = " ".join(str(value).split())
    if not text or _is_uuid(text):
        return ""
    text = text.replace("_", " ")
    if len(text) > 60:
        text = text[:59].rstrip() + "…"
    return text


def _clip_step_line(text: str) -> str:
    text = " ".join(str(text or "").split())
    if len(text) > STEP_LINE_MAX:
        text = text[: STEP_LINE_MAX - 1].rstrip(" ,:;") + "…"
    return text


def target_phrase(entity_key, args) -> str:
    """The grammatical object of an activity line, e.g. ``page "Q3 roadmap"``.

    Used as ``f"Reading {target_phrase(entity, args)}"``, so the phrase is a noun
    phrase with a leading article only where it reads naturally ("the OWNIT
    project", "work items" — never "the work items"). Resolution order:

    1. a human identifier or name from the arguments: "page \"Renewals\"",
       "the OWNIT project", "work items matching \"tenancy\""; a work item's
       identifier is read bare ("OWNIT-12");
    2. only an id: it resolves to the object's human name ("the project
       \"OWNIT\""), or to the object's noun when nothing resolves. An id is
       never printed;
    3. no selector at all: the entity's noun ("pages", "a page"), and
       ``"this item"`` when even the entity is unknown.

    A ``get`` whose only selector is a project identifier is reading that
    project, not searching inside it — the model sends ``query`` for a scope as
    often as for a search. Never raises: a malformed key or arguments object
    yields the fallback.
    """
    try:
        raw_key = entity_key if isinstance(entity_key, str) else ""
        spec = _registry_entity(raw_key.strip())
        # Prefer the registry key and plural; a bare or unknown key still gets a
        # readable noun instead of a machine string.
        key = spec.key if spec is not None else raw_key.strip().lower().replace(" ", "_")
        plural = _ENTITY_PLURALS.get(key)
        if plural is None:
            plural = ("items" if spec is not None else "") or (
                key.replace("_", " ").strip() + "s" if key and key.isidentifier() else ""
            )
        if plural == "stickies":
            singular = "sticky"
        elif plural.endswith("ies"):
            singular = plural[:-3] + "y"
        elif plural.endswith("s") and not plural.endswith("ss"):
            singular = plural[:-1]
        else:
            singular = plural if plural and plural != "items" else "item"
        # The phrase when nothing at all can be named ("a page", "the file").
        article = _NOUN_ARTICLES.get(singular, "the")
        noun = f"{article} {singular}"

        args = args if isinstance(args, dict) else {}
        # Filters nest the scope (project_id) and the target (query, id…).
        filters: dict = {}
        nested = args.get("filters")
        if isinstance(nested, dict):
            filters = nested
        section = _clean_step_text(args.get("section"))

        def raw(name):
            """The value a key was given, filters first, as the model sent it."""
            for source in (filters, args):
                value = (source or {}).get(name)
                if value not in (None, ""):
                    return value
            return None

        def pick(keys) -> str:
            """The first printable value among ``keys``; an id is not printable."""
            for name in keys:
                found = _clean_step_text(raw(name))
                if found:
                    return found
            return ""

        # The first key carrying a value decides how the phrase reads, so a
        # scope ("the OWNIT project") wins over the target it scopes, and a
        # search ("pages matching …") over a bare entity. An id carries a value
        # without being printable, which is why it is resolved rather than read.
        supplied = tuple(name for name in _TARGET_KEYS if raw(name) not in (None, ""))
        first = supplied[0] if supplied else ""

        # A call that named an object by its machine id still names it: the id
        # resolves to the object's human name, and an id is never printed.
        id_key = next(
            (name for name in _ID_KEYS if raw(name) not in (None, "") and _is_uuid(str(raw(name)).strip())),
            "",
        )
        if id_key:
            value = _reference_name(key, raw(id_key), "name")
            if key == "work_item":
                # A work item reads as itself: "OWNIT-12", or "the work item".
                if value and value.split()[0] not in _ARTICLES:
                    return _with_section(value, section)
                return _with_section("the work item", section)
            if value and value.split()[0] not in _ARTICLES:
                # "Reading the project \"OWNIT\"" — the object it touched, named.
                return _with_section(f'{_NOUN_PHRASE.get(key, "the " + singular)} "{value}"', section)
            if len(supplied) == 1:
                # Nothing resolved and it named nothing else: the object's noun.
                return _with_section(noun, section)

        target = pick(_TARGET_KEYS)

        # A scope is named by the project's identifier. A scope whose id did not
        # resolve is not a name: the listing says its noun ("pages"), never
        # "the a page project".
        scope_name = ""
        scoped = next((name for name in _SCOPE_KEYS if raw(name) not in (None, "")), "")
        if scoped:
            scope_name = _reference_name("project", raw(scoped), "name")
            if not scope_name or scope_name.split()[0] in _ARTICLES:
                scope_name = ""
            elif first not in _TARGET_KEYS or first == "project_id":
                # No target at all, so the scope is the subject ("the OWNIT
                # project"). A call that named its target keeps it ("page
                # \"Renewals\""), and a search keeps its words ("pages
                # matching …").
                first = scoped
                target = scope_name
            if not scope_name and first not in _QUERY_KEYS:
                # A scope that is not a name names nothing: the listing says
                # its noun ("pages"), never "the a page project".
                target = ""
                first = ""

        scoped_on_a_project = (
            first == "query"
            and bool(filters.get("project_id") or args.get("project_id"))
            and bool(re.fullmatch(r"[A-Z][A-Z0-9_]{1,15}", target or ""))
        )

        if not target:  # no target at all: the entity's noun, never an id
            # A listing reads "pages"; one read reads "a page".
            if first in _QUERY_KEYS or not first:
                return _with_section(plural, section)
            phrase = "an item" if singular == "item" else f"a {singular}"
        elif key == "work_item" and (first in _WORK_ITEM_WORDS or scoped_on_a_project):
            # "Reading OWNIT-12", never "Reading work item \"OWNIT-12\"".
            phrase = target
        elif key == "project" and first != "query":
            phrase = f"the {target} project"
        elif first in _QUERY_KEYS:
            project_in_query = (
                key in ("project", "work_item", "module", "cycle", "page", "intake")
                and args.get("project_id") in (None, "")
                and re.fullmatch(r"[A-Z][A-Z0-9_]{1,15}", target or "")
            )
            phrase = f"the {target} project" if project_in_query else f'{plural} matching "{target}"'
        elif first in _SCOPE_KEYS and scope_name:
            # A scope alone is a listing; scoped to a project it reads as "the
            # OWNIT project" — whoever listed it.
            phrase = f"the {scope_name} project"
        else:
            phrase = f'{singular} "{target}"'
        return _with_section(phrase, section)
    except Exception:  # noqa: BLE001 - a label must never raise
        return "this item"


def _with_section(phrase: str, section: str) -> str:
    """The phrase, naming the heading a read jumped to: `, section "h2"`."""
    if section:
        phrase = f'{phrase}, section "{section}"'
    return _clip_step_line(phrase)


def _step_line(text: str) -> str:
    """Collapse an activity line to one line, capped at :data:`STEP_LINE_MAX`."""
    return _clip_step_line(text)


# The model (key, kind): which entity's column a UUID in ``args`` belongs to,
# and whether the step line shows the whole column ("page name") or its last
# part ("vault file" -> its basename).
_REFERENCE_KEYS = {
    "identifier": ("work_item", "identifier"),
    "work_item_id": ("work_item", "identifier"),
    "issue_id": ("work_item", "identifier"),
    "page_id": ("page", "name"),
    "module_id": ("module", "name"),
    "cycle_id": ("cycle", "name"),
    "project_id": ("project", "identifier"),
    "view_id": ("view", "name"),
    "label_id": ("label", "name"),
    "state_id": ("state", "name"),
    "member_id": ("member", "name"),
    "assignee_id": ("member", "name"),
    "attachment_id": ("attachment", "basename"),
    "file_id": ("vault_file", "basename"),
}

# A reference never travels raw to the panel; one that will not resolve is
# reported as a plain noun instead — "Reading a page", never "Reading 7dad…".
_REFERENCE_NOUNS = {
    "work_item": "a work item",
    "page": "a page",
    "module": "a module",
    "cycle": "a cycle",
    "project": "a project",
    "view": "a view",
    "label": "a label",
    "state": "a state",
    "member": "a member",
    "attachment": "a file",
    "vault_file": "a vault file",
    "document": "a document",
}

# A paged file read carries the heading id it jumped to ("h2"); the heading's
# name is what the reader recognises.
_SECTION_IDS = {"h1", "h2", "h3", "h4", "h5", "h6"}

# The scope of the activity line being built: ``{"workspace": slug, "names":
# {(entity, id): name}}``. A step line resolves the ids it carries once, before
# it is built (:func:`_prime_activity_line`), so a read that pages a 24-page
# document names the same page 24 times with a single lookup. It is created per
# call and discarded with the line, so no name can outlive the call that
# resolved it — or leak into another turn, thread or test.
_active_scope: dict = {}


def _last_part(value) -> str:
    """The last non-empty path part: ``"/Specs/Tenancy.md"`` -> ``"Tenancy.md"``."""
    parts = [part for part in str(value or "").split("/") if part]
    return parts[-1] if parts else ""


def _safe_path(value):
    """A file path fit for a step line, or ``None`` when it carries an id.

    A path is the one place an id can ride along unseen (``/<uuid>.md``), so a
    path with a UUID in any part is not printed at all: the caller then names
    the file itself, which is the only thing worth knowing.
    """
    text = _clean_step_text(value)
    for part in text.split("/"):
        part = part.strip(" .")
        stem = part.rsplit(".", 1)[0] if "." in part else part
        if _is_uuid(part) or _is_uuid(stem):
            return None
    # ``_clean_step_text`` blanks a UUID-bearing value ("<uuid>.md" keeps only
    # its extension), so empty means "nothing printable", not "no path".
    return text or None


def _reference_value(entity: str, kind: str, value, workspace) -> Optional[str]:
    """Look one entity up by its machine id; its display name, or ``None``.

    One indexed lookup on the primary key. A row is only reported when it lives
    in the workspace the turn runs in, so a stray id from another workspace can
    never be named back to this one.
    """
    from plane.db.models import Cycle, Issue, Module, Page, Project, ProjectVaultFile
    from plane.db.models import Label as LabelModel
    from plane.db.models import ProjectPage as ProjectPageModel
    from plane.db.models import State as StateModel
    from plane.db.models import User
    from plane.utils import copilot_attachment

    if entity == "work_item":
        issue = Issue.all_objects.filter(pk=value).values("project__identifier", "sequence_id").first()
        if issue is None or issue["sequence_id"] is None:
            return None
        return f"{issue['project__identifier']}-{issue['sequence_id']}"
    if entity == "vault_file":
        row = (
            ProjectVaultFile.objects.filter(pk=value, deleted_at__isnull=True)
            .values("name", "project__workspace__slug")
            .first()
        )
        if row is None or (workspace and row["project__workspace__slug"] != workspace):
            return None
        return _last_part(row["name"])
    if entity == "attachment":
        if not workspace:
            return None
        asset = copilot_attachment.resolve_by_id(workspace, value)
        if asset is None:
            return None
        return _last_part((asset.attributes or {}).get("name") or "")
    if entity == "member":
        member = User.objects.filter(pk=value).values("first_name", "last_name", "email").first()
        if member is None:
            return None
        name = " ".join(part for part in (member["first_name"], member["last_name"]) if part).strip()
        return name or member["email"] or ""
    if entity == "project":
        row = Project.objects.filter(pk=value, workspace__slug=workspace).values("identifier").first()
        if row is None:
            return None
        return row["identifier"]
    if entity == "page":
        # A page reaches a project through ProjectPage, not a foreign key.
        page = Page.objects.filter(pk=value).values("name", "workspace__slug").first()
        if page is None:
            return None
        if page["workspace__slug"] == workspace:
            return page["name"] or None
        shared = ProjectPageModel.objects.filter(
            page_id=value, project__identifier__iexact=workspace, deleted_at__isnull=True
        ).exists()
        return (page["name"] or None) if shared else None
    scoped = {
        "module": Module,
        "cycle": Cycle,
        "label": LabelModel,
        "state": StateModel,
    }
    # ``workspace`` is a slug, or (as step lines often get it) a project's
    # identifier; a row is named only when it belongs to one of them.
    row = (
        scoped[entity]
        .objects.filter(pk=value)
        .filter(Q(workspace__slug=workspace) | Q(project__identifier__iexact=workspace))
        .values("name")
        .first()
    )
    return (row or {}).get("name") or None


def _reference_name(entity, value, kind: str = "name", workspace=None, display=None) -> str:
    """The human name a step line shows for a machine id, or a plain noun.

    Every read-tool label goes through here before it is printed, so the panel
    never shows a raw UUID. A UUID is looked up once per turn (see
    :func:`_prime_reference_names`) and the lookup is remembered; anything that
    fails to resolve — wrong workspace, deleted row, no database at all —
    degrades to the entity's noun ("a page", "the file"), never to the id.

    ``display`` stores a name a tool already resolved (``read_page`` finds its
    page by name or id; the resolver's job is only to know which), so that
    lookup is never repeated.
    """
    entity = entity if isinstance(entity, str) else ""
    noun = _REFERENCE_NOUNS.get(entity, "an item")
    try:
        if not _is_uuid(value):
            return _clean_step_text(value) or noun
        value = str(value)
        # A name belongs to the workspace it was resolved in: asking for the
        # same id under another workspace resolves again rather than borrowing.
        scope_workspace = workspace or _active_scope.get("workspace")
        names = _active_scope.setdefault("names", {})
        key = (entity, value, scope_workspace)
        if display is not None:
            names[key] = _clean_step_text(display) or noun
            return names[key]
        if key not in names:
            try:
                name = _reference_value(entity, kind, value, scope_workspace)
            except Exception:  # noqa: BLE001 - a lookup must never raise
                name = None
            names[key] = _clean_step_text(name) or noun
        return names[key]
    except Exception:  # noqa: BLE001 - a label must never raise
        return noun


def _prime_reference_names(user, slug: str, args) -> None:
    """Fill the step-line name cache for one tool call, on one connection slot.

    ``_reference_name`` is called when the step line is built, which may be on
    a worker thread. Resolving here — on the connection slot the read is about
    to use — means the worker only reads the cache: each id is resolved once,
    in one indexed lookup, and a resolver that cannot reach the database
    degrades to the plain noun instead of failing the line.
    """
    if isinstance(slug, str) and slug:
        _active_scope["workspace"] = slug
    if not isinstance(args, dict):
        return
    for key, (entity, kind) in _REFERENCE_KEYS.items():
        value = args.get(key)
        if isinstance(value, str) and _is_uuid(value.strip()):
            _reference_name(entity, value.strip(), kind)
    # A general tool names its object through ``entity``: an id in ``id`` or
    # ``query`` is that object's, not another entity's.
    spec = _registry_entity(args.get("entity"))
    if spec is not None:
        kind = "identifier" if spec.key == "project" else "name"
        for key in ("id", "identifier", "query"):
            value = args.get(key)
            if isinstance(value, str) and _is_uuid(value.strip()):
                _reference_name(spec.key, value.strip(), kind)


def _prime_activity_line(tool: str, args, user=None, slug: str = "", fresh: bool = True) -> None:
    """Resolve the ids a tool call needs before its activity line is built.

    ``fresh`` starts a new scope (the default: one tool call, one scope). A
    read that pages through a document passes ``fresh=False`` so each page
    reuses the name resolved for the first, instead of looking it up again.

    Never raises: naming a step is cosmetic, so a failure here leaves the scope
    cold and the line says the plain noun.
    """
    from plane.utils.copilot.base import registry
    from plane.utils.exception_logger import log_exception

    # A fresh scope per call: ids resolved here are reused by every page of
    # the same read, and by nothing after it. A tool whose labels need more
    # than the shared keys primes that too, through ``prime``.
    if fresh:
        _active_scope.clear()
    try:
        _prime_reference_names(user, slug, args)
        entry = registry.get(tool)
        prime = entry.prime if entry is not None else None
        if prime is not None:
            prime(user, slug, args if isinstance(args, dict) else {})
    except Exception as e:  # noqa: BLE001 - a label must never end a turn
        log_exception(e)


def _section_name(section) -> str:
    """The heading a paged read jumped to: ``"h2"`` stays an id, a name is a name."""
    text = _clean_step_text(section)
    return "" if text.strip().lower() in _SECTION_IDS else text


def _document_phrase(name_key: str = "name", path_key: str = "path", section_key: str = "section") -> Callable:
    """The object of a paged file read: ``'the file "Tenancy.md", section "Pricing"'``.

    A file is named by its basename (a full vault path is long and repeats the
    folder), and the section it is reading follows. A UUID in the name's place
    is resolved to the file it names — or dropped for "the file" — so a raw id
    never reaches the panel. Never raises.
    """

    def phrase(args) -> str:
        try:
            args = args if isinstance(args, dict) else {}
            # The value that names the file: a path, or a name the model gave.
            raw = args.get(name_key)
            raw = raw.strip() if isinstance(raw, str) else ""
            path = _safe_path(args.get(path_key))
            if not raw and path:
                # One key (a vault path) carries both the file and the text.
                raw = path
            if raw and _is_uuid(raw):
                # An id names nothing on its own: look the file up, or say "the file".
                name = _reference_name("attachment", raw, "basename")
                file_phrase = "the file" if name == _REFERENCE_NOUNS["attachment"] else f'the file "{name}"'
            else:
                # A path is named by its basename, not its folder.
                basename = _last_part(_safe_path(raw) or "") if raw else _last_part(path or "")
                file_phrase = f'the file "{basename}"' if basename else "the file"
            section = _section_name(args.get(section_key))
            if section:
                file_phrase = f'{file_phrase}, section "{section}"'
            return _clip_step_line(file_phrase)
        except Exception:  # noqa: BLE001 - a label must never raise
            return "the file"

    return phrase


# ---------------------------------------------------------------------------
# Named nouns. A step line names what a tool touches — "the page "Renewals"",
# "OWNIT-12", "the file "Tenancy.md"" — and falls back to a plain noun of the
# right article ("a page", "the files") when no name was given. Every label
# below is built from these, so one noun cannot be spelled two ways.
# ---------------------------------------------------------------------------

# noun -> whether its article is "the" (a known subject) or "a" (an arbitrary one).
_NOUN_ARTICLES = {
    "page": "a",
    "file": "the",
    "vault file": "the",
    "attachment": "a",
    "comment": "the",
    "module": "the",
    "cycle": "the",
    "view": "the",
    "template": "the",
    "template section": "the",
    "label": "the",
    "state": "the",
    "project": "the",
    "intake item": "the",
    "draft": "the",
    "sticky": "the",
    "quick link": "the",
    "webhook": "the",
    "agent rule": "the",
    "notification": "the",
    "rule": "the",
    "memory": "the",
    "work item": "the",
}

# Counted nouns used by "…N of the files…": the phrase never says "1 files".
_NOUN_PLURALS = {
    "file": "files",
    "page": "pages",
    "vault file": "files",
    "work item": "work items",
    "identifier": "work items",
    "member": "members",
    "section": "sections",
    "email": "invitees",
}


def _noun(noun: str, name=None) -> str:
    """A named noun phrase: ``'the page "Renewals"'``, or its plain fallback.

    A named entity always takes "the" — a name is a definite subject — while
    the unnamed fallback keeps the noun's own article ("a page", "the files").
    ``name`` is already human; an id never reaches here (callers resolve first),
    and one that does is dropped rather than printed. Never raises.
    """
    try:
        text = _clean_step_text(name)
        article = _NOUN_ARTICLES.get(noun, "the")
        return f'the {noun} "{text}"' if text else f"{article} {noun}"
    except Exception:  # noqa: BLE001 - a label must never raise
        return f"a {noun}"


def _count(value) -> int:
    """How many things an argument names.

    A list of objects counts its objects (``create_work_items`` sends
    ``[{"name": …}, …]``), a list of scalars counts its scalars, and a single
    value counts as one.
    """
    if isinstance(value, (list, tuple, set)):
        return len(value)
    return 0 if value in (None, "") else 1


def _many(count: int, noun: str) -> str:
    """``'the file'`` / ``'12 files'`` — never "1 files"."""
    plural = _NOUN_PLURALS.get(noun, f"{noun}s")
    return f"the {noun}" if count == 1 else f"{count} {plural}"


# ---------------------------------------------------------------------------
# Model-authored intent. A read call may carry an optional ``intent``: one short
# sentence the model wrote saying what it is about to look for ("Checking the
# contract's renewal and termination clauses"). The panel shows it instead of the
# assembled label, followed by the step's resolved target, so the person reading
# the steps gets the model's reason for the read — not a second model call.
#
# It is prompt input, so it is treated as untrusted: clamped to one English
# clause, never longer than a line, and dropped when it is an id or the machine
# name of a tool. It is a schema field only — stripped from the arguments before
# the tool runs, so no tool ever sees a key it did not declare.
# ---------------------------------------------------------------------------

# The schema key a read call may carry its intent in.
INTENT_KEY = "intent"
# What the tool schema tells the model to write there.
INTENT_SCHEMA_DESCRIPTION = (
    "Optional: one short line (max 100 characters) saying what you are looking for in this read, "
    'in plain English for the user watching your steps, e.g. "Checking the renewal terms". '
    "No ids, no tool names."
)
# An intent is a clause, and a clause keeps to this many words: longer text is
# prose the model should have written in its answer, not a step line.
_INTENT_MAX_WORDS = 16
# A UUID anywhere in the text makes the whole intent an id, not a sentence.
_UUID_TEXT_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE)


def _sanitize_intent(value) -> str:
    """The model's intent as a safe step line, or ``""`` when it is unusable.

    Rules, in order: it must be text; one clause, not several sentences; never a
    machine id (a UUID drops it entirely); never the underscored name of a tool
    (the underscores are replaced, as everywhere else a value reaches a line);
    and never longer than :data:`STEP_LINE_MAX` characters — over that it is
    clipped, not rejected, because the model still meant something. Never raises.
    """
    try:
        if not isinstance(value, str):
            return ""
        text = " ".join(value.split())
        if not text:
            return ""
        # A UUID is an id even inside a sentence: the whole intent goes, and the
        # step keeps its assembled label, which never shows one.
        if _UUID_TEXT_RE.search(text):
            return ""
        # One clause: the first sentence, before the rest of the prose.
        text = re.split(r"(?<=[.!?])\s+", text, maxsplit=1)[0]
        words = text.split(" ")
        if len(words) > _INTENT_MAX_WORDS:
            text = " ".join(words[:_INTENT_MAX_WORDS]) + "…"
        text = text.replace("_", " ")
        text = _clip_step_line(text)
        if not text or _is_uuid(text):
            return ""
        # The line reads as a sentence: first letter capitalised, no trailing "."
        text = text[0].upper() + text[1:]
        return text.rstrip(" .;:,") or ""
    except Exception:  # noqa: BLE001 - a label must never raise
        return ""


def _intent_line(intent, target: str) -> str:
    """``"<intent>: <target>"``, or ``""`` when there is no usable intent.

    The intent says why the model is reading; the target says what, already
    resolved to a human name by the label this replaces. A short intent and a
    long target still fit one line: the intent wins the room, so a target that
    would overflow is dropped rather than clipping the intent's meaning.
    """
    try:
        line = _sanitize_intent(intent)
        if not line:
            return ""
        target = " ".join(str(target or "").split())
        if not target or len(line) + 2 + len(target) > STEP_LINE_MAX:
            return _clip_step_line(line)
        return _clip_step_line(f"{line}: {target}")
    except Exception:  # noqa: BLE001 - a label must never raise
        return ""


# ---------------------------------------------------------------------------
# Model-written step titles. Off unless a workspace switches them on (see
# ``plane.utils.copilot.step_titles``). The titler arrives by keyword and the
# label functions never see it, so a label stays total: without a title the line
# is exactly the assembled label, and a title that cannot be made is ``None``.
# ---------------------------------------------------------------------------


def _clip_title(title: str, target: str) -> str:
    """``"<title>: <target>"``, or the title alone when the two will not fit.

    The target is dropped before the title is clipped — the title is the part a
    person asked for — and the whole line stays within ``STEP_LINE_MAX``.
    """
    title = " ".join(str(title or "").split())
    if not title:
        return ""
    target = " ".join(str(target or "").split())
    if not target or len(title) + 2 + len(target) > STEP_LINE_MAX:
        return _clip_step_line(title)
    return _clip_step_line(f"{title}: {target}")


def _with_title(line: str, tool: str, args, titler) -> str:
    """The assembled step line, led by a model-written title when one arrives.

    ``line`` is what the label already says ("Reading the page "Renewals""). A
    titler is only present when the workspace switched titles on, and it never
    raises; anything other than a usable title returns the caller's line
    untouched, so the fallback is free and identical to today's output.
    """
    if titler is None:
        return line
    try:
        title = titler.title(tool, args)
    except Exception:  # noqa: BLE001 - a title must never end a turn
        return line
    if not isinstance(title, str) or not title.strip():
        return line
    try:
        return _clip_title(title, line) or line
    except Exception:  # noqa: BLE001
        return line


def _section_phrase(args, key: str) -> str:
    """``', section "Pricing"'`` for a real heading name, else nothing."""
    try:
        section = _section_name((args if isinstance(args, dict) else {}).get(key))
    except Exception:  # noqa: BLE001 - a label must never raise
        return ""
    return f', section "{section}"' if section else ""


def _created(noun: str, name) -> str:
    """A creation line with the name when there is one: never ``the page ""``."""
    try:
        text = _clean_step_text(name)
        return f'the {noun} "{text}"' if text else f"a {noun}"
    except Exception:  # noqa: BLE001 - a label must never raise
        return f"a {noun}"


def _member_name(value) -> str:
    """A member as a line reads it: a name, a "Name <email>", or the e-mail."""
    try:
        if isinstance(value, dict):
            name = _clean_step_text(value.get("name"))
            if name:
                return name
            email = _clean_step_text(value.get("email"))
            local = email.split("@", 1)[0] if email else ""
            return local.replace(".", " ").replace("-", " ").title() if local else ""
        text = _clean_step_text(value)
        # "Abdulelah <a.b@x.com>" is known only by the part before the address.
        return text.split("<", 1)[0].strip() or text
    except Exception:  # noqa: BLE001 - a label must never raise
        return ""


def _resolve_member_ids(project_id, refs) -> tuple[list, list]:
    """Resolve assignee references to the UUIDs of *active members of this project*.

    A reference may be a member UUID, an email address, or a display name — the
    three shapes ``get_project_context`` returns — so "assign to Bob" works
    whether the model hands back the id, the email or the printed name. Email
    and UUID match at most one member; a display name must match exactly one
    project member or it is left unresolved.

    Returns ``(resolved_ids, problems)``; ``problems`` holds ``"not a project
    member: <ref>"`` for every reference that did not resolve to an active
    project member, so a silently-dropped assignee becomes a clear error.
    """
    refs = [str(ref).strip() for ref in refs if ref not in (None, "")]
    if not refs:
        return [], []

    members = list(ProjectMember.objects.filter(project_id=project_id, is_active=True).select_related("member"))
    by_id = {}
    by_email = {}
    by_name = {}
    for pm in members:
        member_id = str(pm.member_id)
        by_id[member_id] = member_id
        if pm.member.email:
            by_email[pm.member.email.lower()] = member_id
        name = _display_name(pm.member).strip().lower()
        if name:
            by_name.setdefault(name, []).append(member_id)

    resolved, problems = [], []
    for ref in refs:
        member_id = None
        if _is_uuid(ref):
            member_id = by_id.get(ref)
        else:
            member_id = by_email.get(ref.lower())
            if member_id is None:
                matches = by_name.get(ref.lower())
                if matches and len(matches) == 1:
                    member_id = matches[0]
        if member_id is None:
            problems.append(f"not a project member: {ref}")
        elif member_id not in resolved:
            resolved.append(member_id)
    return resolved, problems


def _resolve_label_objects(project_id, refs) -> tuple[list, list]:
    """Resolve label references (a label UUID or its name) to this project's labels.

    Mirrors the member resolution: the registry filters a list by label name,
    so the matching write must accept a name too. Returns ``(labels, problems)``
    where ``problems`` holds ``"label not found: <ref>"`` for anything that did
    not resolve to a label of the project.
    """
    refs = [str(ref).strip() for ref in refs if ref not in (None, "")]
    if not refs:
        return [], []

    labels, problems = [], []
    seen = set()
    for ref in refs:
        qs = Label.objects.filter(project_id=project_id, deleted_at__isnull=True)
        label = qs.filter(pk=ref).first() if _is_uuid(ref) else qs.filter(name__iexact=ref).first()
        if label is None:
            problems.append(f"label not found: {ref}")
        elif label.id not in seen:
            seen.add(label.id)
            labels.append(label)
    return labels, problems


def _assignee_label_problems(user, slug, project_ref, assignee_refs, label_refs) -> list:
    """Human-readable messages for member/label references that cannot be resolved.

    Side-effect-free (used by ``_proposal_problem`` so a doomed assignment is
    rejected *before* an approval card appears) and safe to call with a project
    reference the caller has not yet validated: an unresolvable project simply
    yields no messages here and is reported by the execution path instead.
    """
    problems = []
    assignee_refs = assignee_refs or []
    label_refs = label_refs or []
    if not assignee_refs and not label_refs:
        return problems
    project = _resolve_project(user, slug, project_ref)
    if project is None:
        return problems
    if assignee_refs:
        _, member_problems = _resolve_member_ids(project.id, assignee_refs)
        problems.extend(member_problems)
    if label_refs:
        _, label_problems = _resolve_label_objects(project.id, label_refs)
        problems.extend(label_problems)
    return problems


def _set_issue_assignees(issue, assignee_ids) -> None:
    """Replace an issue's assignees through ``IssueAssignee``.

    The ``assignees`` M2M uses a through model (``IssueAssignee``) whose
    ``project``/``workspace`` columns are NOT NULL, so the plain
    ``issue.assignees.set(...)`` shortcut leaves them empty and raises an
    ``IntegrityError``. Create the rows explicitly, like the issue serializer.
    """
    from plane.db.models import IssueAssignee

    IssueAssignee.objects.filter(issue=issue).delete()
    if not assignee_ids:
        return
    IssueAssignee.objects.bulk_create(
        [
            IssueAssignee(
                assignee_id=assignee_id,
                issue=issue,
                project_id=issue.project_id,
                workspace_id=issue.workspace_id,
                created_by_id=issue.created_by_id,
                updated_by_id=issue.updated_by_id,
            )
            for assignee_id in assignee_ids
        ],
        batch_size=10,
        ignore_conflicts=True,
    )


def _set_issue_labels(issue, labels) -> None:
    """Replace an issue's labels through ``IssueLabel`` (same NOT NULL through-model
    columns as assignees, so ``issue.labels.set(...)`` is not safe either)."""
    from plane.db.models import IssueLabel

    IssueLabel.objects.filter(issue=issue).delete()
    if not labels:
        return
    IssueLabel.objects.bulk_create(
        [
            IssueLabel(
                label_id=label.id,
                issue=issue,
                project_id=issue.project_id,
                workspace_id=issue.workspace_id,
                created_by_id=issue.created_by_id,
                updated_by_id=issue.updated_by_id,
            )
            for label in labels
        ],
        batch_size=10,
        ignore_conflicts=True,
    )


# The fields each update tool can actually change. These lists are the single
# source of truth for what counts as "a change": ``describe_action`` labels the
# card with them and ``_proposal_problem`` uses them to reject a proposal that
# would change nothing, so the two can never disagree about whether an update
# does anything.
_UPDATE_FIELDS = {
    "update_work_item": (
        "name",
        "description_html",
        "priority",
        "state_id",
        "assignee_ids",
        "label_ids",
        "start_date",
        "target_date",
        "parent_id",
        "module_id",
        "cycle_id",
        "estimate_point",
    ),
    "update_work_items": (
        "priority",
        "state_id",
        "assignee_ids",
        "label_ids",
        "start_date",
        "target_date",
        "parent_id",
        "module_id",
        "cycle_id",
        "estimate_point",
    ),
    "update_module": ("name", "description", "status", "lead_id", "member_ids", "start_date", "target_date"),
    "update_project": (
        "name",
        "identifier",
        "description",
        "network",
        "timezone",
        "estimate_id",
        "module_view",
        "cycle_view",
        "issue_views_view",
        "page_view",
        "intake_view",
        "is_time_tracking_enabled",
        "default_state_id",
        "default_assignee_id",
        "project_lead_id",
        "emoji",
        "icon_prop",
    ),
    # A cross-project move changes no field on the item; it changes the project
    # (and therefore the identifier) and renumbers the item. It counts as a
    # change whenever it names work items to move.
    "move_work_items_to_project": ("identifiers", "scope"),
}


def _change_fields(tool: str, args: dict) -> list[str]:
    """The fields of an update call that actually name a change.

    ``update_project`` treats a present-but-empty value as a change (its
    execution path checks ``is not None``); the others treat an empty value the
    same as an omitted one.
    """
    fields = _UPDATE_FIELDS[tool]
    if tool in ("update_project", "move_work_items_to_project"):
        return [field for field in fields if args.get(field) is not None]
    return [field for field in fields if args.get(field)]


def _serializer_problems(errors) -> list[str]:
    """Flatten a DRF serializer's ``errors`` into ``"field: code"`` lines.

    The app's project serializer reports its refusals as stable codes
    (``PROJECT_IDENTIFIER_ALREADY_EXIST``, ``PROJECT_NAME_CANNOT_CONTAIN_SPECIAL_CHARACTERS``,
    …) that the web app translates. A tool surfaces them verbatim, prefixed by
    the field they belong to, so the model (and the person reading the chat) see
    the same message the project settings screen would show.
    """
    problems: list[str] = []

    def walk(node, field: str) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                walk(value, key if field in ("", "non_field_errors") else f"{field}.{key}")
        elif isinstance(node, (list, tuple)):
            for value in node:
                walk(value, field)
        else:
            text = str(node)
            problems.append(f"{field}: {text}" if field else text)

    walk(errors, "")
    return problems
