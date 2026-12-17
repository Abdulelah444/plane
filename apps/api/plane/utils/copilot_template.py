# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Template document tools for the Copilot.

Everything here resolves against the acting user's own project membership, so the
assistant can see and change exactly what that person could in the Templates UI.

Reads run immediately; writes are proposed and approved like every other tool.
They reuse the existing template pipeline (``template_generation``,
``template_rules``, ``template_blocks``): the model authors structured JSON, we
render it, and a document's flags are pointers a person judges — never dismissed
or resolved by the Copilot.

The generated document is *also* persisted as a ``TemplateGeneration`` run, so
"regenerate a section", "edit a card or a row" and "list flags" all act on the
same stored source and structured data the UI's generation panel uses.
"""

from __future__ import annotations

from typing import Optional

from plane.db.models import (
    Issue,
    Page,
    Project,
    ProjectPage,
    ProjectTemplate,
    TemplateGeneration,
)
from plane.db.models.template_generation import JOB_DONE, STATUS_DONE


# ---------------------------------------------------------------------------
# Reads
# ---------------------------------------------------------------------------


def resolve_template(project: Project, ref: str) -> Optional[ProjectTemplate] | str:
    """A template by id or name, in this project, or an error sentence."""
    if not ref:
        return "A template id or name is required"
    qs = ProjectTemplate.objects.filter(project=project, deleted_at__isnull=True).prefetch_related("sections")
    try:
        template = qs.filter(pk=ref).first()
    except Exception:
        template = None
    if template is None:
        template = qs.filter(name__iexact=str(ref)).first()
    if template is None:
        return f"There is no template “{ref}” in this project."
    return template


def list_templates(project: Project) -> dict:
    """Every live template, with its sections summarised."""
    templates = ProjectTemplate.objects.filter(project=project, deleted_at__isnull=True).prefetch_related("sections")
    rows = []
    for template in templates.order_by("kind", "sort_order", "name"):
        sections = list(template.sections.all())
        rows.append(
            {
                "id": str(template.id),
                "name": template.name,
                "kind": template.kind,
                "description": template.description or "",
                "is_default": template.is_default,
                "sections": [
                    {"key": section.key, "heading": section.heading, "source": section.source} for section in sections
                ],
                "section_count": len(sections),
            }
        )
    return {"templates": rows, "count": len(rows)}


def template_detail(project: Project, ref: str) -> dict:
    """One template in full: rules, and every section with its prompt and blocks."""
    resolved = resolve_template(project, ref)
    if isinstance(resolved, str):
        return {"error": resolved}
    template = resolved
    return {
        "id": str(template.id),
        "name": template.name,
        "kind": template.kind,
        "description": template.description or "",
        "rules": template.rules or "",
        "sections": [
            {
                "key": section.key,
                "heading": section.heading,
                "prompt": section.prompt or "",
                "source": section.source,
                "blocks": section.blocks or [],
                "rules": section.rules or [],
                "order": section.order,
            }
            for section in template.sections.all()
        ],
    }


def list_flags(project: Project, generation: TemplateGeneration) -> dict:
    """A run's flags and the rules that could not be checked.

    Flags are pointers for a person to judge; the Copilot may explain one but
    never dismisses or resolves it.
    """
    return {
        "id": str(generation.id),
        "status": generation.status,
        "flags": generation.checks or [],
        "dismissed_flags": generation.dismissed_flags or [],
        "unchecked_rules": generation.unchecked_rules or [],
        "open_items": generation.open_items or [],
    }


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------


def _section_html(template_id, section_key: str, heading: str, body_html: str) -> str:
    """Wrap one section's body in the editor's ``templateSection`` shape."""
    return (
        f'<section data-template-section="true" data-template-id="{template_id}" '
        f'data-section-id="{_attr(section_key)}" data-status="filled">'
        f"<h2>{_attr(heading)}</h2>{body_html}</section>"
    )


def _attr(value) -> str:
    import html as _html

    return _html.escape(str(value or ""))


def _run_flags(template, data_by_key: dict) -> dict:
    from plane.utils.template_rules import collect_flags

    sections = [
        {"key": section.key, "heading": section.heading, "rules": section.rules or []}
        for section in template.sections.all()
    ]
    return collect_flags(sections, data_by_key)


def _store_run(
    user,
    template,
    source_text: str,
    source_name: str,
    source_truncated: bool,
    *,
    result: dict,
    provider,
    target_kind: str,
    target_issue=None,
    target_page=None,
) -> TemplateGeneration:
    """Persist a completed synchronous generation so regenerate/edit/flags work."""
    generation = TemplateGeneration.objects.create(
        project=template.project,
        workspace=template.project.workspace,
        template=template,
        status=JOB_DONE,
        source_text=source_text,
        source_name=source_name,
        source_chars=len(source_text),
        source_truncated=source_truncated,
        target_kind=target_kind,
        target_issue=target_issue,
        target_page=target_page,
        provider_label=getattr(provider, "label", "") or provider.model,
        model_name=provider.model,
        open_items=result.get("open_items") or [],
        created_by=user,
        updated_by=user,
    )
    data_by_key: dict = {}
    sections = list(template.sections.all())
    for order, section in enumerate(sections):
        outcome = result.get("sections", {}).get(section.key) or {}
        data = outcome.get("data")
        markdown = outcome.get("markdown")
        if data is None and markdown is not None:
            # Free-text sections keep their Markdown as a paragraphs block, so a
            # later regenerate/edit sees the same shape the background job stores.
            data = {"0": {"paragraphs": [markdown]}}
        ok = data is not None and outcome.get("error") is None
        if data is not None:
            data_by_key[section.key] = data
        generation.section_runs.create(
            key=section.key,
            heading=section.heading,
            order=order,
            status=STATUS_DONE if ok else "failed",
            data=data,
            html=outcome.get("html") or "",
            markdown=markdown or "",
            error=outcome.get("error") or "",
        )
    flags = _run_flags(template, data_by_key)
    TemplateGeneration.objects.filter(pk=generation.pk).update(
        checks=flags["flags"], unchecked_rules=flags["unchecked"]
    )
    return generation


def _assemble_html(template, result: dict) -> str:
    """Concatenate every section's HTML into one document body."""
    parts = []
    for section in template.sections.all():
        outcome = result.get("sections", {}).get(section.key) or {}
        body = outcome.get("html") or ""
        parts.append(_section_html(section.template_id, section.key, section.heading, body))
    return "".join(parts)


def _resolve_source(project: Project, *, text: str, vault_path: str) -> tuple[str, str] | str:
    """The source for a generation: pasted text or a vault file. Returns (text, name) or error."""
    if vault_path:
        from plane.utils import copilot_vault

        read = copilot_vault.vault_read_file(project, vault_path)
        if "error" in read and not read.get("text"):
            return read["error"]
        return read.get("text") or "", read.get("name") or vault_path
    if text and text.strip():
        from plane.utils.source_extraction import extract_text

        extracted, _truncated = extract_text(name="pasted-source.md", text=text)
        return extracted, "Pasted source"
    return "Give me a source: paste text, or name a vault file with vault_path."


# ---------------------------------------------------------------------------
# Write: create a document from a template + source
# ---------------------------------------------------------------------------


def create_document(user, slug: str, project: Project, args: dict) -> dict:
    """Generate every section and write it into a new or existing work item or page.

    ``target_kind`` is ``issue`` or ``page``. Without a ``target_id`` a new
    document of ``name`` is created; with one, the existing document's body is
    replaced. The run is stored so the sections can be regenerated or edited.
    """
    from plane.utils.ai_provider import AIProviderError, resolve_provider
    from plane.utils.content_validator import validate_html_content
    from plane.utils.template_generation import generate_document

    resolved = resolve_template(project, args.get("template_id") or args.get("template"))
    if isinstance(resolved, str):
        return {"error": resolved}
    template = resolved
    if not template.sections.exists():
        return {"error": "This template has no sections"}

    source = _resolve_source(project, text=args.get("text") or "", vault_path=args.get("vault_path") or "")
    if isinstance(source, str):
        return {"error": source}
    source_text, source_name = source

    try:
        provider = resolve_provider(user, task="sections")
        result = generate_document(provider, template, source_text)
    except AIProviderError as exc:
        return {"error": str(exc), "code": getattr(exc, "code", None)}

    html = _assemble_html(template, result)
    valid, message, clean_html = validate_html_content(html)
    if not valid:
        return {"error": f"Generated document rejected: {message}"}

    target_kind = args.get("target_kind") or "issue"
    target_id = args.get("target_id")
    target_issue, target_page = None, None

    from crum import set_current_user

    set_current_user(user)
    try:
        if target_kind == "page":
            if target_id:
                target_page = Page.objects.filter(pk=target_id, workspace=project.workspace).first()
                if target_page is None:
                    return {"error": "Page not found or access denied"}
                target_page.description_html = clean_html
                target_page.save(update_fields=["description_html", "updated_at"])
            else:
                name = args.get("name") or template.name
                target_page = Page.objects.create(
                    workspace=project.workspace, name=name, description_html=clean_html, owned_by=user
                )
                ProjectPage.objects.create(
                    project=project, page=target_page, workspace=project.workspace, created_by=user, updated_by=user
                )
            target_name = target_page.name
        else:
            name = args.get("name") or template.name
            if target_id:
                target_issue = Issue.issue_objects.filter(pk=target_id, project=project).first()
                if target_issue is None:
                    return {"error": "Work item not found or access denied"}
                target_issue.description_html = clean_html
                target_issue.save(update_fields=["description_html", "updated_at"])
            else:
                target_issue = Issue.objects.create(
                    project=project,
                    workspace=project.workspace,
                    name=name,
                    description_html=clean_html,
                    created_by=user,
                )
            target_name = target_issue.name
    finally:
        set_current_user(None)

    generation = _store_run(
        user,
        template,
        source_text,
        source_name,
        result.get("source_truncated", False),
        result=result,
        provider=provider,
        target_kind=TemplateGeneration.TARGET_PAGE if target_kind == "page" else TemplateGeneration.TARGET_ISSUE,
        target_issue=target_issue,
        target_page=target_page,
    )

    summary = _section_summary(template, result)
    failed = [s["key"] for s in summary["sections"] if s["error"]]
    return {
        "document": target_name,
        "kind": target_kind,
        "id": str(target_page.id if target_page else target_issue.id),
        "generation_id": str(generation.id),
        "sections": summary["sections"],
        "failed_sections": failed,
        "flags": list(generation.checks or []),
        "open_items": list(generation.open_items or []),
    }


def _section_summary(template, result: dict) -> dict:
    """A stable, ordered summary of each section's outcome."""
    summary = []
    for section in template.sections.all():
        outcome = result.get("sections", {}).get(section.key) or {}
        summary.append(
            {"key": section.key, "heading": section.heading, "error": outcome.get("error") or None}
        )
    return {"sections": summary}


# ---------------------------------------------------------------------------
# Regenerate one section
# ---------------------------------------------------------------------------


def regenerate_section(user, slug: str, project: Project, args: dict) -> dict:
    """Regenerate one section of a stored run from its source."""
    from plane.utils.ai_provider import AIProviderError, resolve_provider

    generation = _generation(project, args.get("generation_id"))
    if isinstance(generation, str):
        return {"error": generation}
    try:
        provider = resolve_provider(user, task="sections")
    except AIProviderError as exc:
        return {"error": str(exc), "code": getattr(exc, "code", None)}

    from plane.app.views.template_generation import regenerate_section as _regenerate

    payload, error, code = _regenerate(generation, args.get("section_key") or "", provider)
    if payload is None:
        return {"error": error or "Regeneration failed"}
    # Re-render the target document from the freshly regenerated sections.
    _apply_target(generation)
    return {**payload, "document": _rebuilt(generation)}


# ---------------------------------------------------------------------------
# Edit a card or a row in a stored run
# ---------------------------------------------------------------------------


def edit_block(user, slug: str, project: Project, args: dict, kind: str) -> dict:
    """Edit one card field or one table row cell in a section's stored data.

    ``kind`` is ``"card"`` (``card_id`` + ``field``) or ``"row"`` (``row_id``
    or ``row_index`` + ``column``). The section is re-rendered from its block
    schema and its flags re-run; nothing is auto-fixed.
    """
    from plane.utils.template_blocks import render_blocks

    generation = _generation(project, args.get("generation_id"))
    if isinstance(generation, str):
        return {"error": generation}
    section_key = args.get("section_key")
    row = generation.section_runs.filter(key=section_key).first()
    if row is None:
        return {"error": "Section not found in this run"}
    if row.data is None:
        return {"error": "This section has no data to edit"}

    section = generation.template.sections.filter(key=section_key).first()
    if section is None:
        return {"error": "This section is no longer in the template"}

    data = dict(row.data)
    blocks = [b for b in (section.blocks or []) if isinstance(b, dict)]
    value = args.get("value")
    if kind == "card":
        _edit_card(data, blocks, args.get("card_id"), args.get("field"), value)
    else:
        _edit_row(
            data,
            blocks,
            args.get("row_id"),
            args.get("row_index"),
            args.get("column"),
            value,
        )

    html = render_blocks(section.blocks or [], data)
    from django.utils import timezone

    generation.section_runs.filter(pk=row.pk).update(
        data=data, html=html, updated_at=timezone.now(), error="", status=STATUS_DONE
    )
    _refresh(generation)
    _apply_target(generation)
    return {
        "section": section_key,
        "kind": kind,
        "html": html,
        "flags": list(generation.checks or []),
    }


def _card_id(block: dict, index: int) -> str:
    """The code-assigned card id, matching what ``_render_cards`` writes."""
    prefix = block.get("id_prefix", "R")
    return f"{prefix}{index + 1}"


def _row_id(block: dict, index: int) -> str:
    prefix = block.get("row_id_prefix") or block.get("rowIdPrefix") or "R"
    return f"{prefix}{index + 1}"


def _edit_card(data: dict, blocks: list, card_id: str, field: str, value) -> None:
    """Set one field of one card (located by its code-assigned id)."""
    for key, payload in data.items():
        if not isinstance(payload, dict):
            continue
        cards = payload.get("cards")
        if not isinstance(cards, list):
            continue
        block = blocks[int(key)] if isinstance(key, str) and key.isdigit() and int(key) < len(blocks) else None
        if blocks and block is None:
            # Fall back to the first cards block when keys are not block indexes.
            block = next((b for b in blocks if b.get("type") == "cards"), None)
        for index, card in enumerate(cards):
            if not isinstance(card, dict):
                continue
            if card_id and _card_id(block or {}, index) != str(card_id):
                continue
            card[field] = value


def _edit_row(data: dict, blocks: list, row_id: str, index, column: str, value) -> None:
    """Set one cell of one table row (located by its code-assigned row id)."""
    for key, payload in data.items():
        if not isinstance(payload, dict):
            continue
        rows = payload.get("rows")
        if not isinstance(rows, list):
            continue
        block = blocks[int(key)] if isinstance(key, str) and key.isdigit() and int(key) < len(blocks) else None
        if blocks and block is None:
            block = next((b for b in blocks if b.get("type") == "table"), None)
        for rindex, row in enumerate(rows):
            if index is not None and isinstance(index, int):
                if rindex != index:
                    continue
            elif str(_row_id(block or {}, rindex)) != str(row_id):
                continue
            if isinstance(row, dict):
                row[column] = value


def _generation(project: Project, ref: str) -> TemplateGeneration | str:
    if not ref:
        return "A generation id is required"
    try:
        generation = TemplateGeneration.objects.filter(pk=ref, project=project).first()
    except Exception:
        generation = None
    if generation is None:
        return "Generation not found in this project"
    return generation


def _refresh(generation: TemplateGeneration) -> None:
    """Recompute flags and open items after a section edit."""
    from plane.utils.template_blocks import collect_open_items_across
    from plane.utils.template_rules import collect_flags

    done = {
        row.key: row.data
        for row in generation.section_runs.filter(status=STATUS_DONE)
        if row.data is not None
    }
    template_sections = [
        {"key": s.key, "heading": s.heading, "rules": s.rules or []} for s in generation.template.sections.all()
    ]
    flag_result = collect_flags(template_sections, done)
    block_sections = [
        {"key": s.key, "heading": s.heading, "blocks": s.blocks or []} for s in generation.template.sections.all()
    ]
    TemplateGeneration.objects.filter(pk=generation.pk).update(
        checks=flag_result["flags"],
        unchecked_rules=flag_result["unchecked"],
        open_items=collect_open_items_across(block_sections, done),
    )
    generation.refresh_from_db()


def _rebuild_html(generation: TemplateGeneration) -> str:
    parts = []
    for row in generation.section_runs.order_by("order"):
        parts.append(_section_html(generation.template_id, row.key, row.heading, row.html or ""))
    return "".join(parts)


def _apply_target(generation: TemplateGeneration) -> None:
    """Write the (possibly re-generated) document back to its target."""
    from plane.utils.content_validator import validate_html_content

    html = _rebuild_html(generation)
    valid, _message, clean = validate_html_content(html)
    if not valid:
        return
    if generation.target_page_id:
        Page.objects.filter(pk=generation.target_page_id).update(description_html=clean)
    elif generation.target_issue_id:
        Issue.issue_objects.filter(pk=generation.target_issue_id).update(description_html=clean)


def _rebuilt(generation: TemplateGeneration) -> dict:
    from plane.utils.content_validator import validate_html_content

    html = _rebuild_html(generation)
    _valid, _message, clean = validate_html_content(html)
    return {"html": clean}