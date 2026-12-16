# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Which sections depend on another section, so a regenerate can warn.

A section depends on another when it names it in a ``ref`` (a table column or a
card field), or when it is a coverage block built from a sibling table, or a
relations block drawn from one. Regenerating a section therefore makes those
"may be out of date" — they can be regenerated too, in order.
"""

from __future__ import annotations


def _refs_of(block: dict) -> list[str]:
    """Every ``section.field`` reference a block declares."""
    refs: list[str] = []
    for column in block.get("columns") or []:
        if isinstance(column, dict) and isinstance(column.get("ref"), str):
            refs.append(column["ref"])
    for field in block.get("fields") or []:
        if isinstance(field, dict) and isinstance(field.get("ref"), str):
            refs.append(field["ref"])
    return refs


def _source_sections_of(block: dict, blocks: list[dict]) -> list[str]:
    """Sections a code-built block reads from.

    A coverage or relations block names a sibling block by index. Those blocks
    live in the *same* section usually, but a template may point at another
    section's block, so resolve the index against this section's blocks and keep
    the ones that carry a ref.
    """
    if block.get("type") not in ("coverage", "relations"):
        return []
    source_index = block.get("source_block")
    if not isinstance(source_index, int) or source_index < 0 or source_index >= len(blocks):
        return []
    return _refs_of(blocks[source_index])


def dependants_of(key: str, sections) -> list[dict]:
    """Sections that reference ``key``, in template order, without duplicates.

    ``sections`` is any iterable of objects with ``key``, ``heading`` and
    ``blocks`` (template sections, or dicts with the same shape).
    """
    found: list[dict] = []
    seen: set[str] = set()
    for section in sections:
        section_key = getattr(section, "key", None) if not isinstance(section, dict) else section.get("key")
        if section_key == key:
            continue
        heading = (
            getattr(section, "heading", "") if not isinstance(section, dict) else section.get("heading", "")
        )
        blocks = list(
            getattr(section, "blocks", None)
            or (section.get("blocks") if isinstance(section, dict) else [])
            or []
        )

        references = []
        for block in blocks:
            if not isinstance(block, dict):
                continue
            references.extend(_refs_of(block))
            references.extend(_source_sections_of(block, blocks))

        if any(ref.startswith(f"{key}.") for ref in references) and section_key not in seen:
            seen.add(section_key)
            found.append({"key": section_key, "heading": heading})
    return found


def regeneration_order(key: str, sections) -> list[str]:
    """``key`` first, then its dependants, so a cascade regenerates in a safe order."""
    return [key, *[dependant["key"] for dependant in dependants_of(key, sections)]]
