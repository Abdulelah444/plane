# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""projects Copilot tools."""

from plane.utils.copilot.base import Tool, registry
from plane.db.models import (
    Cycle,
    DEFAULT_STATES,
    Estimate,
    Issue,
    Label,
    Module,
    ProjectMember,
    State,
)
from plane.utils.copilot._helpers import (
    MAX_CONTEXT_ITEMS,
    _UPDATE_FIELDS,
    _accessible_projects,
    _active_workspace_member_ids,
    _change_fields,
    _display_name,
    _is_project_admin,
    _is_workspace_admin,
    _resolve_project,
    _resolve_workspace,
    _resolve_workspace_project,
)
from plane.utils.copilot_registry import (
    page_queryset,
)
from django.utils import timezone
from crum import set_current_user

def _run_list_projects(user, slug, args):
    projects = _accessible_projects(user, slug).order_by("-created_at")
    page = page_queryset(
        projects,
        args.get("cursor"),
        row_mapper=lambda project: {
            "id": str(project.id),
            "name": project.name,
            "identifier": project.identifier,
        },
    )
    result = {
        "projects": page["page"],
        "count": page["count"],
        "truncated": page["truncated"],
        "next_cursor": page["next_cursor"],
    }
    if page["truncated"]:
        result["hint"] = "Pass `next_cursor` to page through the projects."
    return result


def _run_get_project_context(user, slug, args):
    project = _resolve_project(user, slug, args.get("project_id"))
    if project is None:
        return {"error": "Project not found or access denied"}
    states = State.objects.filter(project_id=project.id).values("id", "name", "group")
    module_qs = Module.objects.filter(project_id=project.id, archived_at__isnull=True).order_by("name")
    cycle_qs = Cycle.objects.filter(
        project_id=project.id, archived_at__isnull=True, deleted_at__isnull=True
    ).order_by("name")
    modules = list(module_qs.values("id", "name")[:MAX_CONTEXT_ITEMS])
    cycles = list(cycle_qs.values("id", "name")[:MAX_CONTEXT_ITEMS])
    modules_truncated = module_qs.count() > MAX_CONTEXT_ITEMS
    cycles_truncated = cycle_qs.count() > MAX_CONTEXT_ITEMS
    # Estimates: each scale with its points, so the model can reference a
    # point id when setting the estimate value of a work item.
    estimates = []
    for estimate in Estimate.objects.filter(project_id=project.id, deleted_at__isnull=True):
        estimates.append(
            {
                "id": str(estimate.id),
                "name": estimate.name,
                "type": estimate.type,
                "points": [
                    {"id": str(point.id), "value": point.value}
                    for point in estimate.points.filter(deleted_at__isnull=True).order_by("key")
                ],
            }
        )
    members = [
        {
            "id": str(member.member_id),
            "name": _display_name(member.member),
            "email": member.member.email or "",
        }
        for member in ProjectMember.objects.filter(project_id=project.id, is_active=True).select_related("member")
    ]
    labels = [
        {"id": str(label.id), "name": label.name}
        for label in Label.objects.filter(project_id=project.id, deleted_at__isnull=True).order_by("name")
    ]
    labels_total = Label.objects.filter(project_id=project.id, deleted_at__isnull=True).count()
    labels_truncated = labels_total > MAX_CONTEXT_ITEMS
    labels = labels[:MAX_CONTEXT_ITEMS]
    active_count = Issue.issue_objects.filter(project_id=project.id, workspace__slug=slug).count()
    archived_count = Issue.objects.filter(
        project_id=project.id, workspace__slug=slug, archived_at__isnull=False, is_draft=False
    ).count()
    return {
        "project": {"id": str(project.id), "name": project.name, "identifier": project.identifier},
        "states": [{"id": str(state["id"]), "name": state["name"], "group": state["group"]} for state in states],
        "modules": [{"id": str(module["id"]), "name": module["name"]} for module in modules],
        "cycles": [{"id": str(cycle["id"]), "name": cycle["name"]} for cycle in cycles],
        "modules_truncated": modules_truncated,
        "cycles_truncated": cycles_truncated,
        "estimates": estimates,
        "members": members,
        "labels": labels,
        "labels_truncated": labels_truncated,
        "work_item_counts": {"active": active_count, "archived": archived_count},
    }


def _execute_create_project(user, slug, args, project, project_id):
    from plane.app.serializers import ProjectSerializer
    from plane.db.models import State as StateModel

    if not _is_workspace_admin(user, slug):
        return {"error": "Workspace admins only"}
    workspace = _resolve_workspace(slug)
    if workspace is None:
        return {"error": "Workspace not found or access denied"}

    name = (args.get("name") or "").strip()
    identifier = (args.get("identifier") or "").strip().upper()
    if not name:
        return {"error": "A project name is required"}
    if not identifier:
        return {"error": "A project identifier is required"}

    payload = {"name": name, "identifier": identifier}
    if args.get("description") is not None:
        payload["description"] = args["description"]
    if args.get("network") is not None:
        payload["network"] = args["network"]

    serializer = ProjectSerializer(data=payload, context={"workspace_id": workspace.id})
    if not serializer.is_valid():
        return {"error": "Invalid project", "details": serializer.errors}

    set_current_user(user)
    try:
        project = serializer.save()
        # The creator becomes the project admin, exactly as the UI does.
        ProjectMember.objects.create(
            project_id=project.id,
            workspace=workspace,
            member=user,
            role=20,
        )
        # Seed the default states so the project is immediately usable.

        StateModel.objects.bulk_create(
            [
                StateModel(
                    name=state["name"],
                    color=state["color"],
                    project=project,
                    sequence=state["sequence"],
                    workspace=workspace,
                    group=state["group"],
                    default=state.get("default", False),
                    created_by=user,
                )
                for state in DEFAULT_STATES
            ]
        )
    finally:
        set_current_user(None)
    return {"id": str(project.id), "name": project.name, "identifier": project.identifier}


def _execute_update_project(user, slug, args, project, project_id):
    from plane.app.serializers import ProjectSerializer

    if not _is_workspace_admin(user, slug):
        return {"error": "Workspace admins only"}
    project = _resolve_workspace_project(user, slug, args.get("project_id") or "")
    if project is None:
        return {"error": "Project not found or access denied"}
    if project.archived_at:
        return {"error": "Archived projects cannot be updated"}

    updates = {}
    if args.get("name") is not None:
        updates["name"] = args["name"]
    if args.get("description") is not None:
        updates["description"] = args["description"]
    if args.get("network") is not None:
        updates["network"] = args["network"]
    if not updates:
        return {"error": "Nothing to update"}

    serializer = ProjectSerializer(
        project, data=updates, context={"workspace_id": project.workspace_id}, partial=True
    )
    if not serializer.is_valid():
        return {"error": "Invalid project", "details": serializer.errors}
    set_current_user(user)
    try:
        serializer.save()
    finally:
        set_current_user(None)
    return {"id": str(project.id), "name": project.name, "updated": True}


def _execute_archive_project(user, slug, args, project, project_id):
    if not _is_workspace_admin(user, slug):
        return {"error": "Workspace admins only"}
    project = _resolve_workspace_project(user, slug, args.get("project_id") or "")
    if project is None:
        return {"error": "Project not found or access denied"}
    if project.archived_at:
        return {"error": "The project is already archived"}
    set_current_user(user)
    try:
        project.archived_at = timezone.now()
        project.save(update_fields=["archived_at", "updated_at"])
    finally:
        set_current_user(None)
    return {"id": str(project.id), "name": project.name, "archived": True}


def _execute_restore_project(user, slug, args, project, project_id):
    if not _is_workspace_admin(user, slug):
        return {"error": "Workspace admins only"}
    project = _resolve_workspace_project(user, slug, args.get("project_id") or "")
    if project is None:
        return {"error": "Project not found or access denied"}
    if project.archived_at is None:
        return {"error": "The project is not archived"}
    set_current_user(user)
    try:
        project.archived_at = None
        project.save(update_fields=["archived_at", "updated_at"])
    finally:
        set_current_user(None)
    return {"id": str(project.id), "name": project.name, "restored": True}


def _execute_add_project_members(user, slug, args, project, project_id):
    if not _is_workspace_admin(user, slug):
        return {"error": "Workspace admins only"}
    project = _resolve_workspace_project(user, slug, args.get("project_id") or "")
    if project is None:
        return {"error": "Project not found or access denied"}

    members = args.get("members") or []
    if not isinstance(members, list) or not members:
        return {"error": "At least one member is required"}

    allowed_roles = {5, 15, 20}
    active_ids = _active_workspace_member_ids(slug)
    added, updated = [], []
    for entry in members:
        if not isinstance(entry, dict):
            continue
        member_id = str(entry.get("member_id") or "")
        role = entry.get("role")
        if not member_id or role not in allowed_roles:
            continue
        if member_id not in active_ids:
            continue
        row, created = ProjectMember.objects.update_or_create(
            project_id=project.id,
            workspace_id=project.workspace_id,
            member_id=member_id,
            defaults={"role": role, "is_active": True},
        )
        (added if created else updated).append(member_id)
    return {
        "project_id": str(project.id),
        "added": added,
        "updated": updated,
    }


def _execute_remove_project_members(user, slug, args, project, project_id):
    if not _is_workspace_admin(user, slug):
        return {"error": "Workspace admins only"}
    project = _resolve_workspace_project(user, slug, args.get("project_id") or "")
    if project is None:
        return {"error": "Project not found or access denied"}

    member_ids = [str(mid) for mid in (args.get("member_ids") or [])]
    if not member_ids:
        return {"error": "At least one member is required"}
    removed = ProjectMember.objects.filter(
        project_id=project.id, workspace_id=project.workspace_id, member_id__in=member_ids
    ).update(is_active=False, updated_at=timezone.now())
    return {"project_id": str(project.id), "removed": removed}


def _execute_invite_project_members(user, slug, args, project, project_id):
    if not _is_project_admin(user, slug, project_id):
        return {"error": "Project admins only"}
    project = _resolve_project(user, slug, project_id)
    if project is None:
        return {"error": "Project not found or access denied"}

    # Accept a list of plain email strings, or a list of {email, role} entries.
    entries = args.get("members") or args.get("emails") or []
    if not isinstance(entries, list) or not entries:
        return {"error": "At least one email is required"}

    from datetime import datetime

    from django.conf import settings
    from django.core.validators import ValidationError, validate_email
    from plane.db.models import ProjectMemberInvite

    import jwt

    default_role = args.get("role")
    if default_role not in (5, 15):
        default_role = 15

    workspace = project.workspace
    # Active project-member emails are skipped rather than re-invited.
    active_emails = set(
        ProjectMember.objects.filter(project_id=project.id, is_active=True).values_list(
            "member__email", flat=True
        )
    )
    invitations = []
    invited = []
    skipped = []
    for entry in entries:
        email = entry.get("email") if isinstance(entry, dict) else entry
        role = entry.get("role", default_role) if isinstance(entry, dict) else default_role
        if role not in (5, 15):
            role = default_role
        email = str(email or "").strip().lower()
        if not email:
            continue
        if email in active_emails:
            skipped.append(email)
            continue
        try:
            validate_email(email)
        except ValidationError:
            return {"error": f"Invalid email - {email}: a valid email address is required"}
        token = jwt.encode(
            {"email": email, "timestamp": datetime.now().timestamp()},
            settings.SECRET_KEY,
            algorithm="HS256",
        )
        # ``token`` may be bytes on some jwt versions; coerce to str.
        if isinstance(token, bytes):
            token = token.decode("utf-8")
        invitations.append(
            ProjectMemberInvite(
                email=email,
                project_id=project.id,
                workspace_id=workspace.id,
                token=token,
                role=role,
                created_by=user,
            )
        )
        invited.append(email)

    if invitations:
        set_current_user(user)
        try:
            ProjectMemberInvite.objects.bulk_create(invitations, batch_size=10, ignore_conflicts=True)
        finally:
            set_current_user(None)

    return {"project_id": str(project.id), "invited": invited, "skipped": skipped}


def _execute_change_project_member_role(user, slug, args, project, project_id):
    if not _is_workspace_admin(user, slug):
        return {"error": "Workspace admins only"}
    project = _resolve_workspace_project(user, slug, args.get("project_id") or "")
    if project is None:
        return {"error": "Project not found or access denied"}

    member_id = str(args.get("member_id") or "")
    role = args.get("role")
    if role not in (5, 15, 20):
        return {"error": "Role must be 20 (admin), 15 (member) or 5 (guest)"}
    if member_id not in _active_workspace_member_ids(slug):
        return {"error": "Member is not an active workspace member"}
    updated = ProjectMember.objects.filter(
        project_id=project.id, workspace_id=project.workspace_id, member_id=member_id, is_active=True
    ).update(role=role, updated_at=timezone.now())
    if not updated:
        return {"error": "Member not found in this project"}
    return {"project_id": str(project.id), "member_id": member_id, "role": role, "updated": True}

# ------------------------------------------------------------------
# Exports
# ------------------------------------------------------------------


def _describe_list_projects(user, slug, args):
    return "Run list_projects"


def _describe_get_project_context(user, slug, args):
    return "Run get_project_context"


def _describe_create_project(user, slug, args):
    return f"Create project “{args.get('name', '')}” ({args.get('identifier', '')})"


def _describe_update_project(user, slug, args):
    fields = _change_fields("update_project", args)
    return f"Update project {args.get('project_id', '')} ({', '.join(fields) or 'no fields'})"


def _describe_archive_project(user, slug, args):
    return f"Archive project {args.get('project_id', '')}"


def _describe_restore_project(user, slug, args):
    return f"Restore project {args.get('project_id', '')} from the archive"


def _describe_add_project_members(user, slug, args):
    count = len(args.get("members") or [])
    return f"Add {count} member(s) to project {args.get('project_id', '')}"


def _describe_remove_project_members(user, slug, args):
    count = len(args.get("member_ids") or [])
    return f"Remove {count} member(s) from project {args.get('project_id', '')}"


def _describe_invite_project_members(user, slug, args):
    entries = args.get("members") or args.get("emails") or []
    count = len(entries) if isinstance(entries, list) else 0
    return f"Invite {count} member(s) to project {args.get('project_id', '')}"


def _describe_change_project_member_role(user, slug, args):
    return f"Change a member's role in project {args.get('project_id', '')} to {args.get('role', '')}"


def _activity_list_projects(args, index, total):
    return "Listing projects"


def _activity_get_project_context(args, index, total):
    return "Reading the project's context"


def _validate_update_project(user, slug, args):
    if not _change_fields("update_project", args):
        allowed = ", ".join(_UPDATE_FIELDS["update_project"])
        return f"Nothing to change: name at least one field to update ({allowed})."
    return None


TOOLS = [
    Tool(
        name='list_projects',
        tier="read",
        area='projects',
        schema={
            "type": "function",
            "function": {
                "name": "list_projects",
                "description": "List the projects in this workspace the user can access.",
                "parameters": {"type": "object", "properties": {}},
            },
            },
        run=_run_list_projects,
        describe=_describe_list_projects,
        activity_line=_activity_list_projects,
    ),
    Tool(
        name='get_project_context',
        tier="read",
        area='projects',
        schema={
            "type": "function",
            "function": {
                "name": "get_project_context",
                "description": (
                    "Read a project's context: its project (id, name, identifier), states, "
                    "members (id, name, email), labels, modules, cycles, estimate-point options, "
                    "and active/archived work-item counts. Use the returned ids/names when "
                    "proposing changes. Pass project_id as its UUID or its identifier (e.g. OWNIT)."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {"project_id": {"type": "string"}},
                    "required": ["project_id"],
                },
            },
            },
        run=_run_get_project_context,
        describe=_describe_get_project_context,
        activity_line=_activity_get_project_context,
    ),
    Tool(
        name='create_project',
        tier="mutating",
        area='projects',
        schema={
            "type": "function",
            "function": {
                "name": "create_project",
                "description": (
                    "Create a project in the workspace. Workspace admins only. Requires approval."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string", "description": "Project name"},
                        "identifier": {
                            "type": "string",
                            "description": "Short uppercase identifier, e.g. OWNIT (letters and digits only)",
                        },
                        "description": {"type": "string", "description": "Optional plain-text description"},
                        "network": {
                            "type": "integer",
                            "enum": [0, 2],
                            "description": "0 for secret (members only), 2 for public (default)",
                        },
                    },
                    "required": ["name", "identifier"],
                },
            },
            },
        execute=_execute_create_project,
        describe=_describe_create_project,
        workspace=True,
    ),
    Tool(
        name='update_project',
        tier="mutating",
        area='projects',
        schema={
            "type": "function",
            "function": {
                "name": "update_project",
                "description": (
                    "Change a project's name, description or network. Workspace admins only. Requires approval."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string", "description": "Project UUID or identifier"},
                        "name": {"type": "string"},
                        "description": {"type": "string"},
                        "network": {"type": "integer", "enum": [0, 2]},
                    },
                    "required": ["project_id"],
                },
            },
            },
        execute=_execute_update_project,
        describe=_describe_update_project,
        validate=_validate_update_project,
        workspace=True,
    ),
    Tool(
        name='archive_project',
        tier="destructive",
        area='projects',
        schema={
            "type": "function",
            "function": {
                "name": "archive_project",
                "description": (
                    "Archive a project (reversible: it leaves the active list and can be restored). "
                    "Workspace admins only. Requires a separate destructive approval."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {"project_id": {"type": "string"}},
                    "required": ["project_id"],
                },
            },
            },
        execute=_execute_archive_project,
        describe=_describe_archive_project,
        workspace=True,
    ),
    Tool(
        name='restore_project',
        tier="mutating",
        area='projects',
        schema={
            "type": "function",
            "function": {
                "name": "restore_project",
                "description": "Restore an archived project. Workspace admins only. Requires approval.",
                "parameters": {
                    "type": "object",
                    "properties": {"project_id": {"type": "string"}},
                    "required": ["project_id"],
                },
            },
            },
        execute=_execute_restore_project,
        describe=_describe_restore_project,
        workspace=True,
    ),
    Tool(
        name='add_project_members',
        tier="mutating",
        area='projects',
        schema={
            "type": "function",
            "function": {
                "name": "add_project_members",
                "description": (
                    "Add workspace members to a project with roles (20 admin, 15 member, 5 guest). "
                    "Workspace admins only. Requires approval."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "members": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "member_id": {"type": "string", "description": "User UUID"},
                                    "role": {"type": "integer", "enum": [20, 15, 5]},
                                },
                                "required": ["member_id", "role"],
                            },
                        },
                    },
                    "required": ["project_id", "members"],
                },
            },
            },
        execute=_execute_add_project_members,
        describe=_describe_add_project_members,
        workspace=True,
    ),
    Tool(
        name='remove_project_members',
        tier="destructive",
        area='projects',
        schema={
            "type": "function",
            "function": {
                "name": "remove_project_members",
                "description": (
                    "Remove members from a project. Workspace admins only. Requires a separate "
                    "destructive approval that names every member."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "member_ids": {"type": "array", "items": {"type": "string"}},
                    },
                    "required": ["project_id", "member_ids"],
                },
            },
            },
        execute=_execute_remove_project_members,
        describe=_describe_remove_project_members,
        workspace=True,
    ),
    Tool(
        name='invite_project_members',
        tier="mutating",
        area='projects',
        schema={
            "type": "function",
            "function": {
                "name": "invite_project_members",
                "description": (
                    "Invite people to a project by email, creating a project invitation each will "
                    "receive. Project admins only. Requires approval."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "emails": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "Email addresses to invite",
                        },
                        "members": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "email": {"type": "string"},
                                    "role": {"type": "integer", "enum": [15, 5]},
                                },
                                "required": ["email"],
                            },
                            "description": "Invite entries with a per-member role (15 member, 5 guest)",
                        },
                        "role": {
                            "type": "integer",
                            "enum": [15, 5],
                            "description": "Role for every invited email (default 15 member)",
                        },
                    },
                    "required": ["project_id"],
                },
            },
            },
        execute=_execute_invite_project_members,
        describe=_describe_invite_project_members,
    ),
    Tool(
        name='change_project_member_role',
        tier="mutating",
        area='projects',
        schema={
            "type": "function",
            "function": {
                "name": "change_project_member_role",
                "description": (
                    "Change a member's role in a project (20 admin, 15 member, 5 guest). "
                    "Workspace admins only. Requires approval."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "member_id": {"type": "string", "description": "User UUID"},
                        "role": {"type": "integer", "enum": [20, 15, 5]},
                    },
                    "required": ["project_id", "member_id", "role"],
                },
            },
            },
        execute=_execute_change_project_member_role,
        describe=_describe_change_project_member_role,
        workspace=True,
    ),
]

for _tool in TOOLS:
    registry.register(_tool)
