# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Authoring document templates from the Copilot: create, edit, delete, duplicate.

The rest of ``copilot_template`` *uses* templates (apply the skeleton, fill the
sections from a source, regenerate, edit a card or a row). Nothing there can
author one. This module is the writing half — the same job as the Templates
settings screen and ``ProjectTemplateEndpoint`` /
``ProjectTemplateDuplicateEndpoint`` — and it deliberately shares their rules
rather than inventing a second set:

* **The unique constraints are checked up front, with the model's own error
  shapes.** One live default per project/kind, and one live name per
  project/kind. A collision comes back as a sentence the model can act on, never
  as an ``IntegrityError``/500. The app serializer resolves a default clash by
  silently unsetting the old default; the Copilot refuses instead, so approving
  a card never changes a template the person did not name. Once a template *is*
  the default, ``is_default=False`` is refused too (the constraint needs a
  default to exist) — make another template the default instead.
* **Sections keep their stable key.** ``key`` is the slug cross-section ``ref``s
  point at (``tests.name``); the model docstring says it never changes once set,
  so ``update_template_section`` ignores a changed ``key`` and the caller is told
  to delete and re-add the section instead.
* **``blocks`` is validated against the known descriptors** before it is
  stored. A block type the renderer does not know, a table with no columns or a
  card with no fields would break generation later; here it is a message the
  model can fix.
* **Delete is soft** (``deleted_at``) exactly as the app's DELETE does, so undo
  restores the same row, its sections and the runs that referenced it.
* **Duplicate copies everything.** The app's duplicate endpoint copies only the
  heading, prompt and order; a Copilot copy carries every section field (key,
  blocks, source, collector, rules, placeholder) and the template's description
  and rules, so "duplicate it and change one prompt" produces a working
  template. The name follows the app: ``"<name> (copy)"``.

Every write returns ``{"id", "name", "kind"}`` (sections return their own id and
key) so undo has a stable identity, and ``template_view`` is the one shape both
``get_template`` and these tools report, so a write's result and the next read
agree on ordering (``order``, then creation) and on live sections only.
"""

from __future__ import annotations

import re
from typing import Optional

from django.db import transaction
from django.utils import timezone

from plane.db.models import Project, ProjectTemplate, ProjectTemplateSection, TemplateGeneration

#: Block types the renderer knows (``template_blocks.ALLOWED_BLOCK_TYPES``) —
#: kept in step by :func:`_block_types` so this module cannot drift from it.
_SECTION_FIELDS = ("heading", "key", "placeholder", "prompt", "blocks", "source", "collector", "rules")

#: The fields of a template itself, in the order the authoring tools document.
_TEMPLATE_FIELDS = ("name", "kind", "description", "rules", "icon", "is_default", "sort_order")

#: Tool-level keys a section *add* may carry alongside the section fields. A
#: key outside this set and ``_SECTION_FIELDS`` is rejected, so a section can
#: never silently drop a field.
_ADD_SECTION_ARGS = frozenset({"project_id", "template_id", "template", "template_ref", "order"})

#: Tool-level keys a section *update* carries: the same references, minus
#: ``order`` (an update has no position; reordering is its own tool).
_UPDATE_SECTION_ARGS = frozenset(
    {"project_id", "template_id", "template", "template_ref", "section_id", "section", "section_key"}
)


def _unknown_args(args: dict, allowed) -> list[str]:
    """Keys of ``args`` that name no field the caller accepts, in input order."""
    if not isinstance(args, dict):
        return []
    return [key for key in args if key not in allowed]


#: The rule fields a structured rule may carry: a kind, the refs it reads, and
#: the words that make a flag read plainly. ``source_id_field`` and
#: ``case_label`` are read by :mod:`plane.utils.template_rules` (a
#: ``covered_by`` rule), so they must be accepted and documented.
RULE_FIELDS = (
    "id",
    "kind",
    "from",
    "field",
    "to",
    "target_field",
    "link_field",
    "kind_field",
    "kind_value",
    "source_id_field",
    "case_label",
    "label",
)

#: Block descriptor fields, by block type. A field outside these lists is
#: rejected: the renderer would ignore it, so storing it would be a silent lie.
_BLOCK_FIELDS = {
    "prose": ("type", "title", "exact_lines", "max_lines"),
    "list": ("type", "title", "min_items"),
    "checklist": ("type", "title", "min_items", "fixed_items"),
    "table": ("type", "title", "columns", "min_rows", "fixed_first_rows", "row_id_prefix", "role"),
    "cards": ("type", "title", "id_prefix", "title_label", "fields", "min_cards"),
    "coverage": (
        "type",
        "title",
        "source_block",
        "from_column",
        "to_column",
        "rows_label",
        "columns_label",
    ),
    "relations": (
        "type",
        "title",
        "source_block",
        "needs_column",
        "gives_column",
        "what_column",
        "self",
    ),
    "open_items": ("type", "title"),
    "checks": ("type", "title"),
    # The visual blocks say *what* the picture is, not just that there is one
    # (see THE VISUAL BLOCK CONTRACT in template_blocks): ``kind`` is what the
    # model writes, ``prompt`` is what it must show, ``allow_scripts`` and
    # ``allow_api`` are what the sandboxed frame may do, ``min_height`` is how
    # tall the frame starts. ``enabled`` stays for templates authored before
    # ``kind`` existed.
    "html": ("type", "title", "kind", "prompt", "allow_scripts", "allow_api", "min_height", "enabled"),
    # A mermaid or chart block is that kind by definition, so ``kind`` is not a
    # field of its own here.
    "mermaid": ("type", "title", "prompt", "min_height"),
    "chart": ("type", "title", "prompt", "min_height"),
}

#: Column / card-field descriptor fields, by type.
_COLUMN_FIELDS = ("key", "label", "ref", "optional")
_FIELD_FIELDS = ("key", "label", "kind", "ref", "columns", "optional", "min_items")
_FIELD_KINDS = ("text", "list", "table")

#: The collectors a ``source: collected`` section may run
#: (``template_generation_job._collected`` / ``template_generation``).
COLLECTORS = ("open_items", "checks")

_RESERVED_KEYS = {"self", "true", "false", "null"}


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def _block_types() -> tuple[str, ...]:
    from plane.utils.template_blocks import ALLOWED_BLOCK_TYPES

    return tuple(ALLOWED_BLOCK_TYPES)


def _visual_kinds() -> tuple[str, ...]:
    from plane.utils.template_blocks import VISUAL_KINDS

    return tuple(VISUAL_KINDS)


def slugify_heading(heading) -> str:
    """A stable, file-safe section key from a heading, exactly as the UI slugs it."""
    slug = re.sub(r"[^\w]+", "-", str(heading or "").strip().lower()).strip("-_")
    return slug[:60] or "section"


def normalize_kind(value) -> Optional[str]:
    """``task``/``work item``/``issue`` → ``task``; page-ish → ``page``; else ``None``."""
    text = str(value or "").strip().lower()
    if text in ("page", "pages"):
        return ProjectTemplate.KIND_PAGE
    if text in ("task", "tasks", "issue", "issues", "work item", "work items", "work_item", "work_items"):
        return ProjectTemplate.KIND_TASK
    return None


def live_sections(template, *, include_deleted: bool = False):
    """A template's sections in render order: ``order``, then creation.

    This is the single ordering the generation pipeline, ``get_template`` and
    the section tools all use, so a reorder is visible everywhere at once.
    ``include_deleted`` reads through ``all_objects``: a template's reverse
    relation goes through the soft-deletion manager, so a deleted row is
    invisible to ``template.sections`` altogether.
    """
    sections = ProjectTemplateSection.all_objects if include_deleted else ProjectTemplateSection.objects
    return sections.filter(template=template).order_by("order", "created_at", "id")


def template_view(template) -> dict:
    """One template in full, the shape ``get_template`` and every write return."""
    from plane.utils.copilot_template import KIND_LABEL, TARGET_LABEL, target_for_kind

    sections = list(live_sections(template))
    return {
        "id": str(template.id),
        "name": template.name,
        "kind": template.kind,
        "kind_label": KIND_LABEL.get(template.kind, template.kind),
        "applies_to": TARGET_LABEL[target_for_kind(template.kind)],
        "description": template.description or "",
        "rules": template.rules or "",
        "icon": template.icon or "",
        "is_default": template.is_default,
        "sort_order": _template_value("sort_order", template.sort_order),
        "section_count": len(sections),
        "sections": [
            {
                "id": str(section.id),
                "key": section.key,
                "heading": section.heading,
                "placeholder": section.placeholder or "",
                "prompt": section.prompt or "",
                "blocks": section.blocks or [],
                "source": section.source,
                "collector": section.collector or "",
                "rules": section.rules or [],
                "order": section.order,
            }
            for section in sections
        ],
    }


def resolve_template_ref(project: Project, ref, *, kind: Optional[str] = None):
    """A live template of this project by id or name, or ``None``."""
    if not ref:
        return None
    queryset = ProjectTemplate.objects.filter(project=project)
    try:
        template = queryset.filter(pk=str(ref)).first()
    except Exception:
        template = None
    if template is not None:
        return template
    matches = list(queryset.filter(name__iexact=str(ref)))
    if kind:
        matches = [match for match in matches if match.kind == kind] or matches
    return matches[0] if len(matches) == 1 else None


def template_by_id(template_id):
    """One template by id, whatever its live/deleted state (for undo)."""
    if not template_id:
        return None
    try:
        return ProjectTemplate.all_objects.filter(pk=str(template_id)).first()
    except Exception:
        return None


def section_by_id(template, section_id):
    """One section of ``template`` by id, live or soft-deleted (for undo)."""
    if not section_id:
        return None
    try:
        return ProjectTemplateSection.all_objects.filter(pk=str(section_id), template=template).first()
    except Exception:
        return None


def _resolve_section(template, ref):
    """A live section of ``template`` by id or key/heading, or ``None``."""
    ref = str(ref or "").strip()
    if not ref:
        return None
    try:
        section = template.sections.filter(pk=ref, deleted_at__isnull=True).first()
    except Exception:
        section = None
    if section is not None:
        return section
    matches = list(template.sections.filter(key__iexact=ref, deleted_at__isnull=True))
    if len(matches) == 1:
        return matches[0]
    matches = list(template.sections.filter(heading__iexact=ref, deleted_at__isnull=True))
    return matches[0] if len(matches) == 1 else None


# ---------------------------------------------------------------------------
# Validation: template-level
# ---------------------------------------------------------------------------


def _live_template_clash(project, kind, name, *, exclude_id=None) -> Optional[ProjectTemplate]:
    queryset = ProjectTemplate.objects.filter(project=project, kind=kind, deleted_at__isnull=True)
    if exclude_id:
        queryset = queryset.exclude(pk=exclude_id)
    return queryset.filter(name__iexact=name).first()


def _live_default(project, kind, *, exclude_id=None) -> Optional[ProjectTemplate]:
    queryset = ProjectTemplate.objects.filter(project=project, kind=kind, is_default=True, deleted_at__isnull=True)
    if exclude_id:
        queryset = queryset.exclude(pk=exclude_id)
    return queryset.first()


def _template_fields(args, *, creating: bool) -> tuple[dict, Optional[str]]:
    """The template fields an argument list sets, plus the first problem found."""
    kind = normalize_kind(args.get("kind"))
    if args.get("kind") is not None and kind is None:
        return {}, 'kind must be "task" (work items) or "page" (pages).'
    fields: dict = {}
    if kind:
        fields["kind"] = kind

    # A template always has a name (the model column requires one), so the check
    # applies on an update too — sending an empty name must not blank it.
    name = str(args.get("name") or "").strip()
    if name:
        if len(name) > 255:
            return {}, "The template name is longer than 255 characters."
        fields["name"] = name
    elif creating:
        return {}, "A template name is required."

    description = args.get("description")
    if description is not None:
        description = str(description).strip()
        if len(description) > 255:
            return {}, "The template description is longer than 255 characters."
        fields["description"] = description

    rules = args.get("rules")
    if rules is not None:
        fields["rules"] = str(rules)

    icon = args.get("icon")
    if icon is not None:
        icon = str(icon).strip()
        if len(icon) > 255:
            return {}, "The template icon is longer than 255 characters."
        fields["icon"] = icon

    if args.get("is_default") is not None:
        if not isinstance(args.get("is_default"), bool):
            return {}, "is_default must be true or false."
        fields["is_default"] = args["is_default"]

    if args.get("sort_order") is not None:
        try:
            fields["sort_order"] = float(args["sort_order"])
        except (TypeError, ValueError):
            return {}, "sort_order must be a number."
    return fields, None


def validate_template_write(
    project: Project, args: dict, *, template: Optional[ProjectTemplate] = None
) -> tuple[dict, Optional[str], list[dict]]:
    """``(fields, error, changes)`` for a create (``template=None``) or an update.

    ``changes`` is the readable before/after list the approval card shows. The
    unique constraints are resolved here, so an approval never fails on a
    database error:
    * a live template of the same name and kind already exists;
    * the kind changes under a name another template already uses;
    * ``is_default`` would leave two defaults of one kind;
    * ``is_default`` is cleared on the template that is the default.
    """
    from plane.db.models import ProjectTemplate as Model

    creating = template is None
    # A key that is neither a template field nor a reference the tool itself
    # needs would be dropped silently otherwise — the model's typo must come
    # back as an error it can fix, exactly like a bad block or column.
    allowed = set(_TEMPLATE_FIELDS) | {"project_id"}
    allowed |= {"sections"} if creating else {"template_id", "template", "template_ref"}
    unknown = _unknown_args(args, allowed)
    if unknown:
        return (
            {},
            f'A template has no field "{unknown[0]}". It accepts: {", ".join(_TEMPLATE_FIELDS)}'
            + (", sections" if creating else " (find it by template_id)")
            + ".",
            [],
        )

    fields, error = _template_fields(args, creating=creating)
    if error:
        return {}, error, []
    kind = fields.get("kind") or (template.kind if template else Model.KIND_TASK)
    name = fields.get("name") or (template.name if template else "")
    preview_name = name

    if creating:
        clash = _live_template_clash(project, kind, name)
        if clash is not None:
            return (
                {},
                (
                    f"A {kind} template named “{clash.name}” already exists in this project. "
                    "Use another name, or update that template instead."
                ),
                [],
            )
    else:
        if "name" in fields or "kind" in fields:
            clash = _live_template_clash(project, kind, name, exclude_id=template.pk)
            if clash is not None:
                return {}, (f'A {kind} template named "{clash.name}" already exists in this project.'), []
        if fields.get("is_default") is True and not template.is_default:
            other = _live_default(project, kind, exclude_id=template.pk)
            if other is not None:
                return (
                    {},
                    (
                        f"“{other.name}” is already the default {kind} template. Set is_default=false on it "
                        f"first, or leave this one as a default by making it the only one."
                    ),
                    [],
                )
        if fields.get("is_default") is False and template.is_default:
            return (
                {},
                (
                    f"“{template.name}” is the default {kind} template. Another template must become the "
                    "default instead (set is_default on it); a kind cannot be left without a default once one exists."
                ),
                [],
            )
        if "name" in fields and fields["name"] != template.name:
            preview_name = fields["name"]

    changes = _template_changes(template, fields) if template is not None else []
    return fields, None, changes + ([{"field": "name", "before": "", "after": preview_name}] if creating else [])


def _template_value(field: str, value):
    if field == "sort_order" and value is not None:
        try:
            return f"{float(value):g}"
        except (TypeError, ValueError):
            return str(value)
    if field == "is_default":
        return "yes" if value else "no"
    return "" if value is None else str(value)


def _template_changes(template, fields: dict) -> list[dict]:
    changes = []
    for field, after in fields.items():
        before = getattr(template, field)
        if before == after:
            continue
        changes.append(
            {"field": field, "before": _template_value(field, before), "after": _template_value(field, after)}
        )
    return changes


# ---------------------------------------------------------------------------
# Validation: section-level
# ---------------------------------------------------------------------------


def _problem(path: str, message: str) -> dict:
    return {"path": path, "message": message}


def _check_ref(problems: list[dict], value, where: str, section_keys: Optional[set[str]]) -> None:
    """One ``ref`` field checked: it must name ``<section-key>.<field>`` in this template."""
    if not value:
        return
    text = str(value)
    section_key = text.split(".", 1)[0] if "." in text else ""
    if "." not in text or not section_key:
        problems.append(_problem(where, f'A ref "{text}" must look like "section-key.field".'))
    elif section_keys is not None and section_key not in section_keys:
        problems.append(
            _problem(
                where,
                f'A ref "{text}" names no section of this template'
                + (
                    f" (its sections are: {', '.join(sorted(key for key in section_keys if key))})"
                    if any(section_keys)
                    else ""
                ),
            )
        )


def _column_problems(columns, where: str, section_keys: Optional[set[str]]) -> list[dict]:
    """Checks for one list of table columns (a table block, or a table card field)."""
    problems: list[dict] = []
    if not isinstance(columns, list) or not columns:
        problems.append(_problem(where, "A table needs columns (at least one)."))
        return problems
    seen: set[str] = set()
    for column_index, column in enumerate(columns):
        at = f"{where}[{column_index}]"
        if not isinstance(column, dict):
            problems.append(_problem(at, "Each column must be an object."))
            continue
        key = str(column.get("key") or "").strip()
        if not key:
            problems.append(_problem(f"{at}.key", "Each column needs a key."))
        elif key in seen:
            problems.append(_problem(f"{at}.key", f'Column key "{key}" is used twice.'))
        seen.add(key)
        unknown = [name for name in column if name not in _COLUMN_FIELDS]
        if unknown:
            problems.append(
                _problem(
                    f"{at}.{unknown[0]}",
                    f'A column has no field "{unknown[0]}". It accepts: {", ".join(_COLUMN_FIELDS)}.',
                )
            )
        _check_ref(problems, column.get("ref"), f"{at}.ref", section_keys)
        if column.get("optional") is not None and not isinstance(column.get("optional"), bool):
            problems.append(_problem(f"{at}.optional", "optional must be true or false."))
    return problems


def _validate_block(index: int, block, section_keys: Optional[set[str]]) -> list[dict]:
    """Problems with one block descriptor (empty when the renderer can use it)."""
    known = _block_types()
    path = f"blocks[{index}]"
    if not isinstance(block, dict):
        return [_problem(path, "Each block must be an object.")]
    btype = str(block.get("type") or "").strip()
    if btype not in known:
        return [
            _problem(
                f"{path}.type",
                f'Unknown block type "{btype}". Use one of: {", ".join(known)}.',
            )
        ]
    problems = []
    allowed = _BLOCK_FIELDS[btype]
    unknown = [key for key in block if key not in allowed]
    if unknown:
        problems.append(
            _problem(
                f"{path}.{unknown[0]}",
                f'A {btype} block has no field "{unknown[0]}". Fields it accepts: {", ".join(allowed)}.',
            )
        )

    for name in ("min_items", "min_rows", "min_cards", "exact_lines", "max_lines", "min_height"):
        if block.get(name) is not None and not isinstance(block.get(name), int):
            problems.append(_problem(f"{path}.{name}", f"{name} must be a whole number."))
    if block.get("source_block") is not None and not isinstance(block.get("source_block"), int):
        problems.append(_problem(f"{path}.source_block", "source_block must be the index of a sibling block."))
    for name in ("enabled", "allow_scripts", "allow_api"):
        if block.get(name) is not None and not isinstance(block.get(name), bool):
            problems.append(_problem(f"{path}.{name}", f"{name} must be true or false."))
    if block.get("role") not in (None, "tasks"):
        problems.append(_problem(f"{path}.role", 'role is either "tasks" or left out.'))
    # ``title`` is a heading shown above the block; ``relations.self`` is the label
    # text naming this module in the diagram ("This module") — both plain text.
    for name in ("title", "self"):
        if block.get(name) is not None and not isinstance(block.get(name), str):
            problems.append(_problem(f"{path}.{name}", f"{name} must be text."))

    if btype in ("html", "mermaid") and block.get("kind") is not None:
        kind = block.get("kind")
        if btype == "mermaid":
            problems.append(_problem(f"{path}.kind", "A mermaid block is a mermaid diagram: leave kind out."))
        elif kind not in _visual_kinds():
            problems.append(_problem(f"{path}.kind", f'kind must be one of: {", ".join(_visual_kinds())}.'))
    if btype in ("html", "mermaid", "chart"):
        if "prompt" in block and not isinstance(block.get("prompt"), str):
            problems.append(_problem(f"{path}.prompt", "prompt must be the text of what the visual shows."))

    if btype == "checklist":
        fixed = block.get("fixed_items")
        if fixed is not None and not (isinstance(fixed, list) and all(isinstance(item, str) for item in fixed)):
            problems.append(_problem(f"{path}.fixed_items", "fixed_items must be a list of strings."))

    if btype == "table":
        problems.extend(_column_problems(block.get("columns"), f"{path}.columns", section_keys))
        first_rows = block.get("fixed_first_rows")
        if first_rows is not None and not (
            isinstance(first_rows, list) and all(isinstance(row, dict) for row in first_rows)
        ):
            problems.append(_problem(f"{path}.fixed_first_rows", "fixed_first_rows must be a list of objects."))

    if btype == "cards":
        fields = block.get("fields")
        if not isinstance(fields, list) or not fields:
            problems.append(_problem(f"{path}.fields", "A cards block needs fields (at least one)."))
        else:
            seen = set()
            for field_index, field in enumerate(fields):
                where = f"{path}.fields[{field_index}]"
                if not isinstance(field, dict):
                    problems.append(_problem(where, "Each card field must be an object."))
                    continue
                key = str(field.get("key") or "").strip()
                if not key:
                    problems.append(_problem(f"{where}.key", "Each card field needs a key."))
                elif key in seen:
                    problems.append(_problem(f"{where}.key", f'Card field key "{key}" is used twice.'))
                seen.add(key)
                unknown = [name for name in field if name not in _FIELD_FIELDS]
                if unknown:
                    problems.append(
                        _problem(
                            f"{where}.{unknown[0]}",
                            f'A card field has no attribute "{unknown[0]}". It accepts: {", ".join(_FIELD_FIELDS)}.',
                        )
                    )
                kind = field.get("kind", "text")
                if kind not in _FIELD_KINDS:
                    problems.append(_problem(f"{where}.kind", f"kind must be one of: {', '.join(_FIELD_KINDS)}."))
                if kind == "table":
                    # The columns of a table field are checked exactly like a table
                    # block's, so a typo ("widht") cannot survive to rendering.
                    problems.extend(_column_problems(field.get("columns"), f"{where}.columns", section_keys))
                if field.get("optional") is not None and not isinstance(field.get("optional"), bool):
                    problems.append(_problem(f"{where}.optional", "optional must be true or false."))
                if field.get("min_items") is not None and not isinstance(field.get("min_items"), int):
                    problems.append(_problem(f"{where}.min_items", "min_items must be a whole number."))
                _check_ref(problems, field.get("ref"), f"{where}.ref", section_keys)

    return problems


def validate_section(
    args: dict,
    *,
    section_keys: Optional[set[str]],
    creating: bool,
    extra_allowed: frozenset[str] = frozenset(),
) -> tuple[dict, list[dict]]:
    """``(fields, problems)`` for a section write.

    ``section_keys`` is every live key of the template (the section itself
    included), used to point a bad ``ref`` at the keys that do exist.
    ``extra_allowed`` is the tool-level keys (``project_id``, references,
    ``order``) the caller itself consumes; a section nested under
    ``create_template`` passes none, so only section fields are accepted.
    """
    problems: list[dict] = []
    fields: dict = {}

    # A key that names no section field would be dropped silently: a model
    # writing "prompt_text" or a stray reference must hear about it, not store
    # nothing.
    unknown = _unknown_args(args, set(_SECTION_FIELDS) | extra_allowed)
    if unknown:
        unknown_text = ", ".join(f'"{name}"' for name in unknown)
        problems.append(
            _problem(
                "unknown_field",
                f'A section has no field {unknown_text}. It accepts: {", ".join(_SECTION_FIELDS)}.',
            )
        )

    heading = args.get("heading")
    if heading is not None or creating:
        heading = str(heading or "").strip()
        if not heading:
            problems.append(_problem("heading", "A section heading is required."))
        elif len(heading) > 255:
            problems.append(_problem("heading", "The heading is longer than 255 characters."))
        else:
            fields["heading"] = heading

    placeholder = args.get("placeholder")
    if placeholder is not None:
        placeholder = str(placeholder)
        if len(placeholder) > 140:
            problems.append(
                _problem("placeholder", f"The placeholder is {len(placeholder)} characters; the limit is 140.")
            )
        else:
            fields["placeholder"] = placeholder

    if args.get("prompt") is not None:
        fields["prompt"] = str(args.get("prompt"))

    if args.get("key") is not None:
        key = str(args.get("key") or "").strip().lower()
        if key and not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", key):
            problems.append(
                _problem("key", "A key is a lowercase slug: letters, digits, - and _, starting with a letter or digit.")
            )
        elif key in _RESERVED_KEYS:
            problems.append(_problem("key", f'"{key}" is reserved; choose another key.'))
        else:
            fields["key"] = key

    if args.get("blocks") is not None:
        blocks = args.get("blocks")
        if not isinstance(blocks, list):
            problems.append(_problem("blocks", "blocks must be a list (an empty list means free text)."))
        else:
            for index, block in enumerate(blocks):
                problems.extend(_validate_block(index, block, section_keys))
            fields["blocks"] = blocks

    source = args.get("source")
    if source is not None:
        source = str(source).strip().lower()
        if source not in (ProjectTemplateSection.SOURCE_GENERATED, ProjectTemplateSection.SOURCE_COLLECTED):
            problems.append(_problem("source", 'source is "generated" or "collected".'))
        else:
            fields["source"] = source

    collector = args.get("collector")
    if collector is not None:
        collector = str(collector).strip()
        if collector and collector not in COLLECTORS:
            problems.append(
                _problem("collector", f"collector must be one of: {', '.join(COLLECTORS)} (or left empty).")
            )
        else:
            fields["collector"] = collector

    rules = args.get("rules")
    if rules is not None:
        if not isinstance(rules, list):
            problems.append(_problem("rules", "rules must be a list of rule objects."))
        else:
            for index, rule in enumerate(rules):
                where = f"rules[{index}]"
                if not isinstance(rule, dict) or not rule.get("kind"):
                    problems.append(_problem(where, "Each rule needs a kind."))
                    continue
                unknown = [name for name in rule if name not in RULE_FIELDS]
                if unknown:
                    problems.append(
                        _problem(
                            f"{where}.{unknown[0]}",
                            f'A rule has no field "{unknown[0]}". It accepts: {", ".join(RULE_FIELDS)}.',
                        )
                    )
            fields["rules"] = rules

    # A collected section is built by code, never by the model, so its
    # collector must name one our code runs — otherwise it would render empty.
    effective_source = fields.get("source")
    if effective_source == ProjectTemplateSection.SOURCE_COLLECTED:
        # A collected section with no collector has nothing to build it (the
        # generation job would fall back to a collector nobody named).
        if not fields.get("collector"):
            problems.append(_problem("collector", f"A collected section needs a collector: {', '.join(COLLECTORS)}."))
    return fields, problems


def _section_changes(section, fields: dict) -> list[dict]:
    import json

    changes = []
    for field, after in fields.items():
        before = getattr(section, field)
        if before == after:
            continue
        if field in ("blocks", "rules"):
            before_text = json.dumps(before or [], sort_keys=True)
            after_text = json.dumps(after or [], sort_keys=True)
            changes.append({"field": field, "before": before_text, "after": after_text})
        else:
            changes.append({"field": field, "before": "" if before is None else str(before), "after": str(after or "")})
    return changes


def _key_clash(template, key: str, *, exclude_id=None) -> bool:
    if not key:
        return False
    queryset = template.sections.filter(key=key, deleted_at__isnull=True)
    if exclude_id:
        queryset = queryset.exclude(pk=exclude_id)
    return queryset.exists()


def _stable_key_message(key: str) -> str:
    """The one message both the precheck and the write return when a key cannot change."""
    return (
        f'The key "{key}" is stable: cross-section refs point at it, so the existing key "{key}" '
        "is kept unchanged. Delete the section and add a new one to change it."
    )


def _section_key(raw: dict) -> str:
    """A section's key from its arguments — the explicit key, else its slugged heading."""
    key = str(raw.get("key") or "").strip().lower()
    return key or slugify_heading(raw.get("heading"))


def prepared_sections(sections_raw):
    """``(prepared, error)`` for a template's sections, refs checked against every key.

    The keys are all computed before any section is validated, so a ``ref`` may
    point at a *later* section, or at the section itself, exactly as ``rows`` and
    ``rules`` allow in a saved template. A ref to a key that does not exist is
    still an error. Neither the precheck nor the write keeps its own copy of this
    loop — this is the single source.
    """
    if not isinstance(sections_raw, list):
        return None, "sections must be a list of section objects."
    keys: list[str] = []
    for index, raw in enumerate(sections_raw):
        if not isinstance(raw, dict):
            return None, f"sections[{index}] must be an object."
        # Name a missing heading before the key is derived: two sections with no
        # heading would otherwise both slug to "section" and report a key clash.
        heading = str(raw.get("heading") or "").strip()
        if not heading:
            return None, f"sections[{index}]: A section heading is required."
        key = _section_key(raw)
        if key in keys:
            return None, f'A section with the key "{key}" already exists in this template.'
        keys.append(key)

    all_keys = set(keys)
    prepared: list[dict] = []
    for index, raw in enumerate(sections_raw):
        section_fields, problems = validate_section(raw, section_keys=all_keys, creating=True)
        if problems:
            return None, f"sections[{index}]: " + _problems_message(problems)
        prepared.append({**section_fields, "key": keys[index]})
    return prepared, None


def _next_order(template) -> int:
    orders = [section.order for section in live_sections(template)]
    return (max(orders) + 1) if orders else 0


def _generation_count(template) -> int:
    return TemplateGeneration.objects.filter(template=template).count()


# ---------------------------------------------------------------------------
# Writes
# ---------------------------------------------------------------------------


@transaction.atomic
def create_template(project: Project, user, args: dict) -> dict:
    """Create a template (optionally with its sections in one call)."""
    fields, error, _changes = validate_template_write(project, args)
    if error:
        return {"error": error}

    prepared, error = prepared_sections(args.get("sections") or [])
    if error:
        return {"error": error}

    template = ProjectTemplate(
        project=project,
        workspace=project.workspace,
        kind=fields.pop("kind", ProjectTemplate.KIND_TASK),
        **fields,
    )
    template.save()

    for order, section_fields in enumerate(prepared):
        ProjectTemplateSection(template=template, order=order, **section_fields).save()

    return template_view(template)


@transaction.atomic
def update_template(template: ProjectTemplate, user, args: dict) -> dict:
    """Change a template's own fields (never its sections)."""
    fields, error, _changes = validate_template_write(template.project, args, template=template)
    if error:
        return {"error": error}
    if not fields:
        return {"error": "Say what to change: name, kind, description, rules, is_default, icon or sort_order."}
    for field, value in fields.items():
        setattr(template, field, value)
    template.save()
    return template_view(template)


@transaction.atomic
def delete_template(template: ProjectTemplate, user) -> dict:
    """Soft-delete a template exactly as the app's DELETE does."""
    view = template_view(template)
    now = timezone.now()
    ProjectTemplate.objects.filter(pk=template.pk).update(
        deleted_at=now, is_default=False, updated_by=user, updated_at=now
    )
    return {
        "id": view["id"],
        "name": view["name"],
        "kind": view["kind"],
        "section_count": view["section_count"],
        "generations": _generation_count(template),
        "deleted": True,
    }


def _copy_root(name: str) -> str:
    """The original name behind a copy, so copying a copy never says "copy" twice."""
    text = str(name or "").strip()
    while True:
        stripped = re.sub(r"\s*\(copy(?:\s+\d+)?\)$", "", text, flags=re.I)
        if stripped == text:
            return text or "Template"
        text = stripped


@transaction.atomic
def duplicate_template(template: ProjectTemplate, user, *, name: str = "") -> dict:
    """Copy a template and every section field, under a free name.

    The app's duplicate names the copy ``"<name> (copy)"`` and drops the default;
    two copies of the same template cannot share a live name, so a second copy
    of the same source becomes ``"<name> (copy 2)"`` and so on.
    """
    original = str(name or "").strip() or _copy_root(template.name)
    base = f"{original} (copy)"[:255]
    candidate = base
    index = 2
    while _live_template_clash(template.project, template.kind, candidate) is not None:
        candidate = f"{original} (copy {index})"[:255]
        index += 1
    if len(candidate) > 255:
        return {"error": "The copy's name would be longer than 255 characters; give it a shorter name."}

    copy = ProjectTemplate.objects.create(
        project=template.project,
        workspace=template.project.workspace,
        name=candidate,
        icon=template.icon,
        kind=template.kind,
        is_default=False,
        sort_order=65535,
        description=template.description,
        rules=template.rules,
    )
    for section in live_sections(template):
        copied = ProjectTemplateSection.objects.create(
            template=copy,
            key=section.key,
            heading=section.heading,
            placeholder=section.placeholder,
            prompt=section.prompt,
            blocks=section.blocks or [],
            source=section.source,
            collector=section.collector,
            coverage=section.coverage or [],
            rules=section.rules or [],
            order=section.order,
        )
        copied.save()
    return template_view(copy)


@transaction.atomic
def add_template_section(template: ProjectTemplate, user, args: dict) -> dict:
    """Append one section, or insert it at ``order`` and make room."""
    keys = {section.key for section in live_sections(template)}
    fields, problems = validate_section(
        args,
        section_keys=keys | {_section_key(args)},
        creating=True,
        extra_allowed=_ADD_SECTION_ARGS,
    )
    if problems:
        return {"error": _problems_message(problems)}

    key = fields.get("key") or slugify_heading(fields["heading"])
    if _key_clash(template, key):
        return {"error": f'A section with the key "{key}" already exists in this template. Give the new section a key.'}
    fields["key"] = key

    live = _generation_count(template)
    requested = args.get("order")
    order = _next_order(template)
    if isinstance(requested, int) and requested >= 0:
        order = min(requested, order)
        # Make room: push every section at or after the insert point down one.
        for section in reversed(list(live_sections(template))):
            if section.order >= order:
                ProjectTemplateSection.objects.filter(pk=section.pk).update(
                    order=section.order + 1, updated_at=timezone.now()
                )

    section = ProjectTemplateSection(template=template, order=order, **fields)
    section.save()
    view = template_view(template)
    row = next(item for item in view["sections"] if item["id"] == str(section.id))
    return {**view, "section": row, "id": view["id"], "section_id": str(section.id), "generations": live}


@transaction.atomic
def update_template_section(template: ProjectTemplate, section, user, args: dict) -> dict:
    """Change one section. Its ``key`` is immutable once set."""
    if args.get("order") is not None:
        return {"error": "A section's order is set with reorder_template_sections, not here."}
    if "key" in args and args.get("key") is not None:
        requested = str(args.get("key") or "").strip().lower()
        if section.key and requested and requested != section.key:
            return {"error": _stable_key_message(section.key)}
        if section.key and not requested:
            return {"error": f'The key "{section.key}" cannot be cleared once set.'}
        if not section.key and requested:
            # First assignment on a section created without a key: allowed, as
            # long as nothing else already claims it.
            if _key_clash(template, requested, exclude_id=section.pk):
                return {"error": f'A section with the key "{requested}" already exists in this template.'}

    keys = {item.key for item in live_sections(template) if item.key}
    fields, problems = validate_section(
        args, section_keys=keys, creating=False, extra_allowed=_UPDATE_SECTION_ARGS
    )
    if problems:
        return {"error": _problems_message(problems)}
    if not fields:
        return {"error": "Say what to change: heading, key, prompt, placeholder, blocks, source, collector or rules."}

    # A collected section's collector has to stay named once it is collected.
    source = fields.get("source", section.source)
    collector = fields.get("collector", section.collector)
    if source == ProjectTemplateSection.SOURCE_COLLECTED and not collector:
        return {"error": f"A collected section needs a collector: {', '.join(COLLECTORS)}."}

    for field, value in fields.items():
        setattr(section, field, value)
    if not section.key:
        section.key = slugify_heading(section.heading)
        if _key_clash(template, section.key, exclude_id=section.pk):
            return {"error": f'A section with the key "{section.key}" already exists in this template.'}
    section.save()
    view = template_view(template)
    row = next(item for item in view["sections"] if item["id"] == str(section.id))
    return {**view, "section": row, "id": view["id"], "section_id": str(section.id)}


@transaction.atomic
def delete_template_section(template: ProjectTemplate, section, user) -> dict:
    """Soft-delete one section; the rest keep their order."""
    now = timezone.now()
    ProjectTemplateSection.objects.filter(pk=section.pk).update(deleted_at=now, updated_by=user, updated_at=now)
    view = template_view(template)
    return {
        **view,
        "id": view["id"],
        "section_id": str(section.id),
        "section_heading": section.heading,
        "section_key": section.key,
        "deleted": True,
    }


@transaction.atomic
def reorder_template_sections(template: ProjectTemplate, user, order: list) -> dict:
    """Set the sections' order from ``order`` (ids or keys), in one write."""
    sections = list(live_sections(template))
    by_id = {str(section.id): section for section in sections}
    by_key = {section.key: section for section in sections if section.key}
    by_heading = {section.heading.lower(): section for section in sections}

    resolved: list = []
    unknown: list[str] = []
    for ref in order or []:
        text = str(ref or "").strip()
        section = by_id.get(text) or by_key.get(text) or by_heading.get(text.lower())
        if section is None or section in resolved:
            unknown.append(text)
            continue
        resolved.append(section)
    if unknown:
        return {"error": f"These are not sections of this template (or are named twice): {', '.join(unknown)}."}
    if len(resolved) != len(sections):
        missing = [section.heading for section in sections if section not in resolved]
        return {"error": ("Name every section of the template, in its new order. Missing: " + ", ".join(missing))}
    now = timezone.now()
    # Offset first so the final numbering cannot collide with an existing one.
    for section in sections:
        ProjectTemplateSection.objects.filter(pk=section.pk).update(order=section.order + 1000, updated_at=now)
    for position, section in enumerate(resolved):
        ProjectTemplateSection.objects.filter(pk=section.pk).update(order=position, updated_by=user, updated_at=now)
    return {**template_view(template), "id": str(template.id)}


def _problems_message(problems: list[dict]) -> str:
    return "; ".join(f"{problem['path']}: {problem['message']}" for problem in problems)
