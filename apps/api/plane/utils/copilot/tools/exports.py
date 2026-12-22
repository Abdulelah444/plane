# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""exports Copilot tools."""

from plane.utils.copilot.base import Tool, registry
from plane.db.models import (
    ExporterHistory,
)
from plane.utils.copilot._helpers import (
    _accessible_projects,
    _is_workspace_admin,
    _resolve_project,
)
from plane.utils.copilot_registry import page_queryset
from crum import set_current_user

#: How long the app lets a completed export's download link live. The list and
#: detail reads use it to tell "queued", "failed" and "ready but expired" apart.
_EXPORT_LINK_TTL_HOURS = 7 * 24


def _export_row(export) -> dict:
    """One export row, with the reason/progress a person asking "did it work?" needs.

    The download URL is deliberately absent: it is a signed URL, and it belongs
    in export history, not in a chat transcript. ``download_available`` says
    whether the file can still be fetched.
    """
    from datetime import timedelta

    from django.utils import timezone as _tz

    from plane.db.models import Project

    project_ids = [str(pid) for pid in (export.project or []) if pid]
    names = dict(Project.objects.filter(pk__in=project_ids).values_list("id", "identifier")) if project_ids else {}
    expired = (
        export.status == "completed"
        and export.created_at is not None
        and export.created_at < _tz.now() - timedelta(hours=_EXPORT_LINK_TTL_HOURS)
    )
    return {
        "id": str(export.id),
        "name": export.name or "",
        "type": export.type,
        "provider": export.provider,
        "status": export.status,
        "reason": export.reason or "",
        "projects": [{"id": str(pid), "identifier": names.get(pid, "")} for pid in project_ids],
        "initiated_by": str(export.initiated_by_id) if export.initiated_by_id else None,
        "created_at": export.created_at.isoformat() if export.created_at else None,
        "download_available": export.status == "completed" and bool(export.url) and not expired,
        "link_expired": expired,
    }


def _visible_exports(user, slug: str):
    """The exports in the workspace the user may see.

    A workspace admin sees every export; everyone else sees their own. Both are
    scoped to the workspace the tool is called in.
    """
    queryset = ExporterHistory.objects.filter(workspace__slug=slug)
    if not _is_workspace_admin(user, slug):
        queryset = queryset.filter(initiated_by=user)
    return queryset.select_related("initiated_by").order_by("-created_at")


def _run_list_exports(user, slug, args):
    queryset = _visible_exports(user, slug)
    status = (args.get("status") or "").strip()
    if status:
        if status not in ("queued", "processing", "completed", "failed"):
            return {"error": f"Unknown status “{status}”. Use queued, processing, completed or failed."}
        queryset = queryset.filter(status=status)
    provider = (args.get("provider") or "").strip()
    if provider:
        queryset = queryset.filter(provider=provider)
    query = (args.get("query") or "").strip()
    if query:
        queryset = queryset.filter(name__icontains=query)
    page = page_queryset(queryset, args.get("cursor"), row_mapper=_export_row)
    result = {
        "exports": page["page"],
        "count": page["count"],
        "truncated": page["truncated"],
        "next_cursor": page["next_cursor"],
        "scope": "workspace" if _is_workspace_admin(user, slug) else "mine",
    }
    if page["truncated"]:
        result["hint"] = "Pass `next_cursor` to page through the exports."
    return result


def _run_get_export(user, slug, args):
    ref = str(args.get("export_id") or "").strip()
    if not ref:
        return {"error": "An export id is required"}
    queryset = _visible_exports(user, slug)
    try:
        export = queryset.filter(pk=ref).first()
    except Exception:  # noqa: BLE001 - a non-UUID reference is just "not found"
        export = None
    if export is None:
        export = queryset.filter(name__iexact=ref).first()
    if export is None:
        return {"error": "Export not found or access denied"}
    row = _export_row(export)
    row["filters"] = export.filters or {}
    row["rich_filters"] = export.rich_filters or {}
    row["summary"] = _export_summary(row)
    return row


def _export_summary(row: dict) -> str:
    """One sentence about an export's state, for the model to quote."""
    name = row["name"] or "the export"
    if row["status"] == "failed":
        return f"{name} failed" + (f": {row['reason']}" if row["reason"] else ".")
    if row["status"] == "completed":
        if row["link_expired"]:
            return f"{name} completed, but its download link has expired; export again to get a fresh file."
        return f"{name} completed and is ready to download."
    return f"{name} is {row['status']}."


def _execute_export_work_items(user, slug, args, project, project_id):
    from plane.utils.porters.exporter import DataExporter
    from plane.utils.porters.serializers.issue import IssueExportSerializer

    provider = args.get("provider") or "csv"
    if provider not in ("csv", "xlsx", "json"):
        return {"error": f"Provider '{provider}' not found. Use csv, xlsx or json."}

    # Resolve the projects to export. Default: every project the user is an
    # active member of (mirrors the export view).
    project_refs = args.get("project_ids") or []
    if project_refs:
        projects = []
        for ref in project_refs:
            project = _resolve_project(user, slug, str(ref))
            if project is not None:
                projects.append(project)
        if not projects:
            return {"error": "No accessible projects matched"}
    else:
        projects = list(_accessible_projects(user, slug).filter(archived_at__isnull=True))
        if not projects:
            return {"error": "No projects to export"}

    project_ids = [str(p.id) for p in projects]

    # Build the filtered queryset, mirroring the export task's visibility
    # rules plus the requested filters.
    from plane.db.models import Issue as IssueModel

    qs = IssueModel.objects.filter(
        workspace__slug=slug,
        project_id__in=project_ids,
        project__archived_at__isnull=True,
    )
    query = (args.get("query") or "").strip()
    if query:
        qs = qs.filter(name__icontains=query)
    if args.get("state_id"):
        qs = qs.filter(state_id=args["state_id"])
    if args.get("priority"):
        qs = qs.filter(priority=args["priority"])
    if args.get("assignee_id"):
        qs = qs.filter(assignees__id=args["assignee_id"])
    if args.get("label_id"):
        qs = qs.filter(labels__id=args["label_id"])
    qs = (
        qs.select_related("project", "workspace", "state", "created_by")
        .prefetch_related("labels", "assignees", "issue_comments", "issue_relation", "issue_related")
        .distinct()
    )

    exporter = DataExporter(IssueExportSerializer, format_type=provider)
    filename, content = exporter.export(f"{slug}-export", qs)

    # Record the export so it shows in the user's export history, then offer
    # to save the file to the vault.
    set_current_user(user)
    try:
        record = ExporterHistory.objects.create(
            workspace=projects[0].workspace,
            project=project_ids,
            initiated_by=user,
            provider=provider,
            type="issue_exports",
            status="completed",
            name=filename,
        )
    finally:
        set_current_user(None)

    result = {
        "id": str(record.id),
        "filename": filename,
        "provider": provider,
        "count": qs.count(),
        "projects": project_ids,
    }

    # Offer to save the file to the vault. When the caller asked for it (or
    # by default), write the bytes into the first project's vault.
    save_to_vault = args.get("save_to_vault", True)
    if save_to_vault and projects:
        from plane.utils import copilot_vault

        saved = copilot_vault.vault_save_file(
            projects[0],
            "/",
            filename,
            user,
            content=content if isinstance(content, bytes) else content.encode("utf-8"),
            content_type="application/octet-stream",
            description=f"Work item export ({provider})",
        )
        if "error" in saved:
            result["vault"] = {"error": saved["error"]}
        else:
            result["vault"] = saved
    return result


def _describe_export_work_items(user, slug, args):
    provider = args.get("provider", "csv")
    projects = args.get("project_ids") or []
    where = f" from {len(projects)} project(s)" if projects else " from all projects"
    return f"Export work items as {provider}{where}"


def _describe_list_exports(user, slug, args):
    return "Run list_exports"


def _describe_get_export(user, slug, args):
    return "Run get_export"


def _activity_list_exports(args, index, total):
    return "Listing exports"


def _activity_get_export(args, index, total):
    return "Reading an export"


TOOLS = [
    Tool(
        name="export_work_items",
        tier="mutating",
        area="exports",
        schema={
            "type": "function",
            "function": {
                "name": "export_work_items",
                "description": (
                    "Export work items to a file (csv, xlsx or json), optionally filtered by "
                    "project, state, priority, assignee or label. Requires approval. The result "
                    "offers to save the file to the project vault."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "provider": {"type": "string", "enum": ["csv", "xlsx", "json"]},
                        "project_ids": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "Project UUIDs or identifiers; omit to export all the user's projects",
                        },
                        "query": {"type": "string", "description": "Optional text to match against titles"},
                        "state_id": {"type": "string"},
                        "priority": {"type": "string", "enum": ["urgent", "high", "medium", "low", "none"]},
                        "assignee_id": {"type": "string", "description": "User UUID"},
                        "label_id": {"type": "string"},
                        "save_to_vault": {
                            "type": "boolean",
                            "description": "Also save the exported file into the project vault (default true)",
                        },
                    },
                    "required": ["provider"],
                },
            },
        },
        execute=_execute_export_work_items,
        describe=_describe_export_work_items,
        workspace=True,
    ),
    Tool(
        name="list_exports",
        tier="read",
        area="exports",
        schema={
            "type": "function",
            "function": {
                "name": "list_exports",
                "description": (
                    "List data exports newest first, with each one's status (queued, processing, completed "
                    "or failed), its failure reason and whether its download is still available. Workspace "
                    "admins see every export in the workspace; everyone else sees the ones they started. "
                    "Filter by status, provider or a text query; page with next_cursor."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "status": {"type": "string", "enum": ["queued", "processing", "completed", "failed"]},
                        "provider": {"type": "string", "enum": ["csv", "xlsx", "json"]},
                        "query": {"type": "string", "description": "Text to match against the export's file name"},
                        "cursor": {"type": "string"},
                    },
                    "required": [],
                },
            },
        },
        run=_run_list_exports,
        describe=_describe_list_exports,
        activity_line=_activity_list_exports,
        workspace=True,
    ),
    Tool(
        name="get_export",
        tier="read",
        area="exports",
        schema={
            "type": "function",
            "function": {
                "name": "get_export",
                "description": (
                    "Read one export: its status, failure reason, the projects and filters it covered, "
                    "whether the download is still available, and a one-line summary."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "export_id": {"type": "string", "description": "Export UUID (from list_exports)"},
                    },
                    "required": ["export_id"],
                },
            },
        },
        run=_run_get_export,
        describe=_describe_get_export,
        activity_line=_activity_get_export,
        workspace=True,
    ),
]

for _tool in TOOLS:
    registry.register(_tool)
