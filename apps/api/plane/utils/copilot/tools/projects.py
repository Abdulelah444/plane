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
    ProjectIdentifier,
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
    _resolve_estimate,
    _resolve_project,
    _resolve_state,
    _resolve_workspace,
    _resolve_workspace_project,
    _serializer_problems,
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
    cycle_qs = Cycle.objects.filter(project_id=project.id, archived_at__isnull=True, deleted_at__isnull=True).order_by(
        "name"
    )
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
        return {
            "error": "Invalid project",
            "details": serializer.errors,
            "problems": _serializer_problems(serializer.errors),
        }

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


#: The project feature switches ``update_project`` can flip. They are columns on
#: ``Project``; each one turns a part of the project's navigation on or off.
_PROJECT_FEATURE_TOGGLES = (
    "module_view",
    "cycle_view",
    "issue_views_view",
    "page_view",
    "intake_view",
    "is_time_tracking_enabled",
)

#: The project-wide settings that point at rows *inside the project*. A value
#: that names another project's row would hand the project a state or scale it
#: cannot show, so each is resolved against this project first.
_PROJECT_POINTERS = {
    "default_state_id": "default workflow state",
    "estimate_id": "estimate scale",
}


def _project_pointer(user, slug, project, field, value):
    """Resolve one pointer field to its row, ``(instance, error)``.

    ``None``/``""`` clears the pointer, which the app allows for every one of
    these fields (``on_delete=SET_NULL``).
    """
    if value in (None, ""):
        return None, None
    ref = str(value)
    if field == "default_state_id":
        state = _resolve_state(user, slug, str(project.id), ref)
        if state is None:
            return None, f"Default state not found in {project.identifier}"
        return state, None
    if field == "estimate_id":
        estimate = _resolve_estimate(user, slug, str(project.id), ref)
        if estimate is None:
            return None, f"Estimate scale not found in {project.identifier}"
        return estimate, None
    if field in ("default_assignee_id", "project_lead_id"):
        if ref not in _active_workspace_member_ids(slug):
            return None, f"{_PROJECT_POINTERS.get(field, field)}: the user is not an active workspace member"
        from plane.db.models import User

        return User.objects.filter(pk=ref).first(), None
    return None, f"Unknown project setting {field}"


def _identifier_problem(project, identifier: str):
    """The app's identifier refusal for ``project``, or ``None`` when it is valid.

    Mirrors ``ProjectSerializer.validate_identifier`` exactly — the same
    forbidden-character pattern and the same per-workspace uniqueness check
    (excluding the project itself) — and returns the same code the settings
    screen shows, so the copilot's error and the app's error agree.
    """
    import re

    from plane.db.models import Project as ProjectModel

    if re.match(ProjectModel.FORBIDDEN_IDENTIFIER_CHARS_PATTERN, identifier):
        return "PROJECT_IDENTIFIER_CANNOT_CONTAIN_SPECIAL_CHARACTERS"
    clash = (
        ProjectModel.objects.filter(identifier=identifier, workspace_id=project.workspace_id, deleted_at__isnull=True)
        .exclude(pk=project.pk)
        .exists()
    )
    if clash:
        return "PROJECT_IDENTIFIER_ALREADY_EXIST"
    return None


def _execute_update_project(user, slug, args, project, project_id):
    from rest_framework import serializers

    from plane.app.serializers import ProjectSerializer
    from plane.db.models import Project

    # The app's project PATCH lets a workspace admin or a project admin of the
    # project change these settings; every other member is refused there and
    # here alike, so the tool re-checks it against the approving user.
    project_ref = args.get("project_id") or ""
    project = _resolve_workspace_project(user, slug, project_ref) or _resolve_project(user, slug, project_ref)
    if project is None:
        return {"error": "Project not found or access denied"}
    if not (_is_workspace_admin(user, slug) or _is_project_admin(user, slug, str(project.id))):
        return {"error": "Only project admins (or workspace admins) can change project settings"}
    if project.archived_at:
        return {"error": "Archived projects cannot be updated"}

    updates = {}
    for field in ("name", "description", "emoji"):
        if args.get(field) is not None:
            updates[field] = args[field]
    if args.get("network") is not None:
        updates["network"] = args["network"]
    if args.get("identifier") is not None:
        # Run the app's own identifier validation first, so its stable codes
        # (``PROJECT_IDENTIFIER_ALREADY_EXIST``,
        # ``PROJECT_IDENTIFIER_CANNOT_CONTAIN_SPECIAL_CHARACTERS``) reach the
        # model as plainly as they reach the settings screen.
        identifier = str(args["identifier"]).strip().upper()
        if not identifier:
            return {"error": "A project identifier is required"}
        identifier_error = _identifier_problem(project, identifier)
        if identifier_error:
            return {"error": "Invalid project", "details": {"identifier": [identifier_error]}}
        updates["identifier"] = identifier
    if args.get("timezone") is not None:
        timezone_value = str(args["timezone"]).strip()
        if timezone_value not in {name for name, _ in Project.TIMEZONE_CHOICES}:
            return {
                "error": f"“{timezone_value}” is not a timezone Plane knows. Use an IANA name such as Europe/London."
            }
        updates["timezone"] = timezone_value
    if args.get("icon_prop") is not None:
        icon_prop = args["icon_prop"]
        if not isinstance(icon_prop, dict):
            return {"error": 'icon_prop must be an object such as {"name": "rocket"}'}
        updates["icon_prop"] = icon_prop
    for field in _PROJECT_FEATURE_TOGGLES:
        if args.get(field) is not None:
            updates[field] = bool(args[field])

    cleared = {}
    new_estimate = None
    for field, label in _PROJECT_POINTERS.items():
        if field not in args:
            continue
        instance, error = _project_pointer(user, slug, project, field, args[field])
        if error:
            return {"error": error}
        if field == "default_state_id" and instance is not None and instance.is_triage:
            return {"error": "A triage state cannot be the project's default state; pick a workflow state"}
        if field == "estimate_id":
            new_estimate = instance
        cleared[field] = label
        # The serializer reads the relation by its own name (``estimate``,
        # ``default_state``).
        updates[field[: -len("_id")]] = str(instance.id) if instance is not None else None
    for field in ("default_assignee_id", "project_lead_id"):
        if field not in args:
            continue
        instance, error = _project_pointer(user, slug, project, field, args[field])
        if error:
            return {"error": error}
        updates[field[: -len("_id")]] = str(instance.id) if instance is not None else None

    if not updates:
        return {"error": "Nothing to update"}

    old_identifier = project.identifier
    serializer = ProjectSerializer(project, data=updates, context={"workspace_id": project.workspace_id}, partial=True)
    # A foreign-key field binds a value through the target's primary-key URL
    # converter; the copilot always names the row by its UUID, so read that.
    for field in serializer.fields.values():
        if isinstance(field, serializers.PrimaryKeyRelatedField):
            field.to_field_name = "id"
    if not serializer.is_valid():
        # ``details`` carries the app's own messages so the model can tell the
        # person exactly what the settings screen would.
        return {
            "error": "Invalid project",
            "details": serializer.errors,
            "problems": _serializer_problems(serializer.errors),
        }

    set_current_user(user)
    try:
        serializer.save()
        if "estimate" in updates:
            # One estimate is the project's active scale at a time, marked
            # ``last_used``; the settings screen keeps the flag in step with the
            # project's choice, so the copilot does too.
            Estimate.objects.filter(project_id=project.id, last_used=True).exclude(
                pk=new_estimate.id if new_estimate is not None else None
            ).update(last_used=False)
            if new_estimate is not None and not new_estimate.last_used:
                new_estimate.last_used = True
                new_estimate.save(update_fields=["last_used"])
        if project.identifier != old_identifier:
            # The identifier is what every work item is numbered under, so the
            # workspace registry the app keeps for "PROJ" → project follows.
            ProjectIdentifier.objects.filter(project=project).update(name=project.identifier, updated_at=timezone.now())
    finally:
        set_current_user(None)

    result = {"id": str(project.id), "name": project.name, "updated": True, "identifier": project.identifier}
    if project.identifier != old_identifier:
        renamed = Issue.objects.filter(project_id=project.id).count()
        result["renamed_identifier"] = {
            "from": old_identifier,
            "to": project.identifier,
            "work_items": renamed,
            "message": (
                f"Every work item in the project now reads {project.identifier}-<number> "
                f"({renamed} work item(s)); links written with the old {old_identifier}- prefix no longer match."
            ),
        }
    if cleared:
        result["cleared"] = sorted(cleared.values())
    return result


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
        ProjectMember.objects.filter(project_id=project.id, is_active=True).values_list("member__email", flat=True)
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
    project = _resolve_workspace_project(user, slug, args.get("project_id") or "") or _resolve_project(
        user, slug, args.get("project_id") or ""
    )
    where = project.name if project is not None else args.get("project_id", "")
    line = f"Update project “{where}” ({', '.join(fields) or 'no fields'})"
    if args.get("identifier") is not None and project is not None:
        # An identifier change renumbers every work item: the card must say so.
        new_identifier = str(args["identifier"]).strip().upper()
        line += (
            f" — identifier {project.identifier} → {new_identifier}: every work item's identifier changes "
            f"(e.g. {project.identifier}-12 → {new_identifier}-12)"
        )
    return line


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
        name="list_projects",
        tier="read",
        area="projects",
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
        name="get_project_context",
        tier="read",
        area="projects",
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
        name="create_project",
        tier="mutating",
        area="projects",
        schema={
            "type": "function",
            "function": {
                "name": "create_project",
                "description": ("Create a project in the workspace. Workspace admins only. Requires approval."),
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
        name="update_project",
        tier="mutating",
        area="projects",
        schema={
            "type": "function",
            "function": {
                "name": "update_project",
                "description": (
                    "Change a project's settings: name, identifier, description, network (0 secret / 2 public), "
                    "timezone, the active estimate scale, the feature switches (modules, cycles, saved views, "
                    "pages, intake, time tracking), the default workflow state and assignee, the project lead, "
                    "and its emoji/icon. Fields left out are unchanged; send null to clear a pointer or the "
                    "emoji. Project admins (or workspace admins) only. Requires approval. Changing the "
                    "identifier renumbers every work item (PROJ-12 keeps its number under the new identifier)."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string", "description": "Project UUID or identifier"},
                        "name": {"type": "string"},
                        "identifier": {
                            "type": "string",
                            "description": (
                                "Short uppercase identifier (letters and digits, no special characters), "
                                "unique in the workspace"
                            ),
                        },
                        "description": {"type": "string"},
                        "network": {"type": "integer", "enum": [0, 2]},
                        "timezone": {"type": "string", "description": "IANA timezone, e.g. Europe/London"},
                        "estimate_id": {
                            "type": "string",
                            "description": "The project's active estimate scale (id or name); null to clear",
                        },
                        "module_view": {"type": "boolean", "description": "Show modules in the project"},
                        "cycle_view": {"type": "boolean", "description": "Show cycles in the project"},
                        "issue_views_view": {"type": "boolean", "description": "Show saved views in the project"},
                        "page_view": {"type": "boolean", "description": "Show pages in the project"},
                        "intake_view": {"type": "boolean", "description": "Show intake (the project inbox)"},
                        "is_time_tracking_enabled": {"type": "boolean"},
                        "default_state_id": {
                            "type": "string",
                            "description": "State UUID or name, in this project; null to clear",
                        },
                        "default_assignee_id": {
                            "type": "string",
                            "description": "User UUID who gets new work items; null to clear",
                        },
                        "project_lead_id": {
                            "type": "string",
                            "description": "User UUID who leads the project; null to clear",
                        },
                        "emoji": {"type": "string", "description": "A single emoji for the project, or null to clear"},
                        "icon_prop": {
                            "type": "object",
                            "description": 'Icon object such as {"name": "rocket"}',
                        },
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
        name="archive_project",
        tier="destructive",
        area="projects",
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
        name="restore_project",
        tier="mutating",
        area="projects",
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
        name="add_project_members",
        tier="mutating",
        area="projects",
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
        name="remove_project_members",
        tier="destructive",
        area="projects",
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
        name="invite_project_members",
        tier="mutating",
        area="projects",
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
        name="change_project_member_role",
        tier="mutating",
        area="projects",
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
