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
    _resolve_project,
)
from crum import set_current_user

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
    qs = qs.select_related("project", "workspace", "state", "created_by").prefetch_related(
        "labels", "assignees", "issue_comments", "issue_relation", "issue_related"
    ).distinct()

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

# ------------------------------------------------------------------
# Webhooks (workspace admins only)
# ------------------------------------------------------------------


def _describe_export_work_items(user, slug, args):
    provider = args.get("provider", "csv")
    projects = args.get("project_ids") or []
    where = f" from {len(projects)} project(s)" if projects else " from all projects"
    return f"Export work items as {provider}{where}"


TOOLS = [
    Tool(
        name='export_work_items',
        tier="mutating",
        area='exports',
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
]

for _tool in TOOLS:
    registry.register(_tool)
