# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Coverage grids: rows from one block, columns from another, filled by refs.

A coverage block is never asked of the model. It is built here, by code, from
the data other sections already produced: the row list (for example the request
ids of the Requests section) against the column list (for example the test names
of the Tests section). A cell is filled when a row in some section references
both, and every cell left over is a gap — computed, never stored twice, so the
gaps can never disagree with the cells.
"""

from __future__ import annotations

import html as _html
import json


def cell_key(row_index: int, column_index: int) -> str:
    return f"{row_index}:{column_index}"


def compute_gaps(rows: list[str], columns: list[str], filled: list[str]) -> list[dict]:
    """Every cell that is not filled, as {row, column}."""
    gaps = []
    for row_index, row in enumerate(rows):
        for column_index, column in enumerate(columns):
            if cell_key(row_index, column_index) not in filled:
                gaps.append({"row": row, "column": column})
    return gaps


def collect_ref_values(section_data: dict, field: str) -> list[str]:
    """Every value of ``field`` in a section's data, in first-seen order."""
    values: list[str] = []
    seen: set[str] = set()

    def walk(value):
        if isinstance(value, dict):
            candidate = value.get(field)
            if isinstance(candidate, str) and candidate.strip() and candidate not in seen:
                seen.add(candidate)
                values.append(candidate)
            for child in value.values():
                walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)

    walk(section_data)
    return values


def collect_cards_id_title(section_data: dict) -> list[tuple[str, str]]:
    """(id, title) for every card in a cards section, in order."""
    out: list[tuple[str, str]] = []

    def walk(value):
        if isinstance(value, dict):
            if "title" in value and ("id" in value or True):
                title = value.get("title")
                if isinstance(title, str) and title.strip():
                    out.append((str(value.get("id") or title), title))
                    return
            for child in value.values():
                walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)

    walk(section_data)
    return out


def build_coverage(
    rows: list[str],
    columns: list[str],
    pairs: list[tuple[str, str]],
    rows_label: str = "Rows",
    columns_label: str = "Columns",
) -> dict:
    """Assemble a coverage payload from row names, column names and filled pairs."""
    row_index = {row: index for index, row in enumerate(rows)}
    column_index = {column: index for index, column in enumerate(columns)}
    filled: list[str] = []
    for row, column in pairs:
        ri = row_index.get(row)
        ci = column_index.get(column)
        if ri is None or ci is None:
            continue
        key = cell_key(ri, ci)
        if key not in filled:
            filled.append(key)
    return {
        "kind": "coverage",
        "rows_label": rows_label,
        "columns_label": columns_label,
        "rows": rows,
        "columns": columns,
        "filled": filled,
        "gaps": compute_gaps(rows, columns, filled),
    }


def render_coverage(block: dict, payload: dict) -> str:
    """Coverage as a plain table, so a reader without the block still sees it."""
    rows = payload.get("rows") or []
    columns = payload.get("columns") or []
    filled = payload.get("filled") or []
    rows_label = payload.get("rows_label") or block.get("rows_label") or "Rows"

    head = [rows_label, *columns]
    head_cells = "".join(f"<th>{_html.escape(str(c))}</th>" for c in head)
    body = []
    for row_index, row in enumerate(rows):
        cells = [f"<td>{_html.escape(str(row))}</td>"]
        for column_index in range(len(columns)):
            mark = "yes" if cell_key(row_index, column_index) in filled else "GAP"
            cells.append(f"<td>{mark}</td>")
        body.append("<tr>" + "".join(cells) + "</tr>")

    gaps = compute_gaps(rows, columns, filled)
    gap_note = ""
    if gaps:
        items = "".join(
            f"<li>{_html.escape(str(g['row']))} has no {_html.escape(str(g['column']))}</li>" for g in gaps
        )
        gap_note = f"<ul>{items}</ul>"

    return (
        "<table><thead><tr>" + head_cells + "</tr></thead><tbody>" + "".join(body) + "</tbody></table>" + gap_note
    )


def coverage_block(dims_block: dict, pairs: list[tuple[str, str]], rows: list[str], columns: list[str]) -> str:
    """The JSON payload for a coverage block, ready for the renderer."""
    payload = build_coverage(
        rows,
        columns,
        pairs,
        rows_label=dims_block.get("rows_label") or "Rows",
        columns_label=dims_block.get("columns_label") or "Columns",
    )
    return json.dumps(payload)
