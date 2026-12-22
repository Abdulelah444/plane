# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Moving work items between projects.

Plane has no route that changes a work item's project: the app only transfers
items cycle → cycle. The Copilot builds the capability at the model level here,
and the ``move_work_items_to_project`` tool is a thin layer over this module so
the approval card's preview, the move itself and the undo all apply exactly the
same rules.

A move is one atomic unit: the item is reassigned to the target project,
renumbered with the target's next sequence (so ``PROJ-12`` becomes ``NEWP-5``),
re-homed into the target's default workflow state, and every project-scoped
reference is resolved against the target:

* **Kept** — anything the target also has: assignees that are active members of
  the target, labels with the same (case-insensitive) name, the cycle or module
  with the same name. Labels and links are re-pointed at the target's rows.
* **Dropped with a warning** — anything the target does not have: an assignee
  who is not a target member, a label/cycle/module tag here and not there, the
  parent item (it belongs to the source project), an estimate point (each
  project has its own scales). This mirrors what the app does when a reference
  cannot be carried across (``delete_state`` moves items and drops what it
  cannot keep) and keeps the item readable in its new project instead of
  refusing the whole move.

Nothing else about the item changes: its name, description, priority, dates,
comments, relations, history and links all stay with it. The undo reverses the
move from the snapshot taken before it — same project, same sequence (and so
the same identifier), same state, and the assignee/label/cycle/module/parent
links restored exactly.
"""

from __future__ import annotations

from typing import Optional

from django.db import transaction
from django.db.models import Max

from plane.db.models import (
    Cycle,
    CycleIssue,
    Issue,
    IssueAssignee,
    IssueLabel,
    IssueSequence,
    Label,
    Module,
    ModuleIssue,
    ProjectMember,
    State,
)
from plane.utils.copilot._helpers import _issue_identifier, _resolve_scope_in_project


class MoveError(Exception):
    """A move that cannot be performed; the message is shown to the model."""


# ---------------------------------------------------------------------------
# Reading the links of an item.
# ---------------------------------------------------------------------------


def assignee_ids(issue) -> list[str]:
    return [
        str(pk)
        for pk in IssueAssignee.objects.filter(issue=issue, deleted_at__isnull=True).values_list(
            "assignee_id", flat=True
        )
    ]


def label_names(issue) -> list[str]:
    return list(
        IssueLabel.objects.filter(issue=issue, deleted_at__isnull=True)
        .select_related("label")
        .values_list("label__name", flat=True)
    )


def cycle_name(issue) -> Optional[str]:
    return (
        CycleIssue.objects.filter(issue=issue, deleted_at__isnull=True)
        .select_related("cycle")
        .values_list("cycle__name", flat=True)
        .first()
    )


def module_name(issue) -> Optional[str]:
    return (
        ModuleIssue.objects.filter(issue=issue, deleted_at__isnull=True)
        .select_related("module")
        .values_list("module__name", flat=True)
        .first()
    )


def _same_name(model, project, name: Optional[str]):
    """A row of ``model`` in ``project`` with the same name, or ``None``."""
    if not name:
        return None
    return model.objects.filter(project=project, name__iexact=name, deleted_at__isnull=True).first()


def _active_member_ids(project) -> set[str]:
    return set(
        str(mid)
        for mid in ProjectMember.objects.filter(project=project, is_active=True).values_list("member_id", flat=True)
    )


def next_sequences(project, count: int) -> list[int]:
    """The next ``count`` sequence numbers ``project`` would hand out.

    The project's sequence is the largest ``IssueSequence`` it has ever issued —
    exactly what ``Issue.save`` computes for a new item — so a moved item never
    collides with an existing one, including one that was deleted in the target.
    """
    largest = IssueSequence.objects.filter(project=project).aggregate(largest=Max("sequence"))["largest"]
    start = (largest or 0) + 1
    return list(range(start, start + max(count, 0)))


# ---------------------------------------------------------------------------
# The card: what each move would do.
# ---------------------------------------------------------------------------


def _plan_row(issue, target, planned_sequence: int, member_ids: set[str]) -> dict:
    """One ``old → new`` card row with what carries over and what is dropped."""
    old_identifier = _issue_identifier(issue)
    new_identifier = f"{target.identifier}-{planned_sequence}"
    assignees = assignee_ids(issue)
    kept_assignees = [assignee for assignee in assignees if assignee in member_ids]
    dropped_assignees = [assignee for assignee in assignees if assignee not in member_ids]
    names = label_names(issue)
    kept_labels = [name for name in names if _same_name(Label, target, name) is not None]
    dropped_labels = [name for name in names if name not in kept_labels]
    cycle = cycle_name(issue)
    module = module_name(issue)
    keeps_cycle = cycle is None or _same_name(Cycle, target, cycle) is not None
    keeps_module = module is None or _same_name(Module, target, module) is not None

    warnings: list[str] = []
    if dropped_assignees:
        warnings.append(f"{len(dropped_assignees)} assignee(s) not in {target.identifier} will be removed")
    if dropped_labels:
        warnings.append(f"{len(dropped_labels)} label(s) not in {target.identifier} will be removed")
    if not keeps_cycle:
        warnings.append(f"the cycle “{cycle}” does not exist in {target.identifier}; the item leaves it")
    if not keeps_module:
        warnings.append(f"the module “{module}” does not exist in {target.identifier}; the item leaves it")
    if issue.parent_id:
        warnings.append("the parent work item stays in the source project; the item becomes a top-level item")
    if issue.estimate_point_id:
        warnings.append(f"its estimate is cleared ({target.identifier} has its own estimate scales)")

    return {
        "id": str(issue.id),
        "name": issue.name,
        "from": old_identifier,
        "to": new_identifier,
        "cycle": cycle,
        "module": module,
        "kept_labels": kept_labels,
        "dropped_labels": dropped_labels,
        "kept_assignees": kept_assignees,
        "dropped_assignees": dropped_assignees,
        "warnings": warnings,
    }


def preview(source, target, entries: list[dict]) -> list[dict]:
    """The card rows for a resolved move, numbering the items in order."""
    member_ids = _active_member_ids(target)
    sequences = next_sequences(target, len(entries))
    rows: list[dict] = []
    for entry, sequence in zip(entries, sequences):
        issue = Issue.issue_objects.filter(pk=entry["id"], project_id=source.id).first()
        if issue is not None:
            rows.append(_plan_row(issue, target, sequence, member_ids))
    return rows


# ---------------------------------------------------------------------------
# Scope resolution.
# ---------------------------------------------------------------------------


def _find_issue(source, ref: str):
    """An active item of ``source`` by UUID, ``IDENT-12`` or bare sequence."""
    ref = str(ref or "").strip()
    if not ref:
        return None
    queryset = Issue.issue_objects.filter(project=source)
    try:
        issue = queryset.filter(pk=ref).first()
        if issue is not None:
            return issue
    except Exception:  # noqa: BLE001 - a non-UUID reference falls through
        pass
    prefix = source.identifier
    if prefix and ref.upper().startswith(f"{prefix.upper()}-"):
        ref = ref[len(prefix) + 1 :]
    try:
        sequence = int(ref)
    except (TypeError, ValueError):
        return None
    return queryset.filter(sequence_id=sequence).first()


def resolve_targets(user, slug: str, source, args: dict) -> Optional[dict]:
    """The source project's items a move targets, or ``None`` if a scope does not resolve.

    Explicit ``identifiers`` are resolved item by item against the source
    project; a ``scope`` (a saved view or filters) is resolved by the same
    engine the other bulk tools use, scoped to the source project.
    """
    seen: set[str] = set()
    entries: list[dict] = []
    for raw in args.get("identifiers") or []:
        issue = _find_issue(source, str(raw or ""))
        if issue is None or str(issue.id) in seen:
            continue
        seen.add(str(issue.id))
        entries.append({"id": str(issue.id), "identifier": _issue_identifier(issue), "name": issue.name})
    if args.get("scope"):
        resolved = _resolve_scope_in_project(user, slug, source, args.get("scope"))
        if resolved is None:
            return None
        for entry in resolved["entries"]:
            if entry["id"] in seen:
                continue
            seen.add(entry["id"])
            entries.append(entry)
    return {"ids": [entry["id"] for entry in entries], "entries": entries, "count": len(entries)}


# ---------------------------------------------------------------------------
# The move.
# ---------------------------------------------------------------------------


def move_issues(source, target, issue_ids: list[str]) -> dict:
    """Move ``issue_ids`` from ``source`` into ``target``, all-or-nothing.

    Returns ``{"moved": [{id, from, to}], "dropped": {...}}``. Everything happens
    in one transaction: the first failure rolls the whole batch back.
    """
    if source.id == target.id:
        raise MoveError("The source and target projects are the same")
    if not issue_ids:
        raise MoveError("No work items were given to move")
    default_state = (
        State.objects.filter(project=target, default=True, is_triage=False, deleted_at__isnull=True).first()
        or State.objects.filter(project=target, is_triage=False, deleted_at__isnull=True).order_by("sequence").first()
    )
    if default_state is None:
        raise MoveError(f"The target project {target.identifier} has no workflow state to move work items into")

    member_ids = _active_member_ids(target)
    sequences = next_sequences(target, len(issue_ids))
    moved: list[dict] = []
    dropped: dict[str, list] = {"assignees": [], "labels": [], "cycles": [], "modules": [], "parents": []}

    try:
        with transaction.atomic():
            for issue_id, sequence in zip(issue_ids, sequences):
                # ``of=("self",)`` locks only the item's own row: ``issue_objects``
                # joins state and project, and PostgreSQL cannot lock the
                # nullable side of an outer join.
                issue = (
                    Issue.issue_objects.select_for_update(of=("self",))
                    .filter(pk=issue_id, project_id=source.id)
                    .first()
                )
                if issue is None:
                    raise MoveError(f"{issue_id} is no longer in {source.identifier}")
                old_identifier = _issue_identifier(issue)

                assignees = assignee_ids(issue)
                kept_assignees = [assignee for assignee in assignees if assignee in member_ids]
                for assignee in assignees:
                    if assignee not in member_ids:
                        dropped["assignees"].append({"issue": old_identifier, "assignee": assignee})
                IssueAssignee.objects.filter(issue=issue).delete()

                kept_labels = []
                for label in Label.objects.filter(label_issue__issue=issue, label_issue__deleted_at__isnull=True):
                    match = _same_name(Label, target, label.name)
                    if match is None:
                        dropped["labels"].append({"issue": old_identifier, "label": label.name})
                    else:
                        kept_labels.append(match)
                IssueLabel.objects.filter(issue=issue).delete()

                cycle = Cycle.objects.filter(issue_cycle__issue=issue, issue_cycle__deleted_at__isnull=True).first()
                new_cycle = _same_name(Cycle, target, cycle.name) if cycle is not None else None
                if cycle is not None and new_cycle is None:
                    dropped["cycles"].append({"issue": old_identifier, "cycle": cycle.name})
                CycleIssue.objects.filter(issue=issue).delete()

                module = Module.objects.filter(issue_module__issue=issue, issue_module__deleted_at__isnull=True).first()
                new_module = _same_name(Module, target, module.name) if module is not None else None
                if module is not None and new_module is None:
                    dropped["modules"].append({"issue": old_identifier, "module": module.name})
                ModuleIssue.objects.filter(issue=issue).delete()

                if issue.parent_id:
                    dropped["parents"].append({"issue": old_identifier, "parent": str(issue.parent_id)})

                issue.project = target
                issue.workspace_id = target.workspace_id
                issue.state = default_state
                issue.sequence_id = sequence
                issue.parent_id = None
                issue.estimate_point_id = None
                issue.save()
                IssueSequence.objects.create(
                    issue=issue, sequence=sequence, project=target, workspace_id=target.workspace_id
                )

                if kept_assignees:
                    IssueAssignee.objects.bulk_create(
                        [
                            IssueAssignee(
                                assignee_id=assignee,
                                issue=issue,
                                project_id=target.id,
                                workspace_id=target.workspace_id,
                                created_by_id=issue.created_by_id,
                                updated_by_id=issue.updated_by_id,
                            )
                            for assignee in kept_assignees
                        ],
                        ignore_conflicts=True,
                    )
                if kept_labels:
                    IssueLabel.objects.bulk_create(
                        [
                            IssueLabel(
                                label_id=label.id,
                                issue=issue,
                                project_id=target.id,
                                workspace_id=target.workspace_id,
                                created_by_id=issue.created_by_id,
                                updated_by_id=issue.updated_by_id,
                            )
                            for label in kept_labels
                        ],
                        ignore_conflicts=True,
                    )
                if new_cycle is not None:
                    CycleIssue.objects.create(
                        cycle=new_cycle, issue=issue, project_id=target.id, workspace_id=target.workspace_id
                    )
                if new_module is not None:
                    ModuleIssue.objects.create(
                        module=new_module, issue=issue, project_id=target.id, workspace_id=target.workspace_id
                    )

                moved.append({"id": str(issue.id), "from": old_identifier, "to": f"{target.identifier}-{sequence}"})
    except MoveError:
        raise
    except Exception as exc:  # noqa: BLE001 - report the reason, never a traceback
        raise MoveError(f"The move rolled back: {exc.__class__.__name__}") from exc

    return {"moved": moved, "dropped": dropped}
