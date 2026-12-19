# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Turn a document into a typed structure the Copilot can act on.

A long document (an architecture doc, a spec, a plan) is not useful to a model
as one flat blob. This module reduces it to the two things the Copilot proposes
from: **candidate modules** (its headings, nested by level) and **candidate
tasks** (the bullets under each heading, plus any tasks table). The result is
ephemeral — nothing is persisted and no model is created — it is only a
structured reading of text the model already has access to.

The outline comes from :mod:`plane.utils.copilot_text` (the same heading parse
that paging uses), and a tasks table is read through
:mod:`plane.utils.copilot_tasks_table`, so the structure always agrees with the
outline the model sees on a paged read.
"""

from __future__ import annotations

import re
from typing import Optional

from plane.utils.copilot_tasks_table import tasks_of_block
from plane.utils.copilot_text import sections_of

_BULLET_RE = re.compile(r"^[ \t]*[-*+][ \t]+(.+)$")
_NUMBERED_RE = re.compile(r"^[ \t]*\d+[.)][ \t]+(.+)$")
_HEADING_RE = re.compile(r"^#{1,6}[ \t]+")


def _clean(value: str) -> str:
    """Strip Markdown emphasis and surrounding whitespace from a line."""
    return re.sub(r"[*_`~]+", "", value).strip()


def _summary_of(body: str) -> str:
    """The first prose paragraph of a section body, as its one-line summary.

    List items and nested headings are skipped: a summary is the sentence that
    introduces the section, not its first bullet.
    """
    for line in body.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if _BULLET_RE.match(stripped) or _NUMBERED_RE.match(stripped):
            continue
        if _HEADING_RE.match(stripped):
            continue
        if stripped.startswith("|") or stripped.startswith("---"):
            continue
        return _clean(stripped)
    return ""


def _bullets_of(body: str) -> list[str]:
    """The list items in a section body, in order, as candidate tasks."""
    tasks: list[str] = []
    for line in body.splitlines():
        stripped = line.strip()
        match = _BULLET_RE.match(stripped) or _NUMBERED_RE.match(stripped)
        if match:
            task = _clean(match.group(1))
            if task:
                tasks.append(task)
    return tasks


def _own_body(section: dict, sections: list[dict], index: int) -> str:
    """A section's own content, excluding any nested headings.

    ``_sections_of`` gives a parent the whole span up to the next heading of
    equal or higher level, which includes its children. For structure we want
    only the text that belongs to this heading directly — up to the first child
    heading.
    """
    body = section.get("body", "")
    for following in sections[index + 1 :]:
        if following["level"] > section["level"]:
            # The first child heading: trim the body to just before it.
            return body[: following["start"] - section["line_end"]]
        if following["level"] <= section["level"]:
            break
    return body


def _module_of(section: dict, sections: list[dict], index: int) -> dict:
    """A candidate module from one heading section."""
    body = _own_body(section, sections, index)
    return {
        "title": section["name"],
        "summary": _summary_of(body),
        "children": [],
    }


def _build_tree(sections: list[dict]) -> list[dict]:
    """Nest heading sections into a module tree by heading level.

    A heading becomes a child of the nearest preceding heading with a strictly
    lower level; headings at the same or a higher level close their parent.
    """
    roots: list[dict] = []
    # A stack of (level, module) for the open ancestors of the next heading.
    stack: list[tuple[int, dict]] = []
    for index, section in enumerate(sections):
        module = _module_of(section, sections, index)
        level = section["level"]
        while stack and stack[-1][0] >= level:
            stack.pop()
        if stack:
            stack[-1][1]["children"].append(module)
        else:
            roots.append(module)
        stack.append((level, module))
    return roots


def _tasks_of_sections(sections: list[dict]) -> list[dict]:
    """Candidate tasks from the bullets under each heading.

    Each task names the module it belongs under, so the model can file it
    correctly when it proposes work items.
    """
    tasks: list[dict] = []
    for index, section in enumerate(sections):
        module_title = section["name"]
        for bullet in _bullets_of(_own_body(section, sections, index)):
            tasks.append({"title": bullet, "module": module_title})
    return tasks


def extract_document_structure(text: str, tasks_block: Optional[dict] = None) -> dict:
    """Reduce a document's Markdown to candidate modules and tasks.

    Headings become candidate modules (nested by level, each with a one-line
    summary); bullets under a heading become candidate tasks, and any tasks
    table adds its rows as further candidate tasks. Ephemeral: nothing is
    persisted and no model is created.
    """
    sections = sections_of(text or "")
    modules = _build_tree(sections)
    tasks = _tasks_of_sections(sections)
    tasks.extend(tasks_of_block(tasks_block))
    return {"modules": modules, "tasks": tasks}