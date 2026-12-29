# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Flags: things a person may want to look at. Not checks that pass or fail.

A template may carry *rules* about how its sections should relate. Running them
produces **flags** — pointers to a section and a value — and nothing more. A flag
never blocks saving, accepting, approving or anything else, is never auto-fixed,
and is never resolved by a machine. A person decides whether a flag matters and
can dismiss it with a reason; the dismissal is recorded and can be restored.

Three rule kinds, deliberately small and deterministic:

    covered_by            each non-empty <from>.<field> must appear in a <to> row
                          whose <kind_field> matches <kind_value>
    has_at_least_one      each <from>.<field> value must appear in some <to> row
    appears_exactly_once  each <from>.<field> value must appear exactly once
                          across <to>.<field>

A rule we cannot run is reported honestly as "not checked", with its text and the
reason, rather than being silently skipped: silence is what let the previous
prose rules look enforced when they were not.
"""

from __future__ import annotations

from typing import Any, Optional

RULE_KINDS = ("covered_by", "has_at_least_one", "appears_exactly_once")


# --------------------------------------------------------------------------
# Reading a document into plain values
# --------------------------------------------------------------------------


def _as_record(value: Any) -> Optional[dict]:
    return value if isinstance(value, dict) else None


def _block_payloads(data: Any) -> list[Any]:
    """A section's per-block payloads, in order (they are keyed by block index)."""
    if isinstance(data, dict):
        return [value for _, value in sorted(data.items(), key=lambda pair: str(pair[0]))]
    if isinstance(data, list):
        return data
    return []


def _rows_of(payload: Any) -> list[dict]:
    """Every row-like record in a block payload: table rows and cards alike."""
    record = _as_record(payload)
    if record is None:
        return []
    for key in ("rows", "cards"):
        value = record.get(key)
        if isinstance(value, list):
            return [row for row in value if isinstance(row, dict)]
    return []


def _section_rows(section: dict, data: Any) -> list[dict]:
    """Every row-like record in a section, with the code-assigned id the renderer
    gives it (``R1``, ``T1``, …).

    The renderer numbers cards by ``id_prefix`` and table rows by
    ``row_id_prefix``; the stored data does not carry those ids, so a rule that
    matches on ``id`` would find nothing. This derives them the same way, so a
    rule reads the same ids a person sees in the document. A row that already
    carries an ``id`` keeps it, and a section with no blocks falls back to
    reading every payload's rows as they are.
    """
    blocks = section.get("blocks") or []
    if not blocks:
        rows: list[dict] = []
        for payload in _block_payloads(data):
            rows.extend(_rows_of(payload))
        return rows

    rows: list[dict] = []
    for index, block in enumerate(blocks):
        if not isinstance(block, dict):
            continue
        payload = data.get(str(index)) if isinstance(data, dict) else None
        if not isinstance(payload, dict):
            continue
        btype = block.get("type")
        if btype == "cards":
            id_prefix = block.get("id_prefix") or "R"
            cards = payload.get("cards")
            for card_index, card in enumerate(cards if isinstance(cards, list) else []):
                if isinstance(card, dict):
                    rows.append({**card, "id": card.get("id") or f"{id_prefix}{card_index + 1}"})
        elif btype == "table":
            row_id_prefix = block.get("row_id_prefix")
            table_rows = payload.get("rows")
            for row_index, row in enumerate(table_rows if isinstance(table_rows, list) else []):
                if not isinstance(row, dict):
                    continue
                if row_id_prefix:
                    rows.append({**row, "id": row.get("id") or f"{row_id_prefix}{row_index + 1}"})
                else:
                    rows.append(row)
    return rows


def _cell_text(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, dict):
        # An open marker still names a real thing, its question.
        return str(value.get("question") or "").strip()
    if isinstance(value, list):
        return "; ".join(_cell_text(item) for item in value if _cell_text(item))
    return "" if value is None else str(value).strip()


def _row_get(row: dict, key: str) -> str:
    """A row's value for a column key — or for a positional column key like '2'."""
    if key in row:
        return _cell_text(row[key])
    cells = row.get("cells")
    if isinstance(cells, list) and key.isdigit():
        index = int(key)
        if index < len(cells):
            return _cell_text(cells[index])
    return ""


def collect_values(data: Any, field: str) -> list[str]:
    """Every non-empty value of ``field`` in a section's data, de-duplicated, in order."""
    values: list[str] = []
    for payload in _block_payloads(data):
        for row in _rows_of(payload):
            value = _row_get(row, field)
            if value and value not in values:
                values.append(value)
    return values


def _values_of(rows: list[dict], field: str) -> list[str]:
    """Every non-empty value of ``field`` across already-collected rows."""
    values: list[str] = []
    for row in rows:
        value = _row_get(row, field)
        if value and value not in values:
            values.append(value)
    return values


def collect_rows(data: Any) -> list[dict]:
    """Every row-like record in a section's data."""
    rows: list[dict] = []
    for payload in _block_payloads(data):
        rows.extend(_rows_of(payload))
    return rows


# --------------------------------------------------------------------------
# Running rules
# --------------------------------------------------------------------------


def _flag(rule: dict, section: str, value: str, message: str) -> dict:
    return {
        "rule": rule.get("id") or rule.get("kind"),
        "kind": rule.get("kind"),
        "section": section,
        "value": value,
        "message": message,
    }


def run_rule(rule: dict, sections: dict[str, dict], data_by_key: dict) -> list[dict]:
    """Run one structured rule and return its flags (possibly none)."""
    kind = rule.get("kind")
    source_key = rule.get("from")
    target_key = rule.get("to")
    field = rule.get("field") or "id"
    target_field = rule.get("target_field") or field

    source = sections.get(source_key)
    target = sections.get(target_key)
    source_heading = (source or {}).get("heading") or source_key or "?"
    target_heading = (target or {}).get("heading") or target_key or "?"

    source_rows = _section_rows(source or {}, data_by_key.get(source_key))
    target_rows = _section_rows(target or {}, data_by_key.get(target_key))
    source_values = _values_of(source_rows, field)

    if kind == "has_at_least_one":
        kind_field = rule.get("kind_field") or ""
        kind_value = str(rule.get("kind_value") or "").strip().lower()
        # The editor writes the linking field as ``link_field`` (the target
        # column that names the source row); ``target_field`` is the older name
        # for the same thing, kept so a rule saved before the editor had the box
        # still runs.
        link_field = rule.get("link_field") or rule.get("target_field") or field
        # An optional kind filter, e.g. "... a tests row of kind succeeds".
        relevant = [
            row
            for row in target_rows
            if not kind_value
            or _row_get(row, kind_field).strip().lower() == kind_value
        ]
        seen = {_row_get(row, link_field) for row in relevant}
        return [
            _flag(
                rule,
                source_heading,
                value,
                f"{source_heading}: {value} has no entry in {target_heading}.",
            )
            for value in source_values
            if value not in seen
        ]

    if kind == "appears_exactly_once":
        counts: dict[str, int] = {}
        for row in target_rows:
            value = _row_get(row, target_field)
            if value:
                counts[value] = counts.get(value, 0) + 1
        flags: list[dict] = []
        for value in source_values:
            count = counts.get(value, 0)
            if count == 1:
                continue
            if count == 0:
                message = f"{source_heading}: {value} appears in {source_heading} but in no {target_heading} row."
            else:
                message = f"{target_heading}: {value} appears in {count} {target_heading} rows."
            flags.append(_flag(rule, target_heading, value, message))
        return flags

    if kind == "covered_by":
        # "each requests.refused_when item is covered by a tests row of kind
        # refused for that request": the thing that must be covered is the
        # *row* that has a refusal case, keyed by its own id — not the refusal
        # text. A request with a refusal but no refused test is the flag.
        kind_field = rule.get("kind_field") or "kind"
        kind_value = str(rule.get("kind_value") or "").strip().lower()
        link_field = rule.get("link_field") or target_field
        id_field = rule.get("source_id_field") or "id"
        case_field = rule.get("field") or "refused_when"

        covered = {
            _row_get(row, link_field)
            for row in target_rows
            if not kind_value or _row_get(row, kind_field).strip().lower() == kind_value
        }
        flags: list[dict] = []
        for row in source_rows:
            if not _row_get(row, case_field):
                # No refusal case on this row: nothing to cover.
                continue
            row_id = _row_get(row, id_field)
            if not row_id or row_id in covered:
                continue
            flags.append(
                _flag(
                    rule,
                    source_heading,
                    row_id,
                    f"{source_heading}: {row_id} has a {rule.get('case_label') or 'case'} "
                    f"with no {target_heading} entry.",
                )
            )
        return flags

    return []


def checkable(rule: dict, sections: dict[str, dict]) -> Optional[str]:
    """Why a rule cannot be run, or None when it can."""
    if not isinstance(rule, dict):
        return "The rule is not an object."
    kind = rule.get("kind")
    if kind not in RULE_KINDS:
        return f"Unknown rule kind “{kind}”."
    for end in ("from", "to"):
        key = rule.get(end)
        if not key:
            return f"The rule has no “{end}” section."
        if key not in sections:
            return f"The rule names a section “{key}” that is not in this template."
    if kind == "covered_by" and not (rule.get("kind_field") and rule.get("kind_value")):
        return "A covered_by rule needs a kind column and a kind value."
    return None


def collect_flags(template_sections: list[dict], data_by_key: dict) -> dict:
    """Run every rule on a template. Returns flags and honestly-unchecked rules.

    ``template_sections`` items carry ``key``, ``heading``, ``rules`` and
    ``blocks`` (the last so a rule can match the code-assigned row ids). Nothing
    here mutates, fixes or blocks anything.
    """
    sections = {str(section.get("key")): section for section in template_sections if section.get("key")}
    flags: list[dict] = []
    unchecked: list[dict] = []

    for section in template_sections:
        for rule in section.get("rules") or []:
            reason = checkable(rule, sections)
            if reason:
                unchecked.append(
                    {
                        "rule": (rule or {}).get("id") if isinstance(rule, dict) else None,
                        "section": section.get("heading") or section.get("key"),
                        "text": (rule or {}).get("label") if isinstance(rule, dict) else str(rule),
                        "reason": reason,
                    }
                )
                continue
            flags.extend(run_rule(rule, sections, data_by_key))

    return {"flags": flags, "unchecked": unchecked}
