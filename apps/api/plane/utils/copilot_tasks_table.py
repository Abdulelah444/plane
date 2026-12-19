# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Create work items from a tasks table, for the Copilot.

The tasks table is a data block inside a work item's description: its rows carry
a row id (T1, T2…), a task and the tests that prove it done. Turning those rows
into sub-items is a job for the agent, not for a button in the editor, so the
work happens here and the copilot calls it.

Two guarantees:
* **Idempotent.** A row whose item already exists is skipped, so pressing the
  action again creates nothing new — it reports which rows already have items.
* **Linked back.** Each created item records the row it came from (in its
  description) and the dependency edges become real issue relations.
"""

from __future__ import annotations

import json
import re
from typing import Optional

from plane.db.models import Issue, IssueRelation, Project

# A marker written into the child's description, so a second run can find it.
ROW_MARKER = "data-from-row"


def _find_block(description_html: str, block_id: str) -> Optional[dict]:
    """Pull one data block's stored JSON out of a document's HTML."""
    if not description_html or not block_id:
        return None
    # The attribute is HTML-escaped JSON inside the div.
    pattern = re.compile(
        r'data-block-id="' + re.escape(block_id) + r'"[^>]*data-block-data="([^"]*)"',
        re.IGNORECASE,
    )
    match = pattern.search(description_html)
    if not match:
        # The attributes may come in either order.
        pattern = re.compile(
            r'data-block-data="([^"]*)"[^>]*data-block-id="' + re.escape(block_id) + r'"',
            re.IGNORECASE,
        )
        match = pattern.search(description_html)
    if not match:
        return None
    raw = (
        match.group(1)
        .replace("&quot;", '"')
        .replace("&amp;", "&")
        .replace("&lt;", "<")
        .replace("&gt;", ">")
        .replace("&#x27;", "'")
    )
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return None


def read_tasks_block(issue: Issue, block_id: str = "") -> Optional[dict]:
    """The tasks table in ``issue``'s description (the first one when no id is given)."""
    description = issue.description_html or ""

    if block_id:
        block = _find_block(description, block_id)
        if block and block.get("kind") == "dataTable":
            return block
        return None

    # No id: take the first data table that is flagged as a tasks table.
    for match in re.finditer(r'data-block-data="([^"]*)"', description):
        raw = (
            match.group(1)
            .replace("&quot;", '"')
            .replace("&amp;", "&")
            .replace("&lt;", "<")
            .replace("&gt;", ">")
            .replace("&#x27;", "'")
        )
        try:
            block = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if block.get("kind") == "dataTable" and block.get("role") == "tasks":
            return block
    return None


def _row_id(block: dict, index: int) -> str:
    row = block.get("rows", [])[index]
    if isinstance(row, dict) and row.get("id"):
        return str(row["id"])
    prefix = block.get("rowIdPrefix") or "T"
    return f"{prefix}{index + 1}"


def _cells(block: dict, index: int) -> dict[str, str]:
    """A row's cells keyed by column, so we do not depend on column order."""
    row = block.get("rows", [])[index]
    if not isinstance(row, dict):
        return {}
    values = row.get("cells") or []
    out = {}
    for position, column in enumerate(block.get("columns") or []):
        if not isinstance(column, dict):
            continue
        key = column.get("key") or column.get("label")
        value = values[position] if position < len(values) else ""
        if isinstance(value, list):
            value = ", ".join(str(item) for item in value)
        elif isinstance(value, dict):
            value = value.get("question") or ""
        out[str(key)] = str(value or "").strip()
    return out


def existing_children(parent: Issue) -> dict[str, Issue]:
    """The rows of ``parent`` that already have a child item, keyed by row id."""
    found: dict[str, Issue] = {}
    for child in Issue.issue_objects.filter(parent=parent, project_id=parent.project_id):
        marker = re.search(rf'{ROW_MARKER}="([^"]+)"', child.description_html or "")
        if marker:
            found[marker.group(1)] = child
    return found


def create_from_tasks_table(user, slug: str, project: Project, parent: Issue, block_id: str = "") -> dict:
    """Create one sub-item per tasks-table row that does not have one yet.

    Returns the created items, the rows skipped because they already exist, and
    the dependency relations added. Never creates a duplicate.
    """
    block = read_tasks_block(parent, block_id)
    if block is None:
        return {"error": "No tasks table was found in this work item's description."}

    rows = block.get("rows") or []
    if not rows:
        return {"created": [], "already_present": [], "relations": 0, "message": "This table has no rows."}

    columns = [str((column or {}).get("key") or "") for column in block.get("columns") or []]
    task_column = "task" if "task" in columns else (columns[0] if columns else "task")
    depends_column = next((column for column in columns if column in ("depends_on", "depends")), "")
    done_column = next((column for column in columns if column in ("done_when", "done")), "")

    already = existing_children(parent)
    created: list[dict] = []
    skipped: list[str] = []
    by_row: dict[str, Issue] = dict(already)
    relations_added = 0

    # Pass 1: create every missing item, so dependencies can point at any row.
    for index in range(len(rows)):
        row_id = _row_id(block, index)
        cells = _cells(block, index)
        name = cells.get(task_column) or cells.get(columns[0] if columns else "") or ""
        if not name:
            continue
        if row_id in already:
            skipped.append(row_id)
            continue

        detail = []
        if done_column and cells.get(done_column):
            detail.append(f"Done when: {cells[done_column]}")
        description = (
            f'<p data-from-row="{row_id}">{_escape(row_id)} of {_escape(parent.name)}</p>'
            + "".join(f"<p>{_escape(line)}</p>" for line in detail)
        )
        child = Issue.objects.create(
            project=project,
            workspace=parent.workspace,
            name=name[:255],
            description_html=description,
            parent=parent,
            state=parent.state,
            created_by=user,
        )
        by_row[row_id] = child
        created.append({"row": row_id, "id": str(child.id), "name": child.name})

    # Pass 2: dependency edges, as real relations between the created items.
    if depends_column:
        for index in range(len(rows)):
            row_id = _row_id(block, index)
            cells = _cells(block, index)
            depends_on = cells.get(depends_column)
            if not depends_on:
                continue
            source = by_row.get(row_id)
            target = by_row.get(str(depends_on).strip())
            if source is None or target is None or source.id == target.id:
                continue
            _, made = IssueRelation.objects.get_or_create(
                issue=source,
                related_issue=target,
                project=project,
                workspace=parent.workspace,
                # "B depends on A" is a real blocking relation, not a vague link.
                relation_type="blocked_by",
                defaults={"created_by": user},
            )
            if made:
                relations_added += 1

    return {
        "created": created,
        "already_present": skipped,
        "relations": relations_added,
        "message": (
            f"Created {len(created)} work item(s)"
            + (f", skipped {len(skipped)} that already existed" if skipped else "")
            + (f", linked {relations_added} dependency(ies)" if relations_added else "")
            + "."
        ),
    }


def _escape(value: str) -> str:
    return (
        str(value)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def tasks_of_block(block: Optional[dict]) -> list[dict]:
    """The task rows of a tasks-table block, as ``{title, row, done_when?}``.

    Reuses the same column resolution as :func:`create_from_tasks_table`, so a
    caller that only wants to *read* the table (not create items) sees exactly
    the tasks that would be created. A row without a task cell is skipped.
    """
    if not block:
        return []
    rows = block.get("rows") or []
    columns = [str((column or {}).get("key") or "") for column in block.get("columns") or []]
    task_column = "task" if "task" in columns else (columns[0] if columns else "task")
    done_column = next((column for column in columns if column in ("done_when", "done")), "")

    tasks: list[dict] = []
    for index in range(len(rows)):
        cells = _cells(block, index)
        title = cells.get(task_column) or cells.get(columns[0] if columns else "") or ""
        if not title:
            continue
        task: dict = {"title": title, "row": _row_id(block, index)}
        if done_column and cells.get(done_column):
            task["done_when"] = cells[done_column]
        tasks.append(task)
    return tasks
