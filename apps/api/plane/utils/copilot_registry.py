# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The Copilot's entity registry.

One declarative table of everything the Copilot can reach, each entry mapped to
Plane's existing model, view and serializer. The four general tools
(``describe``, ``list``, ``get``, ``search``) are driven by this table instead
of one bespoke tool per feature.

Rules the registry embeds:

- Reads always resolve against the signed-in user's own membership, so the
  Copilot can see exactly what that person sees in the UI and no more.
- Members are readable only: they can be returned and referenced (as ids) when
  creating or updating work items, but the Copilot never creates or edits them.
  ``read_only`` is ``True`` for that entry. Labels, states and estimates are
  writable, with their write tools in ``Entity``'s write-tool table.
- Tool results are *data*: described fields come from the entity's serializer
  where possible, and never carry instructions.

The actual write capabilities live in ``ai_copilot`` (the "area" tools). This
module only *reads*; writes stay behind the approval card there.
"""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass
from datetime import timedelta
from typing import Callable, Optional

from django.db.models import Q
from django.utils import timezone

# How many rows a single `list` page returns. The caller walks pages with the
# cursor this returns; `MAX_CONTEXT_ITEMS` in ai_copilot is the older hard cap.
LIST_PAGE_SIZE = 25

# Upper bound on the pages a single search() walks per entity. Generous: beyond
# this many rows a workspace is pathological, and the bound only guards against
# a reader that failed to advance its cursor (which would otherwise loop).
_SEARCH_MAX_PAGES = 1000


@dataclass(frozen=True)
class Entity:
    """One reachable entity type and how it is read.

    ``scope`` is ``project`` (needs a ``project_id``), ``workspace`` (spans the
    workspace the user belongs to) or ``user`` (the acting user's own records).
    ``read_only`` marks entities the Copilot may read but never create or edit.
    """

    key: str
    label: str
    scope: str
    result_key: str
    read_only: bool
    filters: tuple[str, ...]
    fields: tuple[str, ...]
    search: tuple[str, ...]
    description: str


# The single source of truth. Ordered so the settings UI and describe() list
# entities in a stable, human order.
REGISTRY: dict[str, Entity] = {
    ent.key: ent
    for ent in [
        Entity(
            "work_item",
            "Work item",
            "project",
            "work_items",
            False,
            ("project_id", "query", "state", "priority", "assignee", "label"),
            (
                "identifier",
                "name",
                "state",
                "priority",
                "assignees",
                "labels",
                "start_date",
                "target_date",
                "description",
            ),
            ("issue", "work_item"),
            "An issue in a project: title, state, priority, assignees, labels, dates and a rich description.",
        ),
        Entity(
            "comment",
            "Comment",
            "project",
            "comments",
            False,
            ("project_id", "work_item", "query"),
            ("id", "author", "work_item", "text", "created_at"),
            ("comment",),
            "A comment left on a work item.",
        ),
        Entity(
            "module",
            "Module",
            "project",
            "modules",
            False,
            ("project_id", "query", "status"),
            (
                "id",
                "name",
                "lead",
                "members",
                "description",
                "status",
                "start_date",
                "target_date",
                "page_id",
                "page",
            ),
            ("module",),
            "A group of work items in a project, with an optional lead, members and one workspace page.",
        ),
        Entity(
            "view",
            "View",
            "project",
            "views",
            False,
            ("project_id", "query"),
            ("id", "name", "access", "owned_by", "query"),
            ("issue_view", "view"),
            "A saved filter (view) over a project's work items.",
        ),
        Entity(
            "cycle",
            "Cycle",
            "project",
            "cycles",
            False,
            ("project_id", "query", "status", "start_date", "end_date", "target_date"),
            ("id", "name", "description", "status", "start_date", "end_date", "total_issues", "completed_issues"),
            ("cycle",),
            "A time-boxed sprint of work items in a project, with dates, a status and progress counts.",
        ),
        Entity(
            "page",
            "Page",
            "project",
            "pages",
            False,
            ("project_id", "query"),
            ("id", "name", "owned_by", "description", "updated_at"),
            ("page",),
            "A document page in a project.",
        ),
        Entity(
            "intake_item",
            "Intake item",
            "project",
            "intake_items",
            False,
            ("project_id", "status", "query"),
            ("id", "status", "snoozed_till", "duplicate_to", "source", "issue", "issue_name"),
            ("intake_item",),
            "An inbox submission awaiting triage; it can be accepted, declined, snoozed or marked a duplicate.",
        ),
        Entity(
            "sticky",
            "Sticky",
            "user",
            "stickies",
            False,
            ("query",),
            ("id", "name", "description", "color", "background_color"),
            ("sticky",),
            "A personal sticky note owned by the acting user.",
        ),
        Entity(
            "quick_link",
            "Quick link",
            "user",
            "quick_links",
            False,
            ("query",),
            ("id", "title", "url"),
            ("quick_link",),
            "A personal saved link owned by the acting user.",
        ),
        Entity(
            "draft",
            "Draft work item",
            "user",
            "drafts",
            False,
            ("query", "project_id"),
            ("id", "name", "project", "state", "priority", "target_date"),
            ("draft",),
            "A draft work item the acting user has not yet promoted to a real issue.",
        ),
        Entity(
            "notification",
            "Notification",
            "user",
            "notifications",
            False,
            ("query", "read", "archived"),
            ("id", "title", "entity_name", "read_at", "archived_at", "created_at"),
            ("notification",),
            "A notification addressed to the acting user.",
        ),
        Entity(
            "memory",
            "Memory",
            "user",
            "memories",
            False,
            ("query",),
            ("id", "text", "source_message", "created_at"),
            ("memory",),
            "A personal memory the copilot has saved about the acting user, across conversations.",
        ),
        Entity(
            "project",
            "Project",
            "workspace",
            "projects",
            False,
            ("query",),
            ("id", "name", "identifier", "description"),
            ("project",),
            "A project in the workspace the acting user is a member of.",
        ),
        Entity(
            "member",
            "Member",
            "workspace",
            "members",
            True,
            ("query",),
            ("id", "member_id", "display_name", "email", "role", "is_active"),
            ("member", "user_mention"),
            "A member of the workspace (readable only; referenced as an assignee on work items).",
        ),
        Entity(
            "export",
            "Export",
            "user",
            "exports",
            False,
            ("query",),
            ("id", "name", "provider", "status", "url", "created_at"),
            ("export",),
            "A data export the acting user initiated.",
        ),
        Entity(
            "webhook",
            "Webhook",
            "workspace",
            "webhooks",
            False,
            ("query",),
            ("id", "url", "is_active", "project", "issue", "module", "cycle", "issue_comment"),
            ("webhook",),
            "A workspace webhook subscription.",
        ),
        Entity(
            "agent_rule",
            "Agent rule",
            "workspace",
            "agent_rules",
            False,
            ("kind", "query"),
            ("id", "name", "kind", "trigger", "instruction", "allowed_tools", "delivery", "enabled"),
            ("agent", "rule"),
            "A proactive agent rule the acting user may manage: when it runs and what it may propose.",
        ),
        Entity(
            "vault_file",
            "Vault file",
            "project",
            "files",
            False,
            ("project_id", "path", "query"),
            ("name", "path", "type", "size", "description"),
            ("vault_file",),
            "A file stored in a project's file vault.",
        ),
        Entity(
            "template",
            "Template",
            "workspace",
            "templates",
            False,
            ("project_id", "query", "kind"),
            ("id", "name", "kind", "description", "icon", "is_default", "section_count"),
            ("template",),
            (
                "A project template: an ordered set of document sections, for work items "
                "(kind=task) or pages (kind=page). list_templates lists its sections."
            ),
        ),
        # -------------------------------------------------------------
        # Reference entities that the Copilot can both read and write. Labels,
        # states and estimates are created, edited and (for labels and states)
        # deleted through their area tools, which are project-admin (or, for
        # estimate points, admin/member) gated exactly like the settings UI.
        # -------------------------------------------------------------
        Entity(
            "label",
            "Label",
            "project",
            "labels",
            False,
            ("project_id", "query"),
            ("id", "name", "color", "description"),
            ("label",),
            "A label that can be attached to work items, and created or edited by a project admin.",
        ),
        Entity(
            "state",
            "State",
            "project",
            "states",
            False,
            ("project_id", "query"),
            ("id", "name", "group", "color", "default"),
            ("state",),
            "A work flow state in a project, created or edited by a project admin.",
        ),
        Entity(
            "estimate",
            "Estimate",
            "project",
            "estimates",
            False,
            ("project_id", "query"),
            ("id", "name", "type", "description"),
            ("estimate",),
            "An estimate scale in a project; its point values are managed by admins or members.",
        ),
    ]
}

# A stable list, mirroring REGISTRY insertion order.
ENTITY_KEYS = tuple(REGISTRY)

# Entities that may be written, in stable order (read_only entities are never
# writable, whatever a workspace settings screen offers).
WRITABLE_ENTITY_KEYS = tuple(key for key, ent in REGISTRY.items() if not ent.read_only)

# The Copilot's write tools, grouped by the entity they mutate. This is the
# entity-level switch: disabling writes to an entity folds its tools into the
# disabled set (see ``disabled_tools_for`` in ai_copilot), on top of the
# per-tool switches. Every mutating/destructive tool belongs to exactly one
# entity, so an admin can reason at either granularity.
#
# ``insert_visual`` spans document bodies, comments and template sections — a
# single tool, which the "exactly one entity" invariant forces into one set. It
# is filed under work items: that is its default and most common target, and it
# is the document whose description it writes first. A workspace that switches
# work-item writes off therefore loses visuals everywhere, which is the safe
# reading — a visual *is* a document write. (Comments and pages still keep their
# own write tools for their own bodies.)
ENTITY_WRITE_TOOLS: dict[str, frozenset[str]] = {
    "work_item": frozenset(
        {
            "create_work_item",
            "create_work_items",
            "create_work_items_from_table",
            "update_work_item",
            "update_work_items",
            "restore_work_item_description",
            "add_work_item_relation",
            "remove_work_item_relation",
            "add_work_item_link",
            "add_work_item_attachment",
            "add_work_item_reaction",
            "remove_work_item_reaction",
            "add_work_item_subscribers",
            "remove_work_item_subscribers",
            "insert_visual",
            "insert_html_block",
            "restore_work_item",
            "archive_work_item",
            "delete_work_item",
            "archive_work_items",
            "delete_work_items",
            # Moving items into another project is a work-item write that also
            # touches two projects; it is switched off with work-item writes.
            "move_work_items_to_project",
        }
    ),
    "comment": frozenset(
        {
            "add_work_item_comment",
            "add_anchored_comment",
            "resolve_thread",
            "reply_to_thread",
            "edit_work_item_comment",
            "delete_work_item_comment",
            # Attaching a file to a comment is a work-item comment write, so a
            # workspace that switched comments off does not get it either.
            "add_comment_attachment",
            "add_work_item_comment_reaction",
            "remove_work_item_comment_reaction",
        }
    ),
    "module": frozenset(
        {
            "create_module",
            "create_modules",
            "update_module",
            "add_module_link",
            "remove_module_link",
            "create_module_page",
            "link_module_page",
            "unlink_module_page",
            "add_work_items_to_module",
            "remove_work_items_from_module",
            "move_work_items",
            "restore_module",
            "archive_module",
            "delete_module",
        }
    ),
    "view": frozenset({"create_view", "update_view", "delete_view"}),
    "cycle": frozenset(
        {
            "create_cycle",
            "update_cycle",
            "add_work_items_to_cycle",
            "remove_work_items_from_cycle",
            "transfer_unfinished_work",
            "restore_cycle",
            "archive_cycle",
        }
    ),
    "page": frozenset(
        {
            "create_page",
            "update_page",
            "append_page_section",
            "duplicate_page",
            "set_page_lock",
            "set_page_access",
            "restore_page_version",
            "archive_page",
            "delete_page",
            "add_page_comment",
            "edit_page_comment",
            "delete_page_comment",
            "set_page_comment_resolved",
            "attach_file_to_page",
        }
    ),
    "sticky": frozenset({"create_sticky", "update_sticky", "sticky_to_work_item", "delete_sticky"}),
    "quick_link": frozenset({"create_quick_link", "update_quick_link", "delete_quick_link"}),
    "draft": frozenset({"create_draft", "update_draft", "draft_to_work_item", "delete_draft"}),
    "notification": frozenset(
        {
            "mark_notification_read",
            "mark_all_notifications_read",
            "archive_notification",
            "unarchive_notification",
            "snooze_notification",
        }
    ),
    "project": frozenset(
        {
            "create_project",
            "update_project",
            "restore_project",
            "archive_project",
            "add_project_members",
            "remove_project_members",
            "change_project_member_role",
            "invite_project_members",
        }
    ),
    "intake_item": frozenset(
        {
            "accept_intake_item",
            "decline_intake_item",
            "snooze_intake_item",
            "mark_intake_duplicate",
        }
    ),
    "memory": frozenset({"remember", "forget"}),
    "agent_rule": frozenset({"create_agent_rule", "update_agent_rule", "pause_agent_rule", "delete_agent_rule"}),
    "export": frozenset({"export_work_items"}),
    "webhook": frozenset({"create_webhook", "update_webhook", "delete_webhook", "enable_webhook", "disable_webhook"}),
    "vault_file": frozenset({"vault_create_folder", "vault_save_file", "vault_rename", "vault_move", "vault_delete"}),
    # Templates are read through the template tools and written through the
    # apply / fill / section tools, so an admin can switch template writes off
    # on their own (a work item created with a template is still a work-item write).
    # Authoring a template (create/update/delete/duplicate it and its sections)
    # is a template write too: switching template writes off switches both off.
    "template": frozenset(
        {
            "apply_template",
            "apply_template_to_many",
            "fill_empty_sections",
            "convert_to_template",
            "convert_to_template_to_many",
            "create_document_from_template",
            "regenerate_template_section",
            "edit_template_card",
            "edit_template_row",
            "create_template",
            "update_template",
            "delete_template",
            "duplicate_template",
            "add_template_section",
            "update_template_section",
            "delete_template_section",
            "reorder_template_sections",
        }
    ),
    "label": frozenset({"create_label", "update_label", "delete_label"}),
    "state": frozenset({"create_state", "update_state", "delete_state"}),
    "estimate": frozenset({"create_estimate_point", "update_estimate_point"}),
}


def entity_write_tools(key: str) -> frozenset[str]:
    """The write tools that mutate ``key``, or an empty set."""
    return ENTITY_WRITE_TOOLS.get(key, frozenset())


def read_disabled_entities(workspace) -> set[str]:
    """Entities the workspace has switched off for reading.

    Mirrors the ``disabled_tools`` idiom: the workspace stores the *disabled*
    set, so an entity added to the registry in a later release stays readable
    in old workspaces. Unknown/removed keys are ignored so a stale setting
    cannot break a turn.
    """
    raw = (getattr(workspace, "ai_settings", None) or {}).get("disabled_read_entities") or []
    if not isinstance(raw, list):
        raw = []
    return {key for key in raw if key in REGISTRY}


def write_disabled_entities(workspace) -> set[str]:
    """Entities the workspace has switched off for writing (writable ones only)."""
    raw = (getattr(workspace, "ai_settings", None) or {}).get("disabled_write_entities") or []
    if not isinstance(raw, list):
        raw = []
    writable = set(WRITABLE_ENTITY_KEYS)
    return {key for key in raw if key in writable}


def entity(key: str) -> Optional[Entity]:
    """Resolve an entity key, ignoring case and a handful of aliases."""
    key = (key or "").strip().lower()
    aliases = {
        "workitem": "work_item",
        "issue": "work_item",
        "quicklink": "quick_link",
        "draft_issue": "draft",
        "vault": "vault_file",
        "vault_file": "vault_file",
        "webhooks": "webhook",
    }
    key = aliases.get(key, key)
    return REGISTRY.get(key)


# ---------------------------------------------------------------------------
# Shared scope helpers (mirrors ai_copilot's, but owned here so the registry
# never imports the agent loop).
# ---------------------------------------------------------------------------


def accessible_projects(user, slug: str):
    from plane.db.models import Project, ProjectMember

    project_ids = ProjectMember.objects.filter(member=user, workspace__slug=slug, is_active=True).values_list(
        "project_id", flat=True
    )
    return Project.objects.filter(workspace__slug=slug, pk__in=project_ids)


def resolve_project(user, slug: str, project_ref: str):
    """A project the user can access, by UUID or identifier, or None."""

    if not project_ref:
        return None
    projects = accessible_projects(user, slug)
    try:
        project = projects.filter(pk=project_ref).first()
    except Exception:
        project = None
    if project is None:
        project = projects.filter(identifier__iexact=str(project_ref)).first()
    return project


def issue_identifier(issue) -> str:
    return f"{issue.project.identifier}-{issue.sequence_id}"


def resolve_issue(user, slug: str, project_ref: str, identifier: str):
    from plane.db.models import Issue

    project = resolve_project(user, slug, project_ref)
    if project is None:
        return None
    queryset = Issue.issue_objects.filter(project_id=project.id, workspace__slug=slug)
    ref = str(identifier or "").strip()
    if not ref:
        return None
    try:
        issue = queryset.filter(pk=ref).first()
        if issue is not None:
            return issue
    except Exception:
        pass
    prefix = project.identifier
    if prefix and ref.upper().startswith(f"{prefix.upper()}-"):
        ref = ref[len(prefix) + 1 :]
    try:
        sequence = int(ref)
    except (ValueError, TypeError):
        return None
    return queryset.filter(sequence_id=sequence).first()


# ---------------------------------------------------------------------------
# List paging. A cursor is an opaque, url-safe encoding of the next offset.
# ---------------------------------------------------------------------------


def encode_cursor(offset: int) -> str:
    data = json.dumps({"o": offset}, separators=(",", ":"))
    return base64.urlsafe_b64encode(data.encode("utf-8")).decode("ascii").rstrip("=")


def decode_cursor(cursor: str) -> int:
    if not cursor:
        return 0
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        raw = base64.urlsafe_b64decode(padded.encode("ascii"))
        data = json.loads(raw.decode("utf-8"))
        offset = data.get("o", 0)
        return offset if isinstance(offset, int) and offset >= 0 else 0
    except Exception:
        return 0


def page_list(items: list, cursor: Optional[str] = None, page_size: int = LIST_PAGE_SIZE) -> dict:
    """Page a list of dicts into ``{<items>, next_cursor, count, truncated}``."""
    offset = decode_cursor(cursor or "")
    page = items[offset : offset + page_size]
    next_offset = offset + len(page)
    return {
        "count": len(items),
        "truncated": next_offset < len(items),
        "next_cursor": encode_cursor(next_offset) if next_offset < len(items) else None,
        "page": page,
    }


def page_queryset(
    qs,
    cursor: Optional[str] = None,
    page_size: int = LIST_PAGE_SIZE,
    row_mapper: Optional[Callable] = None,
) -> dict:
    """Page a queryset with a DB-side ``count()`` and ``LIMIT/OFFSET``.

    Unlike :func:`page_list` (which pages an in-memory list), this never slices
    the queryset to a fixed cap first: ``count`` is the true total and
    ``truncated`` is true whenever there are rows past the current page, however
    many there are. ``row_mapper`` turns each model row into a dict; when it is
    omitted the page holds the model instances themselves.
    """
    total = qs.count()
    offset = decode_cursor(cursor or "")
    page_qs = qs[offset : offset + page_size]
    page = [row_mapper(row) for row in page_qs] if row_mapper is not None else list(page_qs)
    next_offset = offset + len(page)
    truncated = next_offset < total
    return {
        "count": total,
        "truncated": truncated,
        "next_cursor": encode_cursor(next_offset) if truncated else None,
        "page": page,
    }


def _page_result(result_key: str, page: dict, hint: Optional[str] = None) -> dict:
    """The standard ``{<result_key>, count, truncated, next_cursor}`` envelope.

    A truncated page also carries a ``hint`` telling the model how to narrow or
    page, so a capped result is never mistaken for the whole set.
    """
    result = {
        result_key: page["page"],
        "count": page["count"],
        "truncated": page["truncated"],
        "next_cursor": page["next_cursor"],
    }
    if page["truncated"]:
        result["hint"] = hint or "Pass `next_cursor` to page, or narrow the result with a `query` filter."
    return result


# ---------------------------------------------------------------------------
# describe()
# ---------------------------------------------------------------------------


def describe_entity(spec: Entity) -> dict:
    return {
        "entity": spec.key,
        "label": spec.label,
        "scope": spec.scope,
        "writable": not spec.read_only,
        "read_only": spec.read_only,
        "description": spec.description,
        "filters": list(spec.filters),
        "fields": list(spec.fields),
        "list_result_key": spec.result_key,
        "searchable_via": list(spec.search),
    }


# ---------------------------------------------------------------------------
# list() / get() readers. Each returns a JSON-serialisable dict.
# ---------------------------------------------------------------------------

from plane.db.models import (  # noqa: E402
    Cycle,
    Issue,
    Module,
    State,
    WorkspaceMember,
)


def _display(user) -> str:
    return getattr(user, "display_name", "") or getattr(user, "email", "") or str(user)


def _as_list(value) -> list:
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return [v for v in value if v is not None and v != ""]
    return [value]


def _is_uuid(value) -> bool:
    import uuid as _uuid

    try:
        _uuid.UUID(str(value))
        return True
    except Exception:
        return False


def _state_filter(qs, values: list):
    if not values:
        return qs
    if all(_is_uuid(v) for v in values):
        return qs.filter(state_id__in=values)
    return qs.filter(state__name__in=values)


def _m2m_filter(qs, relation: str, values: list, name_field: str):
    if not values:
        return qs
    if all(_is_uuid(v) for v in values):
        return qs.filter(**{f"{relation}__in": values})
    return qs.filter(**{f"{relation}__{name_field}__in": values})


_ORDER_BY_MAP = {
    "-updated_at": "-updated_at",
    "updated_at": "updated_at",
    "-created_at": "-created_at",
    "created_at": "created_at",
    "priority": "priority",
    "-priority": "-priority",
    "sort_order": "sort_order",
    "-sort_order": "-sort_order",
    "target_date": "target_date",
    "-target_date": "-target_date",
    "start_date": "start_date",
    "-start_date": "-start_date",
}


def _date_q(prop: str, value) -> list:
    """Translate one date filter into a list of ``Q`` conditions on ``prop``.

    Accepts a semantic token (``"overdue"``, ``"today"``, ``"upcoming"``, …) or a
    ``{"before"|"after"|"on"|"range"}`` object. Returns ``[]`` for anything that
    cannot be expressed (so an unrecognised token never silently matches
    everything).
    """
    today = timezone.now().date()
    epoch = "1970-01-01"
    end = "9999-12-31"

    def q_range(start, end_):
        return [Q(**{f"{prop}__range": (start, end_)})]

    if value is None:
        return []
    if isinstance(value, str):
        token = value.strip().lower()
        if token in ("overdue", "past_due", "past due", "before today"):
            return q_range(epoch, today.isoformat())
        if token == "today":
            return [Q(**{f"{prop}": today})]
        if token in ("upcoming", "future", "due soon"):
            return q_range((today + timedelta(days=1)).isoformat(), end)
        if token in ("no_due_date", "no_start_date", "none", "unset", "null", "any", "all"):
            return []
        # A bare YYYY-MM-DD string.
        return [Q(**{f"{prop}": value})]
    if isinstance(value, dict):
        if value.get("range") and isinstance(value["range"], (list, tuple)) and len(value["range"]) == 2:
            return q_range(str(value["range"][0]), str(value["range"][1]))
        if value.get("before"):
            return q_range(epoch, str(value["before"]))
        if value.get("after"):
            return q_range(str(value["after"]), end)
        if value.get("on"):
            return [Q(**{f"{prop}": str(value["on"])})]
        return []
    return []


def apply_issue_filters(qs, filters: Optional[dict]):
    """Apply the work-item filters the Copilot's list layer captures (the same
    flat form the frontend sends) to an ``Issue`` queryset."""
    filters = filters or {}

    query = (filters.get("query") or "").strip()
    if query:
        qs = qs.filter(name__icontains=query)

    qs = _state_filter(qs, _as_list(filters.get("state")))

    state_group = _as_list(filters.get("state_group"))
    if state_group:
        qs = qs.filter(state__group__in=state_group)

    priority = _as_list(filters.get("priority"))
    if priority:
        qs = qs.filter(priority__in=priority)

    labels = _as_list(filters.get("label")) + _as_list(filters.get("labels"))
    qs = _m2m_filter(qs, "labels", labels, "name")

    assignees = _as_list(filters.get("assignee")) + _as_list(filters.get("assignees"))
    qs = _m2m_filter(qs, "assignees", assignees, "email")

    created_by = _as_list(filters.get("created_by"))
    if created_by:
        qs = qs.filter(created_by_id__in=created_by)

    cycle = _as_list(filters.get("cycle"))
    if cycle:
        qs = qs.filter(cycle__in=cycle)

    module = _as_list(filters.get("module"))
    if module:
        # ``Issue`` has no ``modules`` array column: a work item's module lives in
        # the ``ModuleIssue`` through-model, so filter that relation (matching
        # ``IssueFilterSet.filter_module_id_in``). Values may be module UUIDs or
        # module names.
        if all(_is_uuid(v) for v in module):
            qs = qs.filter(issue_module__module_id__in=module, issue_module__deleted_at__isnull=True)
        else:
            qs = qs.filter(issue_module__module__name__in=module, issue_module__deleted_at__isnull=True)

    # Date filters: semantic tokens or {before, after, on, range} objects.
    for key, prop in (("start_date", "start_date"), ("target_date", "target_date")):
        conditions = _date_q(prop, filters.get(key))
        if not conditions:
            continue
        for condition in conditions:
            qs = qs.filter(condition)

    # Created/updated ranges are always object-shaped ({before, after, on, range}).
    for key, prop in (("created_at", "created_at__date"), ("updated_at", "updated_at__date")):
        conditions = _date_q(prop, filters.get(key))
        for condition in conditions:
            qs = qs.filter(condition)

    # ``overdue`` — due before/on today and still in an active state group.
    if filters.get("overdue"):
        today = timezone.now().date()
        qs = qs.filter(
            target_date__isnull=False,
            target_date__lte=today,
            state__group__in=("backlog", "unstarted", "started"),
        )
    # ``due_this_week`` — due today through Sunday and not completed.
    if filters.get("due_this_week"):
        today = timezone.now().date()
        sunday = today + timedelta(days=6 - today.weekday())
        qs = qs.filter(
            target_date__isnull=False,
            target_date__range=(today, sunday),
        ).exclude(state__group="completed")

    order_by = filters.get("order_by")
    key = order_by if isinstance(order_by, str) and order_by in _ORDER_BY_MAP else "-updated_at"
    qs = qs.order_by(_ORDER_BY_MAP[key])

    return qs


# ---------------------------------------------------------------------------
# Row mappers: the JSON shape each entity's list and get readers share. Keeping
# them as module-level functions (not closures inside the list readers) lets
# get() return exactly the same rows as list() without duplicating the shape.
# ---------------------------------------------------------------------------


def _comment_row(c):
    from plane.utils.copilot_work_item_reader import text_of as _text_of

    return {
        "id": str(c.id),
        "author": c.actor.email if c.actor else None,
        "work_item": issue_identifier(c.issue) if c.issue else None,
        "text": _text_of(c.comment_html),
        "created_at": c.created_at.isoformat(),
    }


def _view_row(v):
    return {
        "id": str(v.id),
        "name": v.name,
        "access": v.access,
        "owned_by": str(v.owned_by_id) if v.owned_by_id else None,
        "query": v.query_data if hasattr(v, "query_data") else getattr(v, "query", None),
    }


def _page_row(p):
    return {
        "id": str(p.id),
        "name": p.name,
        "owned_by": _display(p.owned_by) if p.owned_by else None,
        "updated_at": p.updated_at.isoformat(),
    }


def _sticky_row(s):
    return {
        "id": str(s.id),
        "name": s.name or "",
        "description": (s.description_stripped or ""),
        "description_text": (s.description_stripped or ""),
        "color": s.color,
        "background_color": s.background_color,
    }


def _quick_link_row(link):
    return {"id": str(link.id), "title": link.title, "url": link.url}


def _memory_row(memory):
    return {
        "id": str(memory.id),
        "text": memory.text or "",
        "source_message": memory.source_message or "",
        "created_at": memory.created_at.isoformat() if memory.created_at else None,
    }


def _draft_row(d):
    return {
        "id": str(d.id),
        "name": d.name or "",
        "project": d.project.identifier if d.project else None,
        "state": d.state.name if d.state else None,
        "priority": d.priority,
        "target_date": d.target_date.isoformat() if d.target_date else None,
    }


def _notification_row(n):
    return {
        "id": str(n.id),
        "title": n.title,
        "entity_name": n.entity_name,
        "read_at": n.read_at.isoformat() if n.read_at else None,
        "archived_at": n.archived_at.isoformat() if n.archived_at else None,
        "created_at": n.created_at.isoformat(),
    }


def _project_row(p):
    return {"id": str(p.id), "name": p.name, "identifier": p.identifier, "description": p.description or ""}


def _member_row(m):
    return {
        "id": str(m.id),
        "member_id": str(m.member_id),
        "display_name": _display(m.member),
        "email": m.member.email,
        "role": m.role,
        "is_active": m.is_active,
    }


def _export_row(e):
    return {
        "id": str(e.id),
        "name": e.name or "",
        "provider": e.provider,
        "status": e.status,
        "url": e.url,
        "created_at": e.created_at.isoformat(),
    }


def _webhook_row(w):
    return {
        "id": str(w.id),
        "url": w.url,
        "is_active": w.is_active,
        "project": w.project,
        "issue": w.issue,
        "module": w.module,
        "cycle": w.cycle,
        "issue_comment": w.issue_comment,
    }


def _template_row(t):
    return {
        "id": str(t.id),
        "name": t.name,
        "kind": t.kind,
        "description": t.description or "",
        "icon": t.icon,
        "is_default": t.is_default,
        "section_count": t.sections.count(),
    }


def _label_row(lbl):
    return {"id": str(lbl.id), "name": lbl.name, "color": lbl.color, "description": lbl.description or ""}


def _state_row(s):
    return {"id": str(s.id), "name": s.name, "group": s.group, "color": s.color, "default": s.default}


def _estimate_row(e):
    return {"id": str(e.id), "name": e.name, "type": e.type, "description": e.description or ""}


def _list_work_items(user, slug, filters, cursor):
    project = resolve_project(user, slug, filters.get("project_id"))
    qs = Issue.issue_objects.select_related("project", "state").filter(workspace__slug=slug)
    if project is not None:
        qs = qs.filter(project_id=project.id)
    else:
        qs = qs.filter(project_id__in=accessible_projects(user, slug).values_list("id", flat=True))
    qs = apply_issue_filters(qs, filters)
    qs = qs.prefetch_related("assignees", "labels")

    def row(issue):
        return {
            "id": str(issue.id),
            "identifier": issue_identifier(issue),
            "name": issue.name,
            "state": issue.state.name if issue.state else None,
            "priority": issue.priority,
            "assignees": [_display(m.assignee) for m in issue.assignees.all()],
            "labels": [lbl.name for lbl in issue.labels.all()],
        }

    return _page_result("work_items", page_queryset(qs, cursor, row_mapper=row))


def _list_comments(user, slug, filters, cursor):
    from plane.db.models import IssueComment

    project = resolve_project(user, slug, filters.get("project_id"))
    if project is None:
        return {"error": "A project_id is required to list comments"}
    qs = IssueComment.objects.filter(workspace__slug=slug, project_id=project.id, deleted_at__isnull=True)
    if filters.get("work_item"):
        issue = resolve_issue(user, slug, project.id if project else None, filters["work_item"])
        if issue is None:
            return {"error": "Work item not found or access denied"}
        qs = qs.filter(issue_id=issue.id)
    query = (filters.get("query") or "").strip()
    if query:
        qs = qs.filter(comment_html__icontains=query)
    qs = qs.select_related("actor", "issue").order_by("-created_at")
    return _page_result("comments", page_queryset(qs, cursor, row_mapper=_comment_row))


def _module_row(module) -> dict:
    from plane.utils.module_page import live_page

    lead = module.lead
    members = [_display(m.member) for m in module.members.all()] if hasattr(module, "members") else []
    page = live_page(module)
    return {
        "id": str(module.id),
        "name": module.name,
        "lead_id": str(lead.id) if lead else None,
        "lead": _display(lead) if lead else None,
        "members": members,
        "description": module.description or "",
        "status": module.status or None,
        "start_date": module.start_date.isoformat() if module.start_date else None,
        "target_date": module.target_date.isoformat() if module.target_date else None,
        "page_id": str(page.id) if page else None,
        "page": page.name if page else None,
    }


def _list_modules(user, slug, filters, cursor):
    project = resolve_project(user, slug, filters.get("project_id"))
    qs = Module.objects.filter(workspace__slug=slug, archived_at__isnull=True)
    if project is not None:
        qs = qs.filter(project_id=project.id)
    else:
        qs = qs.filter(project_id__in=accessible_projects(user, slug).values_list("id", flat=True))
    query = (filters.get("query") or "").strip()
    if query:
        qs = qs.filter(name__icontains=query)
    if filters.get("status"):
        qs = qs.filter(status=filters["status"])
    qs = qs.select_related("lead", "page").prefetch_related("members").order_by("-created_at")
    return _page_result("modules", page_queryset(qs, cursor, row_mapper=_module_row))


def _cycle_row(cycle) -> dict:
    status = cycle.status if hasattr(cycle, "status") else None
    if status == "CURRENT":
        status = "current"
    elif status is not None:
        status = cycle.status.lower()
    total = getattr(cycle, "total_issues", None)
    completed = getattr(cycle, "completed_issues", None)
    return {
        "id": str(cycle.id),
        "name": cycle.name,
        "description": cycle.description or "",
        "status": status,
        "start_date": cycle.start_date.isoformat() if getattr(cycle, "start_date", None) else None,
        "end_date": cycle.end_date.isoformat() if getattr(cycle, "end_date", None) else None,
        "total_issues": total,
        "completed_issues": completed,
    }


def _list_cycles(user, slug, filters, cursor):
    project = resolve_project(user, slug, filters.get("project_id"))
    if project is not None:
        qs = Cycle.objects.filter(workspace__slug=slug, project_id=project.id, archived_at__isnull=True)
    else:
        qs = Cycle.objects.filter(
            workspace__slug=slug,
            project_id__in=accessible_projects(user, slug).values_list("id", flat=True),
            archived_at__isnull=True,
        )
    query = (filters.get("query") or "").strip()
    if query:
        qs = qs.filter(name__icontains=query)
    status = (filters.get("status") or "").strip().lower()
    if status:
        now = timezone.now()
        if status in ("current", "active"):
            qs = qs.filter(start_date__lte=now, end_date__gte=now)
        elif status == "upcoming":
            qs = qs.filter(start_date__gt=now)
        elif status == "completed":
            qs = qs.filter(end_date__lt=now)
        elif status == "draft":
            qs = qs.filter(start_date__isnull=True, end_date__isnull=True)
    if filters.get("start_date"):
        qs = qs.filter(start_date__gte=filters["start_date"])
    if filters.get("end_date") or filters.get("target_date"):
        qs = qs.filter(end_date__lte=filters.get("end_date") or filters.get("target_date"))
    qs = qs.order_by("-created_at")

    def row(cycle):
        from django.db.models import Count
        from django.db.models import Q

        annotated = (
            Cycle.objects.filter(pk=cycle.pk)
            .annotate(
                total_issues=Count(
                    "issue_cycle",
                    filter=Q(
                        issue_cycle__deleted_at__isnull=True,
                        issue_cycle__issue__archived_at__isnull=True,
                        issue_cycle__issue__deleted_at__isnull=True,
                    ),
                ),
                completed_issues=Count(
                    "issue_cycle",
                    filter=Q(
                        issue_cycle__deleted_at__isnull=True,
                        issue_cycle__issue__archived_at__isnull=True,
                        issue_cycle__issue__deleted_at__isnull=True,
                        issue_cycle__issue__state__group="completed",
                    ),
                ),
            )
            .first()
        )
        return _cycle_row(annotated if annotated is not None else cycle)

    return _page_result("cycles", page_queryset(qs, cursor, row_mapper=row))


# Intake status codes (``IntakeIssueStatus``) mapped to their spoken labels; the
# list/get readers speak the same labels as the frontend ("declined" for -1).
_INTAKE_STATUS_LABELS = {-2: "pending", -1: "declined", 0: "snoozed", 1: "accepted", 2: "duplicate"}
_INTAKE_STATUS_BY_LABEL = {label: code for code, label in _INTAKE_STATUS_LABELS.items()}


def _intake_item_row(item) -> dict:
    issue = item.issue
    return {
        "id": str(item.id),
        "status": _INTAKE_STATUS_LABELS.get(item.status, str(item.status)),
        "snoozed_till": item.snoozed_till.isoformat() if item.snoozed_till else None,
        "duplicate_to": issue_identifier(item.duplicate_to) if item.duplicate_to else None,
        "source": item.source,
        "issue": issue_identifier(issue) if issue else None,
        "issue_name": issue.name if issue else None,
    }


def _list_intake_items(user, slug, filters, cursor):
    from plane.db.models import IntakeIssue

    project = resolve_project(user, slug, filters.get("project_id"))
    qs = IntakeIssue.objects.filter(workspace__slug=slug)
    if project is not None:
        qs = qs.filter(project_id=project.id)
    else:
        qs = qs.filter(project_id__in=accessible_projects(user, slug).values_list("id", flat=True))

    status = filters.get("status")
    if status not in (None, ""):
        codes: list[int] = []
        for raw in _as_list(status):
            token = str(raw).strip().lower()
            try:
                codes.append(int(token))
            except ValueError:
                code = _INTAKE_STATUS_BY_LABEL.get(token)
                if code is not None:
                    codes.append(code)
        if codes:
            qs = qs.filter(status__in=codes)

    query = (filters.get("query") or "").strip()
    if query:
        qs = qs.filter(issue__name__icontains=query)

    qs = qs.select_related("issue", "duplicate_to").order_by("-created_at")
    return _page_result("intake_items", page_queryset(qs, cursor, row_mapper=_intake_item_row))


def _list_views(user, slug, filters, cursor):
    from plane.db.models import IssueView

    project = resolve_project(user, slug, filters.get("project_id"))
    if project is not None:
        qs = IssueView.objects.filter(project_id=project.id, deleted_at__isnull=True)
    else:
        qs = IssueView.objects.filter(
            project_id__in=accessible_projects(user, slug).values_list("id", flat=True),
            deleted_at__isnull=True,
        )
    query = (filters.get("query") or "").strip()
    if query:
        qs = qs.filter(name__icontains=query)
    qs = qs.order_by("-created_at")

    return _page_result("views", page_queryset(qs, cursor, row_mapper=_view_row))


def _list_pages(user, slug, filters, cursor):
    from django.db.models import Q

    from plane.db.models import Page, ProjectPage

    project = resolve_project(user, slug, filters.get("project_id"))
    if project is not None:
        page_ids = ProjectPage.objects.filter(project_id=project.id, deleted_at__isnull=True).values_list(
            "page_id", flat=True
        )
        qs = Page.objects.filter(workspace__slug=slug, pk__in=page_ids, archived_at__isnull=True)
    else:
        page_ids = ProjectPage.objects.filter(
            project_id__in=accessible_projects(user, slug).values_list("id", flat=True),
            deleted_at__isnull=True,
        ).values_list("page_id", flat=True)
        qs = Page.objects.filter(workspace__slug=slug, pk__in=page_ids, archived_at__isnull=True)
    qs = qs.filter(Q(owned_by=user) | Q(access=Page.PUBLIC_ACCESS))
    query = (filters.get("query") or "").strip()
    if query:
        qs = qs.filter(name__icontains=query)
    qs = qs.order_by("-updated_at")

    return _page_result("pages", page_queryset(qs, cursor, row_mapper=_page_row))


def _list_stickies(user, slug, filters, cursor):
    from django.db.models import Q

    from plane.db.models import Sticky

    qs = Sticky.objects.filter(workspace__slug=slug, owner=user)
    query = (filters.get("query") or "").strip()
    if query:
        qs = qs.filter(Q(name__icontains=query) | Q(description_stripped__icontains=query))
    qs = qs.order_by("-sort_order")

    return _page_result("stickies", page_queryset(qs, cursor, row_mapper=_sticky_row))


def _list_quick_links(user, slug, filters, cursor):
    from plane.db.models import WorkspaceUserLink

    qs = WorkspaceUserLink.objects.filter(workspace__slug=slug, owner=user)
    query = (filters.get("query") or "").strip()
    if query:
        qs = qs.filter(title__icontains=query)
    qs = qs.order_by("-created_at")

    return _page_result("quick_links", page_queryset(qs, cursor, row_mapper=_quick_link_row))


def _list_memory(user, slug, filters, cursor):
    from plane.db.models import CopilotUserMemory

    qs = CopilotUserMemory.objects.filter(workspace__slug=slug, user=user)
    query = (filters.get("query") or "").strip()
    if query:
        qs = qs.filter(text__icontains=query)
    qs = qs.order_by("-created_at")

    return _page_result("memories", page_queryset(qs, cursor, row_mapper=_memory_row))


def _list_drafts(user, slug, filters, cursor):
    from plane.db.models import DraftIssue

    qs = DraftIssue.objects.filter(workspace__slug=slug, created_by=user)
    if filters.get("project_id"):
        project = resolve_project(user, slug, filters.get("project_id"))
        if project is not None:
            qs = qs.filter(project_id=project.id)
    query = (filters.get("query") or "").strip()
    if query:
        qs = qs.filter(name__icontains=query)
    qs = qs.select_related("project", "state").order_by("-created_at")

    return _page_result("drafts", page_queryset(qs, cursor, row_mapper=_draft_row))


def _list_notifications(user, slug, filters, cursor):
    from plane.db.models import Notification

    qs = Notification.objects.filter(workspace__slug=slug, receiver=user)
    query = (filters.get("query") or "").strip()
    if query:
        from django.db.models import Q

        qs = qs.filter(Q(title__icontains=query) | Q(message_html__icontains=query))
    if filters.get("read") is not None:
        qs = qs.filter(read_at__isnull=not filters["read"])
    if filters.get("archived") is not None:
        qs = qs.filter(archived_at__isnull=not filters["archived"])
    qs = qs.order_by("-created_at")

    return _page_result("notifications", page_queryset(qs, cursor, row_mapper=_notification_row))


def _list_projects(user, slug, filters, cursor):
    qs = accessible_projects(user, slug)
    query = (filters.get("query") or "").strip()
    if query:
        from django.db.models import Q

        qs = qs.filter(Q(name__icontains=query) | Q(identifier__icontains=query))
    qs = qs.order_by("-created_at")

    return _page_result("projects", page_queryset(qs, cursor, row_mapper=_project_row))


def _list_members(user, slug, filters, cursor):
    from django.db.models import Q

    qs = WorkspaceMember.objects.filter(workspace__slug=slug, is_active=True).select_related("member")
    query = (filters.get("query") or "").strip()
    if query:
        qs = qs.filter(Q(member__display_name__icontains=query) | Q(member__email__icontains=query))
    qs = qs.order_by("member__display_name")

    return _page_result("members", page_queryset(qs, cursor, row_mapper=_member_row))


def _list_exports(user, slug, filters, cursor):
    from plane.db.models import ExporterHistory

    qs = ExporterHistory.objects.filter(workspace__slug=slug, initiated_by=user)
    query = (filters.get("query") or "").strip()
    if query:
        qs = qs.filter(name__icontains=query)
    qs = qs.order_by("-created_at")

    return _page_result("exports", page_queryset(qs, cursor, row_mapper=_export_row))


def _list_webhooks(user, slug, filters, cursor):
    from plane.db.models import Webhook

    qs = Webhook.objects.filter(workspace__slug=slug)
    query = (filters.get("query") or "").strip()
    if query:
        qs = qs.filter(url__icontains=query)
    qs = qs.order_by("-created_at")

    return _page_result("webhooks", page_queryset(qs, cursor, row_mapper=_webhook_row))


def _list_vault_files(user, slug, filters, cursor):
    from plane.utils import copilot_vault

    project = resolve_project(user, slug, filters.get("project_id"))
    if project is None:
        # Search across every accessible project's vault, merged.
        projects = accessible_projects(user, slug)
        all_files = []
        for p in projects[:20]:
            listing = copilot_vault.vault_list(p, filters.get("path") or "")
            if "error" in listing:
                continue
            for f in listing.get("files", []):
                f["project_id"] = str(p.id)
                f["project"] = p.identifier
                all_files.append(f)
        query = (filters.get("query") or "").strip().lower()
        if query:
            all_files = [f for f in all_files if query in (f.get("name") or "").lower()]
        return _page_result("files", page_list(all_files, cursor))

    listing = copilot_vault.vault_list(project, filters.get("path") or "", cursor=cursor)
    if "error" in listing:
        return listing
    files = listing.get("files", []) + listing.get("folders", [])
    query = (filters.get("query") or "").strip().lower()
    if query:
        files = [f for f in files if query in (f.get("name") or "").lower()]
    # The vault listing is already paged; pass its count/truncated/cursor through
    # so a filtered page still reports the true total and how to continue.
    result = {
        "files": files,
        "count": listing.get("count", len(files)),
        "truncated": listing.get("truncated", False),
        "next_cursor": listing.get("next_cursor"),
    }
    if result["truncated"]:
        result["hint"] = listing.get("hint") or (
            "Pass `next_cursor` to page, or narrow the result with a `query` filter."
        )
    return result


def _list_templates(user, slug, filters, cursor):
    from plane.db.models import ProjectTemplate

    project = resolve_project(user, slug, filters.get("project_id"))
    qs = ProjectTemplate.objects.filter(workspace__slug=slug)
    if project is not None:
        qs = qs.filter(project_id=project.id)
    elif filters.get("project_id"):
        # A specific project was named but the user cannot reach it.
        return {"error": "Project not found or access denied"}
    query = (filters.get("query") or "").strip()
    if query:
        qs = qs.filter(name__icontains=query)
    # The UI offers only the kind that belongs to the surface (task → work
    # items, page → pages); the general list accepts the same filter.
    kind_filter = str(filters.get("kind") or "").strip().lower()
    if kind_filter in ("task", "page"):
        qs = qs.filter(kind=kind_filter)
    qs = qs.prefetch_related("sections").order_by("kind", "sort_order", "name")

    return _page_result("templates", page_queryset(qs, cursor, row_mapper=_template_row))


def _list_labels(user, slug, filters, cursor):
    from plane.db.models import Label as LabelModel

    project = resolve_project(user, slug, filters.get("project_id"))
    if project is None:
        return {"error": "A project_id is required to list labels"}
    qs = LabelModel.objects.filter(project_id=project.id)
    query = (filters.get("query") or "").strip()
    if query:
        qs = qs.filter(name__icontains=query)
    qs = qs.order_by("sort_order", "name")

    return _page_result("labels", page_queryset(qs, cursor, row_mapper=_label_row))


def _list_states(user, slug, filters, cursor):
    project = resolve_project(user, slug, filters.get("project_id"))
    if project is None:
        return {"error": "A project_id is required to list states"}
    qs = State.objects.filter(project_id=project.id)
    query = (filters.get("query") or "").strip()
    if query:
        qs = qs.filter(name__icontains=query)
    qs = qs.order_by("sequence", "name")

    return _page_result("states", page_queryset(qs, cursor, row_mapper=_state_row))


def _list_estimates(user, slug, filters, cursor):
    from plane.db.models import Estimate

    project = resolve_project(user, slug, filters.get("project_id"))
    if project is None:
        return {"error": "A project_id is required to list estimates"}
    qs = Estimate.objects.filter(project_id=project.id)
    query = (filters.get("query") or "").strip()
    if query:
        qs = qs.filter(name__icontains=query)
    qs = qs.order_by("name")

    return _page_result("estimates", page_queryset(qs, cursor, row_mapper=_estimate_row))


LIST_READERS: dict[str, Callable] = {
    "work_item": _list_work_items,
    "comment": _list_comments,
    "module": _list_modules,
    "view": _list_views,
    "cycle": _list_cycles,
    "intake_item": _list_intake_items,
    "page": _list_pages,
    "sticky": _list_stickies,
    "quick_link": _list_quick_links,
    "memory": _list_memory,
    "draft": _list_drafts,
    "notification": _list_notifications,
    "project": _list_projects,
    "member": _list_members,
    "export": _list_exports,
    "webhook": _list_webhooks,
    "vault_file": _list_vault_files,
    "template": _list_templates,
    "label": _list_labels,
    "state": _list_states,
    "estimate": _list_estimates,
}


def list_entities(user, slug: str, key: str, filters: Optional[dict] = None, cursor: Optional[str] = None) -> dict:
    spec = entity(key)
    if spec is None:
        return {"error": f"Unknown entity “{key}”. Known: {', '.join(ENTITY_KEYS)}."}
    filters = dict(filters or {})
    reader = LIST_READERS.get(spec.key)
    if reader is None:
        return {"error": f"Listing {spec.key} is not supported yet"}
    return reader(user, slug, filters, cursor)


# ---------------------------------------------------------------------------
# get(): fetch one entity by id (UUID, human identifier, or vault path).
# ---------------------------------------------------------------------------


def _get_work_item(user, slug, filters, identifier):
    project_ref = filters.get("project_id")
    issue = None
    if project_ref:
        issue = resolve_issue(user, slug, project_ref, identifier)
    if issue is None:
        # Workspace-wide resolution by UUID, still scoped to the projects the
        # caller is an active member of (never a stranger's private project).
        accessible = accessible_projects(user, slug).values_list("id", flat=True)
        try:
            issue = Issue.issue_objects.filter(workspace__slug=slug, project_id__in=accessible, pk=identifier).first()
        except Exception:
            issue = None
    if issue is None and identifier and "-" in identifier:
        prefix, _, tail = identifier.partition("-")
        for project in accessible_projects(user, slug).filter(identifier__iexact=prefix):
            issue = resolve_issue(user, slug, str(project.id), tail)
            if issue is not None:
                break
    if issue is None:
        return {"error": "Work item not found or access denied"}

    from plane.utils.copilot_text import current_result_cap, markdown_of_html, page_into

    payload = {
        "id": str(issue.id),
        "identifier": issue_identifier(issue),
        "name": issue.name,
        "state": issue.state.name if issue.state else None,
        "priority": issue.priority,
        "assignees": [_display(m.assignee) for m in issue.assignees.all()],
        "labels": [lbl.name for lbl in issue.labels.all()],
        "start_date": issue.start_date.isoformat() if issue.start_date else None,
        "target_date": issue.target_date.isoformat() if issue.target_date else None,
    }
    return page_into(
        payload,
        markdown_of_html(issue.description_html),
        "description_text",
        section=filters.get("section"),
        cursor=filters.get("cursor"),
        cap=current_result_cap(),
        html=issue.description_html,
    )


def _get_module(user, slug, filters, identifier):
    accessible = accessible_projects(user, slug).values_list("id", flat=True)
    qs = Module.objects.filter(
        workspace__slug=slug, project_id__in=accessible, archived_at__isnull=True
    ).select_related("page")
    try:
        module = qs.filter(pk=identifier).first()
    except Exception:
        module = None
    if module is None:
        module = qs.filter(name__iexact=identifier).first()
    if module is None:
        return {"error": "Module not found or access denied"}
    return _module_row(module)


def _get_cycle(user, slug, filters, identifier):
    accessible = accessible_projects(user, slug).values_list("id", flat=True)
    from django.db.models import Count
    from django.db.models import Q

    qs = Cycle.objects.filter(workspace__slug=slug, project_id__in=accessible, archived_at__isnull=True).annotate(
        total_issues=Count(
            "issue_cycle",
            filter=Q(
                issue_cycle__deleted_at__isnull=True,
                issue_cycle__issue__archived_at__isnull=True,
                issue_cycle__issue__deleted_at__isnull=True,
            ),
        ),
        completed_issues=Count(
            "issue_cycle",
            filter=Q(
                issue_cycle__deleted_at__isnull=True,
                issue_cycle__issue__archived_at__isnull=True,
                issue_cycle__issue__deleted_at__isnull=True,
                issue_cycle__issue__state__group="completed",
            ),
        ),
    )
    try:
        cycle = qs.filter(pk=identifier).first()
    except Exception:
        cycle = None
    if cycle is None:
        cycle = qs.filter(name__iexact=identifier).first()
    if cycle is None:
        return {"error": "Cycle not found or access denied"}
    return _cycle_row(cycle)


def _get_intake_item(user, slug, filters, identifier):
    from plane.db.models import IntakeIssue

    accessible = accessible_projects(user, slug).values_list("id", flat=True)
    qs = IntakeIssue.objects.filter(workspace__slug=slug, project_id__in=accessible).select_related(
        "issue", "duplicate_to"
    )
    try:
        item = qs.filter(pk=identifier).first()
    except Exception:
        item = None
    if item is None:
        # The caller may name the underlying work item instead of the intake id.
        issue = resolve_issue(user, slug, filters.get("project_id"), identifier)
        if issue is not None:
            item = qs.filter(issue_id=issue.id).order_by("-created_at").first()
    if item is None:
        return {"error": "Intake item not found or access denied"}
    return _intake_item_row(item)


# ---------------------------------------------------------------------------
# get() readers: a direct lookup by UUID, then by exact (case-insensitive) name.
# This replaces the old scan of the first list page, which hid any row past the
# first 25 (for example label/state/template #26 and beyond).
# ---------------------------------------------------------------------------


def _direct_pick(qs, ref, row_mapper, name_fields):
    """Return ``row_mapper`` of the row matching ``ref`` by pk or exact name.

    ``filter(pk=<non-uuid>)`` raises ``ValidationError`` on a UUIDField, so the
    pk branch runs only for UUID-shaped refs and stays guarded otherwise. Name
    matching is exact and case-insensitive per ``name_fields``, so a partial or
    wrong-cased name never returns the wrong row.
    """
    ref = str(ref or "").strip()
    if not ref:
        return None
    if _is_uuid(ref):
        try:
            obj = qs.filter(pk=ref).first()
        except Exception:
            obj = None
        if obj is not None:
            return row_mapper(obj)
    if not name_fields:
        return None
    from django.db.models import Q

    matcher = Q()
    for field in name_fields:
        matcher |= Q(**{f"{field}__iexact": ref})
    obj = qs.filter(matcher).first()
    return row_mapper(obj) if obj is not None else None


def _get_view(user, slug, filters, identifier):
    from plane.db.models import IssueView

    project = resolve_project(user, slug, filters.get("project_id"))
    if project is not None:
        qs = IssueView.objects.filter(project_id=project.id, deleted_at__isnull=True)
    else:
        qs = IssueView.objects.filter(
            project_id__in=accessible_projects(user, slug).values_list("id", flat=True),
            deleted_at__isnull=True,
        )
    qs = qs.order_by("-created_at")
    return _direct_pick(qs, identifier, _view_row, ("name",)) or {"error": "View not found or access denied"}


def _get_page(user, slug, filters, identifier):
    from django.db.models import Q

    from plane.db.models import Page, ProjectPage

    project = resolve_project(user, slug, filters.get("project_id"))
    if project is not None:
        page_ids = ProjectPage.objects.filter(project_id=project.id, deleted_at__isnull=True).values_list(
            "page_id", flat=True
        )
    else:
        page_ids = ProjectPage.objects.filter(
            project_id__in=accessible_projects(user, slug).values_list("id", flat=True),
            deleted_at__isnull=True,
        ).values_list("page_id", flat=True)
    qs = Page.objects.filter(workspace__slug=slug, pk__in=page_ids, archived_at__isnull=True)
    qs = qs.filter(Q(owned_by=user) | Q(access=Page.PUBLIC_ACCESS)).order_by("-updated_at")
    return _direct_pick(qs, identifier, _page_row, ("name",)) or {"error": "Page not found or access denied"}


def _get_comment(user, slug, filters, identifier):
    from plane.db.models import IssueComment

    project = resolve_project(user, slug, filters.get("project_id"))
    if project is None:
        return {"error": "A project_id is required to get a comment"}
    qs = IssueComment.objects.filter(workspace__slug=slug, project_id=project.id, deleted_at__isnull=True)
    qs = qs.select_related("actor", "issue").order_by("-created_at")
    return _direct_pick(qs, identifier, _comment_row, ()) or {"error": "Comment not found or access denied"}


def _get_sticky(user, slug, filters, identifier):
    from plane.db.models import Sticky

    qs = Sticky.objects.filter(workspace__slug=slug, owner=user).order_by("-sort_order")
    return _direct_pick(qs, identifier, _sticky_row, ("name",)) or {"error": "Sticky not found or access denied"}


def _get_quick_link(user, slug, filters, identifier):
    from plane.db.models import WorkspaceUserLink

    qs = WorkspaceUserLink.objects.filter(workspace__slug=slug, owner=user).order_by("-created_at")
    return _direct_pick(qs, identifier, _quick_link_row, ("title",)) or {
        "error": "Quick link not found or access denied"
    }


def _get_draft(user, slug, filters, identifier):
    from plane.db.models import DraftIssue

    qs = DraftIssue.objects.filter(workspace__slug=slug, created_by=user)
    if filters.get("project_id"):
        project = resolve_project(user, slug, filters.get("project_id"))
        if project is not None:
            qs = qs.filter(project_id=project.id)
    qs = qs.select_related("project", "state").order_by("-created_at")
    return _direct_pick(qs, identifier, _draft_row, ("name",)) or {"error": "Draft not found or access denied"}


def _get_memory(user, slug, filters, identifier):
    from plane.db.models import CopilotUserMemory

    qs = CopilotUserMemory.objects.filter(workspace__slug=slug, user=user).order_by("-created_at")
    return _direct_pick(qs, identifier, _memory_row, ()) or {"error": "Memory not found or access denied"}


def _get_notification(user, slug, filters, identifier):
    from plane.db.models import Notification

    qs = Notification.objects.filter(workspace__slug=slug, receiver=user).order_by("-created_at")
    return _direct_pick(qs, identifier, _notification_row, ()) or {"error": "Notification not found or access denied"}


def _get_project(user, slug, filters, identifier):
    qs = accessible_projects(user, slug).order_by("-created_at")
    return _direct_pick(qs, identifier, _project_row, ("name", "identifier")) or {
        "error": "Project not found or access denied"
    }


def _get_member(user, slug, filters, identifier):
    from plane.db.models import WorkspaceMember

    qs = WorkspaceMember.objects.filter(workspace__slug=slug, is_active=True).select_related("member")
    qs = qs.order_by("member__display_name")
    return _direct_pick(qs, identifier, _member_row, ("member__display_name", "member__email")) or {
        "error": "Member not found or access denied"
    }


def _get_export(user, slug, filters, identifier):
    from plane.db.models import ExporterHistory

    qs = ExporterHistory.objects.filter(workspace__slug=slug, initiated_by=user).order_by("-created_at")
    return _direct_pick(qs, identifier, _export_row, ("name",)) or {"error": "Export not found or access denied"}


def _get_webhook(user, slug, filters, identifier):
    from plane.db.models import Webhook

    qs = Webhook.objects.filter(workspace__slug=slug).order_by("-created_at")
    return _direct_pick(qs, identifier, _webhook_row, ("url",)) or {"error": "Webhook not found or access denied"}


def _get_template(user, slug, filters, identifier):
    from plane.db.models import ProjectTemplate

    project = resolve_project(user, slug, filters.get("project_id"))
    qs = ProjectTemplate.objects.filter(workspace__slug=slug)
    if project is not None:
        qs = qs.filter(project_id=project.id)
    elif filters.get("project_id"):
        # A specific project was named but the user cannot reach it.
        return {"error": "Project not found or access denied"}
    qs = qs.order_by("sort_order", "name")
    return _direct_pick(qs, identifier, _template_row, ("name",)) or {"error": "Template not found or access denied"}


def _get_label(user, slug, filters, identifier):
    from plane.db.models import Label as LabelModel

    project = resolve_project(user, slug, filters.get("project_id"))
    if project is None:
        return {"error": "A project_id is required to get a label"}
    qs = LabelModel.objects.filter(project_id=project.id).order_by("sort_order", "name")
    return _direct_pick(qs, identifier, _label_row, ("name",)) or {"error": "Label not found or access denied"}


def _get_state(user, slug, filters, identifier):
    project = resolve_project(user, slug, filters.get("project_id"))
    if project is None:
        return {"error": "A project_id is required to get a state"}
    qs = State.objects.filter(project_id=project.id).order_by("sequence", "name")
    return _direct_pick(qs, identifier, _state_row, ("name",)) or {"error": "State not found or access denied"}


def _get_estimate(user, slug, filters, identifier):
    from plane.db.models import Estimate

    project = resolve_project(user, slug, filters.get("project_id"))
    if project is None:
        return {"error": "A project_id is required to get an estimate"}
    qs = Estimate.objects.filter(project_id=project.id).order_by("name")
    return _direct_pick(qs, identifier, _estimate_row, ("name",)) or {"error": "Estimate not found or access denied"}


GET_READERS: dict[str, Callable] = {
    "comment": _get_comment,
    "cycle": _get_cycle,
    "view": _get_view,
    "page": _get_page,
    "sticky": _get_sticky,
    "quick_link": _get_quick_link,
    "memory": _get_memory,
    "draft": _get_draft,
    "notification": _get_notification,
    "project": _get_project,
    "member": _get_member,
    "export": _get_export,
    "webhook": _get_webhook,
    "template": _get_template,
    "label": _get_label,
    "state": _get_state,
    "estimate": _get_estimate,
    "intake_item": _get_intake_item,
}


def _get_vault_file(user, slug, filters, identifier):
    from plane.utils import copilot_vault

    project = resolve_project(user, slug, filters.get("project_id"))
    if project is None:
        return {"error": "Project not found or access denied"}
    path = identifier or filters.get("path") or ""
    info = copilot_vault.vault_file_info(project, path)
    if "error" in info and not info.get("name"):
        return info
    return {
        "name": info.get("name"),
        "path": info.get("path"),
        "type": info.get("type"),
        "size": info.get("size"),
        "description": info.get("description"),
    }


def get_entity(user, slug: str, key: str, identifier: str, filters: Optional[dict] = None) -> dict:
    spec = entity(key)
    if spec is None:
        return {"error": f"Unknown entity “{key}”. Known: {', '.join(ENTITY_KEYS)}."}
    filters = dict(filters or {})
    if not identifier:
        return {"error": f"An id is required to get a {spec.key}"}
    if spec.key == "work_item":
        return _get_work_item(user, slug, filters, identifier)
    if spec.key == "module":
        return _get_module(user, slug, filters, identifier)
    if spec.key == "vault_file":
        return _get_vault_file(user, slug, filters, identifier)
    reader = GET_READERS.get(spec.key)
    if reader is None:
        return {"error": f"Getting {spec.key} is not supported yet"}
    return reader(user, slug, filters, identifier)


# ---------------------------------------------------------------------------
# search(): Plane's global search plus local scans for entities it misses.
# ---------------------------------------------------------------------------


def search_entities(
    user, slug: str, query: str, entities: Optional[list[str]] = None, disabled: Optional[set[str]] = None
) -> dict:
    """Search across the workspace.

    Delegates to Plane's global search (``GlobalSearchEndpoint``) for the
    entities it covers, then runs a local text scan for the rest. Returns a dict
    keyed by entity result key (``work_items``, ``pages``, ``modules`` …).
    ``disabled`` are entity keys the workspace has switched off for reading;
    they are left out of the results.
    """
    query = (query or "").strip()
    if not query:
        return {"error": "A search query is required"}

    requested = [entity(e).key for e in (entities or []) if entity(e) is not None]
    if not requested:
        # Default: every searchable entity.
        requested = [e for e in ENTITY_KEYS if e != "estimate"]
    requested = [e for e in requested if e not in (disabled or set())]
    if not requested:
        return {"query": query, "results": {}}

    global_keys = {"work_item": "issue", "project": "project", "module": "module", "view": "issue_view", "page": "page"}
    results: dict = {}

    global_entities = [e for e in requested if e in global_keys]
    if global_entities:
        from plane.app.views.search.base import GlobalSearchEndpoint

        view = GlobalSearchEndpoint()
        view.request = _FakeRequest(user)
        mapper = {
            "issue": view.filter_issues,
            "project": view.filter_projects,
            "module": view.filter_modules,
            "issue_view": view.filter_views,
            "page": view.filter_pages,
        }
        for key in global_entities:
            if key == "work_item":
                # Work items go through the hybrid engine (full-text on title,
                # description and comments, plus vector when search-by-meaning is
                # on) instead of the title-only global search.
                try:
                    from plane.utils import copilot_search

                    results[key] = copilot_search.search_work_items(user, slug, query).get("results", [])
                except Exception:
                    results[key] = []
                continue
            fn = mapper[global_keys[key]]
            try:
                results[key] = list(fn(query, slug, None, True))
            except Exception:
                results[key] = []

    errors: dict = {}

    for key in requested:
        if key in global_keys:
            continue
        reader = LIST_READERS.get(key)
        if reader is None:
            continue
        # Walk every page, not just the first 25 rows, and keep a reader error
        # (e.g. "a project_id is required") visible instead of swallowing it
        # into an empty list that looks like "no matches".
        rows = []
        problem = None
        cursor = None
        for _ in range(_SEARCH_MAX_PAGES):
            try:
                outcome = reader(user, slug, {"query": query}, cursor)
            except Exception:
                problem = "search failed"
                break
            if "error" in outcome:
                problem = outcome["error"]
                break
            rows.extend(outcome.get(REGISTRY[key].result_key, []))
            cursor = outcome.get("next_cursor")
            if not cursor:
                break
        if problem:
            errors[key] = problem
        else:
            results[key] = rows

    return {"query": query, "results": results, "errors": errors}


class _FakeRequest:
    """A request stub carrying only ``.user``, which the search views read."""

    def __init__(self, user):
        self.user = user
