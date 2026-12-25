# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Readable before/after diffs for Copilot update proposals.

An approval card must show a person exactly what will change, in names they
recognise — not a raw JSON dump of UUIDs. ``preview_diff`` computes that preview
when a ``update_work_item`` / ``update_work_items`` proposal is created: for
each affected work item it walks the fields the tool can change, reads the item's
current value, resolves ids to human-readable names (state, assignees, labels,
module, cycle, parent, estimate), and emits one ``{field, before, after}`` row
per real change. The description is emitted as a plain-text pair so the card can
render a word diff.

A description revert (``restore_work_item_description``) is previewed the same
way: the live description's text against the saved version's text, plus the rows
that say where the version came from and that the current body is captured
first, so approving an overwrite is never approving an unseen change.

The shape is JSON-safe and kept small: bulk updates cap the per-item list and
carry a ``count`` so the card can show "priority: 14 items medium → high"
without shipping 14 identical rows.
"""

from __future__ import annotations

from typing import Optional


from plane.utils.copilot._helpers import _issue_identifier, _resolve_issue, _resolve_scope
from plane.utils.copilot_text import markdown_of_html

#: The proactive-agent tools whose preview is a dry run rather than a field
#: diff. Creating or changing a rule from chat shows what it would have done;
#: the trigger arguments (not a saved rule) are all the preview needs.
_RULE_TOOLS = frozenset({"create_agent_rule", "update_agent_rule"})

#: Fields each update tool can change, in the order the card should show them.
#: Maps to ``_UPDATE_FIELDS``; ``description_html`` is treated as a text diff and
#: ``estimate_point`` resolves through the estimate-point name.
_UPDATE_DIFF_FIELDS = {
    "update_work_item": (
        "priority",
        "state_id",
        "assignee_ids",
        "label_ids",
        "module_id",
        "cycle_id",
        "start_date",
        "target_date",
        "parent_id",
        "estimate_point",
        "description_html",
    ),
    "update_work_items": (
        "priority",
        "state_id",
        "assignee_ids",
        "label_ids",
        "module_id",
        "cycle_id",
        "start_date",
        "target_date",
        "parent_id",
        "estimate_point",
    ),
}

#: How many resolved items a bulk preview lists before the card summarises the
#: rest as a count.
BULK_DIFF_ITEM_CAP = 10

#: Priorities that read back to the user as themselves (already human words).
_PRIORITY = ("urgent", "high", "medium", "low", "none")


def _norm(value) -> str:
    """A stable string rendering of a scalar value; empty for ``None``/``""``."""
    if value is None:
        return ""
    if value == "":
        return ""
    return str(value)


def _member_names(project_id: str, assignee_ids) -> str:
    from plane.db.models import WorkspaceMember

    ids = [str(i) for i in (assignee_ids or []) if i not in (None, "")]
    if not ids:
        return ""
    members = WorkspaceMember.objects.filter(
        projectmember__project_id=project_id, projectmember__is_active=True, member_id__in=ids
    ).distinct()
    names = {str(m.id): (m.display_name or m.email or str(m.id)) for m in members}
    return ", ".join(names.get(i, i) for i in ids)


def _label_names(project_id: str, label_ids) -> str:
    from plane.db.models import Label

    ids = [str(i) for i in (label_ids or []) if i not in (None, "")]
    if not ids:
        return ""
    labels = Label.objects.filter(project_id=project_id, pk__in=ids, deleted_at__isnull=True)
    names = {str(label.id): label.name for label in labels}
    return ", ".join(names.get(i, i) for i in ids)


def _state_name(project_id: str, state_id) -> str:
    from plane.db.models import State

    if not state_id:
        return ""
    state = State.objects.filter(pk=state_id, project_id=project_id).first()
    return state.name if state is not None else str(state_id)


def _module_name(project_id: str, module_id) -> str:
    from plane.db.models import Module

    if not module_id:
        return ""
    module = Module.objects.filter(pk=module_id, project_id=project_id).first()
    return module.name if module is not None else str(module_id)


def _cycle_name(project_id: str, cycle_id) -> str:
    from plane.db.models import Cycle

    if not cycle_id:
        return ""
    cycle = Cycle.objects.filter(pk=cycle_id, project_id=project_id).first()
    return cycle.name if cycle is not None else str(cycle_id)


def _estimate_name(project_id: str, estimate_point) -> str:
    from plane.db.models import EstimatePoint

    if not estimate_point:
        return ""
    point = EstimatePoint.objects.filter(pk=estimate_point, estimate__project_id=project_id).first()
    return point.value if point is not None else str(estimate_point)


def _parent_identifier(user, slug: str, project_id: str, parent_id) -> str:
    from plane.db.models import Issue

    if not parent_id:
        return ""
    parent = Issue.issue_objects.filter(pk=parent_id, project_id=project_id).first()
    if parent is None:
        return str(parent_id)
    return _issue_identifier(parent)


def _issue_by_identifier(user, slug: str, project_id: str, identifier: str):
    return _resolve_issue(user, slug, project_id, identifier)


def _field_diff(issue, changed_fields: dict) -> list[dict]:
    """The per-item rows for the fields a single update actually changes."""
    from plane.db.models import CycleIssue, ModuleIssue

    rows: list[dict] = []
    project_id = str(issue.project_id)

    for field in changed_fields:
        value = changed_fields[field]
        if field == "description_html":
            # A text diff: plain text before/after so the card renders words,
            # never raw HTML.
            before = markdown_of_html(issue.description_html)
            after = markdown_of_html(value)
            rows.append({"field": "description", "before": before, "after": after, "is_text": True})
            continue
        if field == "estimate_point":
            rows.append(
                {
                    "field": "estimate",
                    "before": _estimate_name(project_id, issue.estimate_point_id),
                    "after": _estimate_name(project_id, value),
                }
            )
            continue
        if field == "priority":
            rows.append(
                {"field": "priority", "before": issue.priority if issue.priority in _PRIORITY else "", "after": value}
            )
            continue
        if field == "state_id":
            rows.append(
                {
                    "field": "state",
                    "before": _state_name(project_id, issue.state_id),
                    "after": _state_name(project_id, value),
                }
            )
            continue
        if field == "assignee_ids":
            before_ids = [str(a) for a in issue.assignees.values_list("id", flat=True)]
            rows.append(
                {
                    "field": "assignees",
                    "before": _member_names(project_id, before_ids),
                    "after": _member_names(project_id, value),
                }
            )
            continue
        if field == "label_ids":
            before_ids = [str(label_id) for label_id in issue.labels.values_list("id", flat=True)]
            rows.append(
                {
                    "field": "labels",
                    "before": _label_names(project_id, before_ids),
                    "after": _label_names(project_id, value),
                }
            )
            continue
        if field == "module_id":
            module_id = (
                ModuleIssue.objects.filter(issue=issue, deleted_at__isnull=True)
                .values_list("module_id", flat=True)
                .first()
            )
            rows.append(
                {
                    "field": "module",
                    "before": _module_name(project_id, module_id),
                    "after": _module_name(project_id, value),
                }
            )
            continue
        if field == "cycle_id":
            cycle_id = (
                CycleIssue.objects.filter(issue=issue, deleted_at__isnull=True)
                .values_list("cycle_id", flat=True)
                .first()
            )
            rows.append(
                {"field": "cycle", "before": _cycle_name(project_id, cycle_id), "after": _cycle_name(project_id, value)}
            )
            continue
        if field == "parent_id":
            rows.append(
                {
                    "field": "parent",
                    "before": _parent_identifier(None, "", project_id, issue.parent_id) if issue.parent_id else "",
                    "after": _parent_identifier(None, "", project_id, value),
                }
            )
            continue
        if field in ("start_date", "target_date"):
            rows.append(
                {
                    "field": field,
                    "before": _norm(getattr(issue, field)),
                    "after": _norm(value),
                }
            )
            continue

    # Drop rows where nothing actually changes (the model proposed the current
    # value, or an id did not resolve). Keeps the card honest about what will move.
    return [row for row in rows if row["before"] != row["after"]]


def _restore_preview(user, slug: str, args: dict) -> dict:
    """The before/after rows for a ``restore_work_item_description`` proposal.

    A revert overwrites the whole description, so this is a text diff — the live
    description against the saved version's text — rendered by the card's word
    diff exactly like an ``update_work_item`` description change. It reads the
    version the write itself would read (this item's version, decoded the same
    way), so a card never previews text the restore would not put back. Rows that
    show what else the restore touches (where the version came from, that the
    current body is saved first) ride along in the same ``items[0].fields`` list.

    An unresolvable item or version (a stale id, a version of another item, an
    HTML the validator now rejects) yields ``{}``: the card falls back to its
    plain summary rather than claiming a change that cannot happen.
    """
    from django.core.exceptions import ValidationError

    from plane.db.models import IssueDescriptionVersion
    from plane.utils.copilot.tools.work_items import _restore_payload_text

    issue = _issue_by_identifier(user, slug, args.get("project_id"), args.get("identifier", ""))
    if issue is None:
        return {}
    try:
        version = (
            IssueDescriptionVersion.objects.select_related("owned_by")
            .filter(issue_id=issue.id, pk=args.get("version_id"))
            .first()
        )
    except (ValueError, TypeError, ValidationError):
        # A malformed (non-UUID) version id is simply not a version of this item.
        return {}
    if version is None:
        return {}
    restored_text = _restore_payload_text(version)
    if restored_text is None:
        return {}

    identifier = _issue_identifier(issue)
    rows: list[dict] = [
        {
            "field": "description",
            "before": markdown_of_html(issue.description_html),
            "after": restored_text,
            "is_text": True,
        }
    ]

    saved_at = version.last_saved_at.isoformat() if version.last_saved_at else ""
    saved_by = ""
    if version.owned_by is not None:
        saved_by = version.owned_by.display_name or version.owned_by.email or ""
    if saved_at:
        rows.append({"field": "restoring from", "before": "", "after": f"version saved {saved_at}"})
    if saved_by:
        rows.append({"field": "saved by", "before": "", "after": saved_by})
    # The restore captures the body it replaces as a new version first, which is
    # why a destructive overwrite is itself reversible. Say so on the card.
    rows.append({"field": "current description", "before": "", "after": "saved as a new version first"})

    return {"tool": "restore_work_item_description", "items": [{"identifier": identifier, "fields": rows}], "count": 1}


def _changed_fields(tool: str, args: dict) -> dict:
    """The fields of ``args`` that name a change, keyed by field name."""
    fields = _UPDATE_DIFF_FIELDS[tool]
    changed: dict = {}
    for field in fields:
        value = args.get(field)
        if field == "description_html":
            # A non-empty description is a change even when it is whitespace.
            if value in (None, ""):
                continue
        elif value in (None, "", []):
            continue
        changed[field] = value
    return changed


def _rule_preview(user, slug: str, tool: str, args: dict) -> dict:
    """The dry-run preview for a rule being created or edited from chat.

    ``create_agent_rule`` carries its trigger in ``trigger_type`` /
    ``trigger_config``. ``update_agent_rule`` may only change one of them, so the
    missing half is read from the saved rule. A rule whose trigger this preview
    cannot read (a paused, deleted or foreign rule) gets no preview rather than a
    misleading one.
    """
    from plane.utils.copilot_agent_dry_run import dry_run

    trigger_type = args.get("trigger_type")
    trigger_config = args.get("trigger_config")
    project = None

    if tool == "update_agent_rule":
        from plane.utils.copilot_agent_rules import visible_rules

        rule = visible_rules(user, _workspace_or_none(slug)).filter(pk=args.get("rule_id") or "").first()
        if rule is None:
            return {}
        trigger_type = trigger_type or rule.trigger_type
        trigger_config = trigger_config if trigger_config is not None else rule.trigger_config
        project = rule.project
    elif args.get("project_id"):
        from plane.db.models import Project

        try:
            project = Project.objects.filter(pk=args["project_id"], workspace__slug=slug).first()
        except Exception:  # noqa: BLE001 - a preview must never break the proposal
            project = None

    if trigger_type not in ("schedule", "event"):
        return {}
    preview = dry_run(trigger_type, trigger_config, project=project)
    # ``count`` is what the card's "N items" badge reads generically; the
    # summary and provenance rows are what the rule card renders.
    return {"tool": tool, "count": preview.get("count", 0), "rule_preview": preview}


#: The project settings the card shows, in reading order, with how to render
#: each value. Pointer fields resolve to the row's name in the project.
_PROJECT_DIFF_FIELDS = (
    ("name", "name"),
    ("identifier", "identifier"),
    ("description", "description"),
    ("network", "network"),
    ("timezone", "timezone"),
    ("estimate_id", "estimate"),
    ("module_view", "modules"),
    ("cycle_view", "cycles"),
    ("issue_views_view", "views"),
    ("page_view", "pages"),
    ("intake_view", "intake"),
    ("is_time_tracking_enabled", "time tracking"),
    ("default_state_id", "default state"),
    ("default_assignee_id", "default assignee"),
    ("project_lead_id", "project lead"),
    ("emoji", "emoji"),
    ("icon_prop", "icon"),
)


def _user_name(user_id) -> str:
    from plane.db.models import User

    if not user_id:
        return ""
    user = User.objects.filter(pk=user_id).first()
    if user is None:
        return str(user_id)
    return user.display_name or user.email or str(user_id)


def _project_value(project, field: str, value) -> str:
    """A project setting rendered as the person sees it on the settings screen."""
    from plane.db.models import Estimate, State

    if value in (None, ""):
        return ""
    if field == "network":
        return {0: "secret", 2: "public"}.get(value, str(value))
    if field in (
        "module_view",
        "cycle_view",
        "issue_views_view",
        "page_view",
        "intake_view",
        "is_time_tracking_enabled",
    ):
        return "on" if value else "off"
    if field == "default_state_id":
        state = State.objects.filter(pk=value).first()
        return state.name if state is not None else str(value)
    if field == "estimate_id":
        if value in ("none", "__none__", 0):
            return ""
        estimate = Estimate.objects.filter(pk=value).first()
        return estimate.name if estimate is not None else str(value)
    if field in ("default_assignee_id", "project_lead_id"):
        return _user_name(value)
    if field == "emoji":
        return str(value)
    if field == "icon_prop":
        if isinstance(value, dict):
            return str(value.get("name") or value.get("id") or "icon")
        return str(value)
    if field == "description":
        return str(value)
    return str(value)


def _project_preview(user, slug: str, args: dict) -> dict:
    """The before/after rows for an ``update_project`` proposal.

    Only fields the tool can change and that actually differ are listed, so the
    card never claims a change that will not happen. An identifier change also
    gets a row naming how many work items it renumbers, because that is the
    consequence a person approving it most needs to see.
    """
    from plane.db.models import Issue
    from plane.utils.copilot._helpers import _resolve_project

    # ``project_id`` may be the identifier ("OWNIT"), not a UUID: ``filter(pk=…)``
    # hits a UUIDField and raises ``ValidationError`` on a raw identifier, which
    # ``create_proposal`` does not catch. Resolve it the way the write path does.
    project = _resolve_project(user, slug, args.get("project_id"))
    if project is None:
        return {}

    rows: list[dict] = []
    for field, label in _PROJECT_DIFF_FIELDS:
        if field not in args:
            continue
        before_value = getattr(project, field)
        after_value = args.get(field)
        if field == "identifier":
            after_value = str(after_value).strip().upper()
        before = _project_value(project, field, before_value)
        after = _project_value(project, field, after_value)
        if before == after:
            continue
        rows.append({"field": label, "before": before, "after": after})

    if any(row["field"] == "identifier" for row in rows):
        renamed = Issue.objects.filter(project_id=project.id).count()
        rows.append(
            {
                "field": "work item identifiers",
                "before": f"{project.identifier}-<number>",
                "after": f"{str(args.get('identifier')).strip().upper()}-<number>",
            }
        )
        rows.append(
            {
                "field": "work items renumbered",
                "before": "",
                "after": str(renamed),
            }
        )
    if not rows:
        return {}
    return {"tool": "update_project", "items": [{"identifier": project.name, "fields": rows}], "count": 1}


def _move_preview(user, slug: str, args: dict) -> dict:
    """The old → new identifier row for every item a cross-project move touches.

    Exactly what the move would do, computed by the move's own planner: each row
    shows the identifier now and after the move, and the links that cannot carry
    across (assignees who are not members of the target, labels/cycle/module the
    target does not have, a parent that stays behind).
    """
    from plane.utils.copilot import transfer

    source = _project_for(args.get("project_id"), slug)
    from plane.utils.copilot._helpers import _resolve_project

    target = _resolve_project(user, slug, args.get("target_project_id") or "")
    if source is None or target is None:
        return {}
    resolved = transfer.resolve_targets(user, slug, source, args)
    if resolved is None or not resolved["entries"]:
        return {}
    rows = transfer.preview(source, target, resolved["entries"])
    items = [
        {
            "identifier": row["from"],
            "fields": [
                {"field": "identifier", "before": row["from"], "after": row["to"]},
                *([{"field": "dropped", "before": "", "after": "; ".join(row["warnings"])}] if row["warnings"] else []),
            ],
        }
        for row in rows
    ]
    return {"tool": "move_work_items_to_project", "items": items, "count": len(rows)}


def _project_for(ref, slug: str):
    from plane.db.models import Project

    if not ref:
        return None
    project = Project.objects.filter(pk=ref, workspace__slug=slug).first() if str(ref) else None
    return project or Project.objects.filter(identifier__iexact=str(ref), workspace__slug=slug).first()


def _workspace_or_none(slug: str):
    from plane.db.models import Workspace

    return Workspace.objects.filter(slug=slug).first()


#: The template tools whose card shows what a document's description becomes.
_TEMPLATE_TOOLS = frozenset(
    {
        "apply_template",
        "apply_template_to_many",
        "create_document_from_template",
        "fill_empty_sections",
        "convert_to_template",
        "convert_to_template_to_many",
        "regenerate_template_section",
        "edit_template_card",
        "edit_template_row",
    }
)


def _bulk_template_preview(user, slug: str, tool: str, args: dict) -> dict:
    """The card for one template across many documents: one row per document.

    Each row is ``before → after`` of that document's description in plain text,
    named by its identifier (or name, for a page), so the single card lists
    exactly which items it touches and what each becomes. ``count`` is the real
    number of documents (a scope collapses past ``BULK_DIFF_ITEM_CAP``), and
    ``template`` / ``sections`` / ``filled_from`` say what is written and, when
    ``fill`` is set, which source it is generated from.
    """
    from plane.db.models import Project
    from plane.utils import copilot_template
    from plane.utils.copilot._helpers import _issue_identifier, _resolve_project

    project = _resolve_project(user, slug, args.get("project_id"))
    if project is None:
        try:
            project = Project.objects.filter(pk=args.get("project_id"), workspace__slug=slug).first()
        except Exception:  # noqa: BLE001 - a preview must never break the proposal
            project = None
    if project is None:
        return {}

    target_kind = copilot_template.normalize_target_kind(args.get("target_kind"))
    template = copilot_template.resolve_for_target(
        project, args.get("template_id") or args.get("template"), target_kind
    )
    payload: dict = {"tool": tool, "items": [], "count": 0}
    if not isinstance(template, str):
        headings = [section.heading for section in template.sections.all()]
        payload["template"] = template.name
        payload["template_kind"] = template.kind
        payload["sections"] = headings

    # The plan carries every ref (``targets``), so the count is right even for a
    # scope the card only shows a slice of.
    refs = args.get("targets")
    if not isinstance(refs, list) or args.get("scope"):
        try:
            refs, error = copilot_template.bulk_target_refs(user, slug, project, args)
        except Exception:  # noqa: BLE001 - a preview must never break the proposal
            refs, error = [], ""
        if error:
            # The validator already tells the model why; the card only needs how
            # many documents it is for, and the tool's own arguments say which.
            payload["count"] = len(args.get("identifiers") or [])
            return payload
    refs = list(refs or [])
    payload["count"] = len(refs)
    if isinstance(template, str):
        return payload

    mode = str(args.get("mode") or "append")
    headings = payload["sections"] or []
    rows = []
    for ref in refs[:BULK_DIFF_ITEM_CAP]:
        target = copilot_template.existing_target(project, target_kind, ref, user=user, slug=slug)
        if target is None:
            rows.append({"identifier": str(ref), "fields": [{"field": "document", "before": "", "after": "not found"}]})
            continue
        before_html = getattr(target, "description_html", "") or ""
        before = markdown_of_html(before_html)
        after = "\n".join(headings)
        if mode != "replace" and before:
            after = f"{before}\n\n{after}"
        rows.append(
            {
                "identifier": (
                    _issue_identifier(target) if target_kind != "page" else getattr(target, "name", str(ref))
                ),
                "fields": [{"field": "description", "before": before, "after": after, "is_text": True}],
            }
        )
    payload["items"] = rows
    if args.get("fill"):
        payload["filled_from"] = args.get("vault_path") or args.get("attachment_id") or "the pasted document"
    return payload


def _template_preview(user, slug: str, tool: str, args: dict) -> dict:
    """A description preview for a template write: sections, and before/after text.

    ``sections`` names what is written (the template's headings for an apply, or
    the one section being regenerated/edited); ``before`` and ``after`` are the
    target's plain-text description now and as it would read afterwards. A write
    that creates a document shows only ``after`` — there is no before.
    ``replaces_content`` is set when the write would drop existing text (a
    Replace on a non-empty description), so the card can say so in words.
    """
    from plane.db.models import Project
    from plane.utils import copilot_template

    project_id = str(args.get("project_id") or "")
    if not project_id:
        return {}
    try:
        project = Project.objects.filter(pk=project_id, workspace__slug=slug).first()
    except Exception:  # noqa: BLE001 - a preview must never break the proposal
        return {}
    if project is None:
        return {}

    payload = {"tool": tool, "sections": [], "count": 0}
    if tool in ("regenerate_template_section", "edit_template_card", "edit_template_row"):
        try:
            run = copilot_template._generation(project, args.get("generation_id") or "")
        except Exception:  # noqa: BLE001 - a preview must never break the proposal
            run = ""
        if isinstance(run, str):
            return payload
        row = run.section_runs.filter(key=args.get("section_key") or "").first()
        payload["sections"] = [row.heading] if row is not None else []
        payload["count"] = 1 if row is not None else 0
        target_kind = run.target_kind
        target_id = run.target_issue_id or run.target_page_id
        before_html = copilot_template.current_description(target_kind, target_id)
        payload["before"] = markdown_of_html(before_html)
        # The section-level writes change one part of the description; showing
        # the current text as the "after" would be a lie, so it is left out.
        payload["changes_one_section"] = bool(payload["sections"])
        return payload

    target_kind = copilot_template.normalize_target_kind(args.get("target_kind"))
    template = copilot_template.resolve_for_target(
        project, args.get("template_id") or args.get("template"), target_kind
    )
    if isinstance(template, str):
        payload["error"] = template
        return payload
    headings = [section.heading for section in template.sections.all()]
    ref = args.get("target_id") or args.get("identifier")
    existing = copilot_template.existing_target(project, target_kind, ref, user=user, slug=slug) if ref else None
    payload["template"] = template.name
    payload["template_kind"] = template.kind
    payload["sections"] = list(headings)
    payload["count"] = len(headings)
    if existing is not None:
        before_html = getattr(existing, "description_html", "") or ""
        payload["identifier"] = getattr(existing, "name", "")
        payload["before"] = markdown_of_html(before_html)
        mode = str(args.get("mode") or "append")
        adding_text = f"{payload['before']}\n\n" + "\n".join(headings)
        payload["after"] = adding_text.strip()
        if mode == "replace" and copilot_template.has_content(before_html):
            payload["replaces_content"] = True
    else:
        payload["after"] = "\n".join(headings)
        payload["is_new"] = True
    return payload


def _conversion_preview(user, slug: str, args: dict, conversion_plan: Optional[dict] = None) -> dict:
    """The card for ``convert_to_template``: template, outcomes, before/after.

    Read from the plan (``args["conversion"]``/``args["generated"]``) when the
    proposal kept one, so a card is a lookup and never pays for a model call a
    second time. ``replaces_content`` is true only when every section landed and
    nothing Markdown cannot carry would be lost; otherwise the card says the old
    text is kept under "Previous description".
    """
    from plane.db.models import Project
    from plane.utils import copilot_template
    from plane.utils.copilot._helpers import _resolve_project

    conversion_project = _resolve_project(user, slug, args.get("project_id"))
    if conversion_project is None:
        try:
            conversion_project = Project.objects.filter(pk=args.get("project_id"), workspace__slug=slug).first()
        except Exception:  # noqa: BLE001 - a preview must never break the proposal
            return {}
    if conversion_project is None:
        return {}
    # The plan itself is kept on ``arguments["generated"]``, and the proposal
    # stores those arguments — so the card must never carry it (the card's
    # technical details would embed the whole generation, and the write would
    # tape a second plan into itself). The caller that just generated passes it
    # back explicitly instead.
    card_args = {key: value for key, value in args.items() if key != "generated"}
    try:
        return copilot_template.conversion_preview(
            user, slug, conversion_project, card_args, conversion_plan or card_args.get("conversion")
        )
    except Exception:  # noqa: BLE001 - a preview must never break the proposal
        return {"tool": "convert_to_template", "items": [], "count": 0, "sections": []}


def _many_conversion_preview(user, slug: str, args: dict, conversion_plan: Optional[dict] = None) -> dict:
    """The card for ``convert_to_template_to_many``: one row per document.

    ``items`` holds one row per document with its own before/after text and its
    own outcome (filled / partial / failed sections, and whether its old text is
    kept under "Previous description"); ``count`` is the real number of
    documents. Read from the plan and the generation kept on the proposal
    (``args["plan"]`` / ``args["items"]``), so a card is a lookup and never pays
    for the model a second time. Those two keys never reach the card's
    technical details (they are the whole generation, per document).
    """
    from plane.db.models import Project
    from plane.utils import copilot_template
    from plane.utils.copilot._helpers import _resolve_project

    conversion_project = _resolve_project(user, slug, args.get("project_id"))
    if conversion_project is None:
        try:
            conversion_project = Project.objects.filter(pk=args.get("project_id"), workspace__slug=slug).first()
        except Exception:  # noqa: BLE001 - a preview must never break the proposal
            return {}
    if conversion_project is None:
        return {}
    # ``plan`` and ``items`` are the proposal's own keys (the generation), and are
    # never removed here: the card is built from them.
    card_args = {key: value for key, value in args.items() if key != "generated"}
    if conversion_plan is not None:
        card_args["plan"] = conversion_plan
    try:
        return copilot_template._many_plan_card(user, slug, conversion_project, card_args)
    except Exception:  # noqa: BLE001 - a preview must never break the proposal
        return {"tool": "convert_to_template_to_many", "items": [], "count": 0, "sections": []}


def _template_admin_preview(user, slug: str, tool: str, args: dict) -> dict:
    """Before/after rows for a template or section write.

    The card shows the template's fields that really change (or, for a create,
    the new name), and for a section write the field-by-field difference. A
    reorder shows each section's position before and after, because position is
    the meaning a reorder changes. A delete shows what goes: its section
    headings and how many generated documents link to it.
    """
    from plane.utils import copilot_template_admin as admin

    ref = args.get("project_id") or ""
    if not ref:
        return {}
    project = _project_for(ref, slug)
    if project is None:
        return {}

    payload = {"tool": tool, "count": 0}
    template_ref = args.get("template_id") or args.get("template")

    if tool == "create_template":
        fields = []
        for field, label in _TEMPLATE_LABELS:
            if args.get(field) is None:
                continue
            fields.append({"field": label, "before": "", "after": admin._template_value(field, args.get(field))})
        sections = args.get("sections") or []
        headings = [str(section.get("heading") or "") for section in sections if isinstance(section, dict)]
        payload.update(
            {
                "items": [{"identifier": str(args.get("name") or ""), "fields": fields}],
                "count": 1,
                "kind": admin.normalize_kind(args.get("kind")) or "task",
                "sections": headings,
            }
        )
        return payload

    template = admin.resolve_template_ref(project, template_ref) if template_ref else None
    if template is None:
        return payload
    name = template.name

    if tool in ("update_template", "duplicate_template"):
        if tool == "duplicate_template":
            payload.update(
                {
                    "items": [
                        {
                            "identifier": f"{name} → {args.get('name') or f'{name} (copy)'}",
                            "fields": [
                                {
                                    "field": "sections copied",
                                    "before": "",
                                    "after": str(len(list(admin.live_sections(template)))),
                                }
                            ],
                        }
                    ],
                    "count": 1,
                }
            )
            return payload
        _fields, _error, changes = admin.validate_template_write(project, args, template=template)
        rows = [
            {
                "field": _TEMPLATE_FIELD_LABELS.get(change["field"], change["field"]),
                "before": change["before"],
                "after": change["after"],
            }
            for change in changes
        ]
        if not rows:
            return {}
        payload.update({"items": [{"identifier": name, "fields": rows}], "count": 1})
        return payload

    if tool == "delete_template":
        payload.update(
            {
                "items": [{"identifier": name, "fields": [{"field": "deleted", "before": "live", "after": "removed"}]}],
                "count": 1,
                "sections": [section.heading for section in admin.live_sections(template)],
                "generations": admin._generation_count(template),
            }
        )
        return payload

    if tool == "reorder_template_sections":
        positions = {str(section.id): index + 1 for index, section in enumerate(admin.live_sections(template))}
        rows = []
        for index, ref in enumerate(args.get("order") or []):
            section = admin._resolve_section(template, ref)
            if section is None:
                continue
            rows.append(
                {
                    "field": section.heading,
                    "before": str(positions.get(str(section.id), "")),
                    "after": str(index + 1),
                }
            )
        if not rows:
            return {}
        payload.update({"items": [{"identifier": name, "fields": rows}], "count": 1})
        return payload

    section_ref = args.get("section_id") or args.get("section") or args.get("section_key")
    keys = {item.key for item in admin.live_sections(template) if item.key}
    if tool == "add_template_section":
        _fields, _problems = admin.validate_section(args, section_keys=keys, creating=True)
        rows = [
            {
                "field": _SECTION_FIELD_LABELS.get(field, field),
                "before": "",
                "after": change["after"],
            }
            for field in _fields
            for change in admin._section_changes(_blank_section(), {field: _fields[field]})
        ]
        payload.update(
            {
                "items": [{"identifier": str(args.get("heading") or ""), "fields": rows}],
                "count": 1,
                "template": name,
            }
        )
        return payload

    section = admin._resolve_section(template, section_ref) if section_ref else None
    if section is None:
        return payload
    if tool == "delete_template_section":
        payload.update(
            {
                "items": [
                    {
                        "identifier": f"{name} · {section.heading}",
                        "fields": [{"field": "deleted", "before": "live", "after": "removed"}],
                    }
                ],
                "count": 1,
                "sections": [section.heading],
            }
        )
        return payload

    _fields, _problems = admin.validate_section(args, section_keys=keys, creating=False)
    changes = admin._section_changes(section, _fields)
    if not changes:
        return {}
    rows = [
        {
            "field": _SECTION_FIELD_LABELS.get(change["field"], change["field"]),
            "before": change["before"],
            "after": change["after"],
        }
        for change in changes
    ]
    payload.update(
        {"items": [{"identifier": f"{name} · {section.heading}", "fields": rows}], "count": 1, "template": name}
    )
    return payload


def _blank_section():
    """A stand-in section with no values, so a create's diff renders every field as new."""

    class _Blank:
        def __getattr__(self, name):
            return None

    return _Blank()


#: Template fields as the card names them.
_TEMPLATE_LABELS = (
    ("name", "name"),
    ("kind", "kind"),
    ("description", "description"),
    ("rules", "rules"),
    ("is_default", "default"),
    ("icon", "icon"),
    ("sort_order", "sort order"),
)
_TEMPLATE_FIELD_LABELS = dict(_TEMPLATE_LABELS)

#: Section fields as the card names them.
_SECTION_LABELS = (
    ("heading", "heading"),
    ("key", "key"),
    ("prompt", "prompt"),
    ("placeholder", "placeholder"),
    ("blocks", "blocks"),
    ("source", "source"),
    ("collector", "collector"),
    ("rules", "rules"),
)
_SECTION_FIELD_LABELS = dict(_SECTION_LABELS)

#: The template-authoring tools and the preview each one needs.
_TEMPLATE_ADMIN_TOOLS = frozenset(
    {
        "create_template",
        "update_template",
        "delete_template",
        "duplicate_template",
        "add_template_section",
        "update_template_section",
        "delete_template_section",
        "reorder_template_sections",
    }
)


def preview_diff(user, slug: str, tool: str, args: dict, conversion_plan: Optional[dict] = None) -> dict:
    """Compute a readable before/after preview for an update proposal.

    Returns ``{}`` for tools this module does not cover (the card then falls back
    to its existing plain summary). For covered tools it returns
    ``{"tool", "items", "count"}`` where ``items`` is a list of
    ``{identifier, fields}`` rows ordered by the field order above, and ``count``
    is the total number of affected items (which for a bulk scope may exceed
    ``len(items)``; the card collapses past ``BULK_DIFF_ITEM_CAP``).

    A rule being created or edited from chat gets its own preview: the dry run
    ("this would have fired 4 times last week") computed from the trigger alone,
    before the rule exists. See :mod:`plane.utils.copilot_agent_dry_run`.

    A template write gets a description preview (see :func:`_template_preview`):
    which sections are written, how many, and the plain-text before/after, so a
    card never hides what a section write does to a description.

    A description revert gets the same text diff as an update (see
    :func:`_restore_preview`), so the body now and the body coming back are both
    on the card before anyone approves the overwrite.
    """
    if tool in _RULE_TOOLS:
        return _rule_preview(user, slug, tool, args)

    if tool in _TEMPLATE_ADMIN_TOOLS:
        return _template_admin_preview(user, slug, tool, args)

    if tool == "apply_template_to_many":
        return _bulk_template_preview(user, slug, tool, args)

    if tool == "convert_to_template":
        return _conversion_preview(user, slug, args, conversion_plan)

    if tool == "convert_to_template_to_many":
        return _many_conversion_preview(user, slug, args, conversion_plan)

    if tool in _TEMPLATE_TOOLS:
        return _template_preview(user, slug, tool, args)

    if tool == "update_project":
        return _project_preview(user, slug, args)

    if tool == "move_work_items_to_project":
        return _move_preview(user, slug, args)

    if tool == "restore_work_item_description":
        return _restore_preview(user, slug, args)

    if tool not in _UPDATE_DIFF_FIELDS:
        return {}

    from plane.db.models import Issue
    from plane.utils.copilot._helpers import _resolve_project

    # The model hands us the project's identifier ("OWNIT") as often as its
    # UUID. ``Issue.issue_objects.filter(project_id=…)`` hits a UUIDField, so a
    # raw identifier raises ValidationError and kills the whole turn. Resolve it
    # the way the write path does, and use the UUID from here on.
    project = _resolve_project(user, slug, args.get("project_id"))
    if project is None:
        return {}
    project_id = str(project.id)

    changed = _changed_fields(tool, args)
    if not changed:
        return {}

    # Resolve the affected items: a single identifier, explicit identifiers, or
    # a scope. Mirrors the tool's own target resolution so the preview never
    # names items the write would not touch.
    issue_ids: list[str] = []
    if tool == "update_work_item":
        issue = _issue_by_identifier(user, slug, project_id, args.get("identifier", ""))
        if issue is not None:
            issue_ids = [str(issue.id)]
    else:
        identifiers = [str(i) for i in (args.get("identifiers") or []) if i not in (None, "")]
        if args.get("scope"):
            resolved = _resolve_scope(user, slug, project_id, args.get("scope"))
            if resolved is not None:
                issue_ids = list(resolved["ids"])
            else:
                return {}
        else:
            issue_ids = identifiers

    if not issue_ids:
        return {}

    items: list[dict] = []
    for issue_id in issue_ids[:BULK_DIFF_ITEM_CAP]:
        issue = Issue.issue_objects.filter(pk=issue_id, project_id=project_id).first()
        if issue is None:
            continue
        rows = _field_diff(issue, changed)
        if rows:
            items.append({"identifier": _issue_identifier(issue), "fields": rows})

    return {"tool": tool, "items": items, "count": len(issue_ids)}
