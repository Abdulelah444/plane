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

Three writes, mirroring what the Templates UI offers on each surface:

* **Apply a template** (:func:`apply_template`) — the skeleton: the template's
  sections written as empty ``templateSection`` nodes into a new work item or
  page (with the full set of work-item fields, in the same call), or into an
  existing one with ``replace`` or ``append``. No source document is involved:
  this is the plain "create a work item from a template" the create modal does,
  including its auto-apply of the project's default template.
* **Fill from a document** (:func:`create_document`) — generate the sections
  from a source and write them in. On an existing document the sections land
  *in place*, so a skeleton applied earlier is filled where it stands and the
  content around it is left alone.
* **Convert an existing document into its template** (:func:`convert_to_template`)
  — the answer to "this does not follow our template". The source is the
  document's own description, every section is generated before anything is
  written (on the card), and one set of sections is written: the old text is
  replaced when everything landed, or kept below the converted sections under
  one "Previous description" heading when a section failed or content Markdown
  cannot carry (images, mentions, embeds, visual blocks) would be lost.
* **Regenerate / edit / flags** — the same section-level tools the UI's
  generation panel offers.

Every run is stored as a ``TemplateGeneration``, so "regenerate a section",
"edit a card or a row" and "list flags" act on the same stored source and
structured data whether the document was created from a skeleton or fully
generated. A run remembers *how* it wrote (``write_mode``): a whole-document run
rebuilds the description from its sections; a sections-only run only ever
touches the template's own ``templateSection`` nodes inside it.

Templates have a ``kind`` (``task`` for work items, ``page`` for pages, see
``ProjectTemplate``), and it is enforced here exactly as the UI filters every
surface by it: a page template can never be applied to a work item.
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
    TemplateGenerationSection,
)
from plane.db.models.template_generation import (
    JOB_DONE,
    STATUS_DONE,
    STATUS_FAILED,
    STATUS_PARTIAL,
    STATUS_WITH_CONTENT,
)
from plane.utils.template_sections_html import (
    STATUS_FILLED,
    is_untouched,
    merge,
    section_bodies,
    section_html,
    skeleton_html,
    splice_sections,
)


# ---------------------------------------------------------------------------
# Kind
# ---------------------------------------------------------------------------

#: What each template kind may be applied to. The UI passes ``kind="task"`` on
#: the work-item form and ``kind="page"`` on the page editor, and offers only
#: that kind's templates — the Copilot enforces the same rule server-side.
KIND_TARGETS = {
    ProjectTemplate.KIND_TASK: ("issue",),
    ProjectTemplate.KIND_PAGE: ("page",),
}
DEFAULT_KIND_FOR_TARGET = {"issue": ProjectTemplate.KIND_TASK, "page": ProjectTemplate.KIND_PAGE}
TARGET_LABEL = {"issue": "work item", "page": "page"}
KIND_LABEL = {ProjectTemplate.KIND_TASK: "work item", ProjectTemplate.KIND_PAGE: "page"}


def kind_for_target(target_kind: str) -> str:
    """The template kind that belongs on this target (``issue``/``page``)."""
    return DEFAULT_KIND_FOR_TARGET.get(normalize_target_kind(target_kind), ProjectTemplate.KIND_TASK)


def normalize_target_kind(value) -> str:
    """``task``/``work item``/``issue`` → ``issue``; anything page-ish → ``page``."""
    text = str(value or "").strip().lower()
    if text in ("page", "pages"):
        return "page"
    return "issue"


def target_for_kind(kind: str) -> str:
    """The target a template of this kind writes into."""
    return "page" if kind == ProjectTemplate.KIND_PAGE else "issue"


def wrong_kind_error(template: ProjectTemplate, target_kind: str) -> str:
    """A helpful refusal when a template's kind does not match the target."""
    kind = KIND_LABEL.get(template.kind, template.kind)
    target = TARGET_LABEL.get(normalize_target_kind(target_kind), target_kind)
    belongs = "work items" if template.kind == ProjectTemplate.KIND_TASK else "pages"
    return (
        f"“{template.name}” is a {kind} template, so it cannot be applied to a {target}. "
        f"{kind.capitalize()} templates apply to {belongs}; use one of this project's {kind} "
        f"templates, or omit template_id to use the default {kind} template."
    )


# ---------------------------------------------------------------------------
# Reads
# ---------------------------------------------------------------------------


def resolve_template(project: Project, ref: str, *, kind: Optional[str] = None) -> Optional[ProjectTemplate] | str:
    """A template by id or name, in this project, or an error sentence.

    Names are only unique per kind, so a bare name is matched within ``kind``
    first (when given) and otherwise across every kind; if the name exists for
    more than one kind the instruction says which to ask for.
    """
    if not ref:
        return "A template id or name is required"
    qs = ProjectTemplate.objects.filter(project=project, deleted_at__isnull=True).prefetch_related("sections")
    try:
        template = qs.filter(pk=ref).first()
    except Exception:
        template = None
    if template is None:
        matches = list(qs.filter(name__iexact=str(ref)))
        if kind:
            matches = [match for match in matches if match.kind == kind] or matches
        if len(matches) > 1:
            kinds = ", ".join(sorted(match.kind for match in matches))
            return f"There are several templates named “{ref}” ({kinds}). Say which kind you mean."
        template = matches[0] if matches else None
    if template is None:
        return f"There is no template “{ref}” in this project."
    return template


def default_template(project: Project, kind: str) -> Optional[ProjectTemplate]:
    """The project's default template of a kind, as the create modal auto-applies it.

    The UI picks ``is_default``; when a project has none, the first template of
    that kind is the next thing the picker would offer, so that is the fallback.
    """
    templates = ProjectTemplate.objects.filter(project=project, kind=kind, deleted_at__isnull=True).prefetch_related(
        "sections"
    )
    return templates.filter(is_default=True).first() or templates.order_by("sort_order", "name").first()


def resolve_for_target(project: Project, ref: Optional[str], target_kind: str) -> Optional[ProjectTemplate] | str:
    """The template a write should use for this target: named, or the default.

    Returns an error sentence for an unknown template or a wrong-kind one.
    """
    kind = kind_for_target(target_kind)
    if ref:
        resolved = resolve_template(project, ref, kind=kind)
        if isinstance(resolved, str):
            return resolved
        if resolved.kind != kind:
            return wrong_kind_error(resolved, normalize_target_kind(target_kind))
        return resolved
    template = default_template(project, kind)
    if template is None:
        return (
            f"This project has no {KIND_LABEL[kind]} template to apply. Create one in Templates, "
            "or ask for a template by name."
        )
    return template


def list_templates(project: Project, kind: Optional[str] = None) -> dict:
    """Every live template, with its sections summarised.

    ``kind`` narrows to one surface exactly as the UI's picker does, and each row
    carries a human ``kind_label`` so the model never confuses the two.
    """
    templates = ProjectTemplate.objects.filter(project=project, deleted_at__isnull=True).prefetch_related("sections")
    kinds_seen: set[str] = set()
    if kind in KIND_TARGETS:
        templates = templates.filter(kind=kind)
    rows = []
    for template in templates.order_by("kind", "sort_order", "name"):
        kinds_seen.add(template.kind)
        sections = list(template.sections.all())
        rows.append(
            {
                "id": str(template.id),
                "name": template.name,
                "kind": template.kind,
                "kind_label": KIND_LABEL.get(template.kind, template.kind),
                "applies_to": TARGET_LABEL[target_for_kind(template.kind)],
                "description": template.description or "",
                "is_default": template.is_default,
                "sections": [
                    {"key": section.key, "heading": section.heading, "source": section.source} for section in sections
                ],
                "section_count": len(sections),
            }
        )
    with_sections = [row for row in rows if row["section_count"]]
    payload = {
        "templates": rows,
        "count": len(rows),
        "defaults": {
            kind_key: next((row["name"] for row in rows if row["kind"] == kind_key and row["is_default"]), None)
            for kind_key in sorted(kinds_seen)
        },
    }
    if with_sections:
        # The next step in the flow, said plainly so the model offers it.
        payload["hint"] = (
            "apply_template creates a document with these sections empty (a skeleton) — no source "
            "needed; create_document_from_template fills them from a document."
        )
    return payload


def template_detail(project: Project, ref: str) -> dict:
    """One template in full: rules, and every section with its prompt and blocks.

    Built from the authoring view (``copilot_template_admin.template_view``) so
    a delete, add or reorder made through the authoring tools is what the next
    read — and the generation pipeline, which orders by ``order`` too — sees.
    """
    from plane.utils.copilot_template_admin import template_view

    resolved = resolve_template(project, ref)
    if isinstance(resolved, str):
        return {"error": resolved}
    return template_view(resolved)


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
# Targets
# ---------------------------------------------------------------------------


def _find_target(project: Project, target_kind: str, ref: str, user=None, slug: str = "", by_name: bool = False):
    """The existing work item or page a ``target_id`` (or ``identifier``) names.

    ``by_name`` also matches the document's title. It is off for the single
    document tools — a card names what it will write, so an id or identifier is
    what a caller must hold — and on for the bulk tool, where a person lists a
    set of pages by name.
    """
    from plane.utils.copilot._helpers import _resolve_issue, _resolve_page

    # The page helper resolves the project itself, so a real caller is needed for
    # a page; a background job creating its own document passes no user and only
    # ever addresses issues, which are scoped by the project directly.
    if target_kind == "page":
        if user is None or not slug:
            if not _is_uuid(ref):
                return None
            found = Page.objects.filter(pk=ref, workspace=project.workspace).first()
            return found
        if _is_uuid(ref):
            found = _resolve_page(user, slug, str(project.id), ref)
            if found is not None or not by_name:
                return found
        if not by_name:
            return None
        return (
            Page.objects.filter(workspace=project.workspace, workspace__slug=slug, name__iexact=str(ref).strip())
            .filter(project_pages__project=project, project_pages__deleted_at__isnull=True)
            .first()
        )
    found = _resolve_issue(user, slug, str(project.id), ref)
    if found is not None or not by_name:
        return found
    return Issue.issue_objects.filter(
        project_id=project.id, workspace__slug=slug, name__iexact=str(ref).strip()
    ).first()


def _is_uuid(value) -> bool:
    import uuid as _uuid

    try:
        _uuid.UUID(str(value))
    except (ValueError, AttributeError, TypeError):
        return False
    return True


def resolve_target(
    project: Project, target_kind: str, ref, *, user=None, slug: str = ""
) -> tuple[object | None, str | None]:
    """``(target, error)`` for an existing work item or page this project can see.

    A reference is tried as given (a UUID or an identifier), then as the name
    matches ``_find_target`` accepts, so a list of pages can be named the way a
    person names them. Every other caller hands over an id or an identifier,
    which the first lookup resolves.
    """
    if not ref:
        return None, f"A {TARGET_LABEL[target_kind]} id is required"
    target = _find_target(project, target_kind, ref, user, slug)
    if target is None:
        target = _find_target(project, target_kind, ref, user, slug, by_name=True)
    if target is None:
        return None, f"{TARGET_LABEL[target_kind].capitalize()} not found or access denied"
    return target, None


def existing_target(project: Project, target_kind: str, ref, *, user=None, slug: str = "") -> object | None:
    """The existing document, or ``None`` — never raises, for reads and previews."""
    if not ref:
        return None
    try:
        target = _find_target(project, target_kind, ref, user, slug)
    except Exception:  # noqa: BLE001 - a preview must never break the proposal
        return None
    return target


def target_is_empty(target) -> bool:
    return is_untouched(getattr(target, "description_html", ""))


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------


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
    write_mode: str = TemplateGeneration.WRITE_DOCUMENT,
    base_html: str = "",
) -> TemplateGeneration:
    """Persist a completed synchronous generation so regenerate/edit/flags work.

    Each section keeps its own outcome: ``done`` for a complete one, ``partial``
    for usable data still missing something (its data, HTML and error are kept),
    and ``failed`` with no data for one the model could not write — exactly the
    "still empty" state a later fill-from-document picks up. A section the run
    never reached (the provider refused the credentials) keeps its reason too, so
    "why is this empty?" is answerable from the run alone.
    """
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
        provider_label=getattr(provider, "label", "") or getattr(provider, "model", ""),
        model_name=getattr(provider, "model", ""),
        open_items=result.get("open_items") or [],
        write_mode=write_mode,
        base_html=base_html,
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
            data = {"0": {"paragraphs": [markdown]}} if markdown else None
        status = _outcome_status(outcome, data)
        if data is not None:
            data_by_key[section.key] = data
        error = outcome.get("error_text")
        if error is None:
            error = outcome.get("error")
        generation.section_runs.create(
            key=section.key,
            heading=section.heading,
            order=order,
            status=status,
            data=data,
            html=outcome.get("html") or "",
            markdown=markdown or "",
            error=error if isinstance(error, str) else "; ".join(str(item) for item in (error or [])),
            attempts=int(outcome.get("attempts") or 0),
            elapsed_ms=int(outcome.get("elapsed_ms") or 0),
        )
    flags = _run_flags(template, data_by_key)
    TemplateGeneration.objects.filter(pk=generation.pk).update(
        checks=flags["flags"], unchecked_rules=flags["unchecked"]
    )
    return generation


def _outcome_status(outcome: dict, data) -> str:
    """The stored status for one section's result: done, partial or failed."""
    if data is None:
        return STATUS_FAILED
    if outcome.get("status") == "partial" or outcome.get("error") or outcome.get("error_text"):
        return STATUS_PARTIAL
    return STATUS_DONE


def _store_skeleton_run(user, template, *, target_kind: str, target_issue=None, target_page=None, base_html=""):
    """Store a sections-only run for a skeleton, so it can be filled later.

    Every section starts ``queued`` with no data — the same shape the background
    job leaves a run in before a section is written, which is what "fill the
    empty sections" reads.
    """
    from plane.db.models import template_generation as tg

    generation = TemplateGeneration.objects.create(
        project=template.project,
        workspace=template.project.workspace,
        template=template,
        status=JOB_DONE,
        source_name="",
        target_kind=target_kind,
        target_issue=target_issue,
        target_page=target_page,
        write_mode=TemplateGeneration.WRITE_SECTIONS,
        base_html=base_html,
        created_by=user,
        updated_by=user,
    )
    for order, section in enumerate(template.sections.all()):
        generation.section_runs.create(
            key=section.key,
            heading=section.heading,
            order=order,
            status=tg.STATUS_QUEUED,
            data=None,
            html="",
        )
    return generation


def _assemble_html(template, result: dict) -> str:
    """Every section's node, one after another, as one document body."""
    parts = []
    for section in template.sections.all():
        outcome = result.get("sections", {}).get(section.key) or {}
        body = outcome.get("html") or ""
        parts.append(
            section_html(
                template.id,
                section.key,
                section.heading,
                body,
                status=STATUS_FILLED if body else "empty",
            )
        )
    return "".join(parts)


def _filled_node(template, section, html: str) -> str:
    return section_html(
        template.id,
        section.key,
        section.heading,
        html or "",
        status=STATUS_FILLED if html else "empty",
    )


def _resolve_source(
    project: Project, *, user=None, slug: str = "", text="", vault_path: str = "", attachment_id: str = ""
):
    """The source for a generation. Returns ``(text, name)`` or an error sentence.

    Three origins, the same three the UI accepts: pasted text, a vault file, and
    a document uploaded to the generation panel (here: a file attached to the
    chat, read through the same extractor the upload endpoint uses).
    """
    named = [
        name
        for name, present in (
            ("text", bool(text and str(text).strip())),
            ("vault_path", bool(vault_path)),
            ("attachment_id", bool(attachment_id)),
        )
        if present
    ]
    if len(named) > 1:
        return "Give one source: pasted text (text), a vault file (vault_path), or a chat attachment (attachment_id)."
    if vault_path:
        from plane.utils import copilot_vault

        read = copilot_vault.vault_read_file(project, vault_path)
        if "error" in read and not read.get("text"):
            return read["error"]
        return read.get("text") or "", read.get("name") or vault_path
    if attachment_id:
        from plane.utils import copilot_attachment

        asset = copilot_attachment.resolve(user, slug, attachment_id)
        if asset is None:
            return "That chat attachment could not be found. Attach the file again, or paste its text."
        content = copilot_attachment.read_bytes(asset)
        if content is None:
            return "The stored file could not be read. Attach it again, or paste its text."
        from plane.utils.source_extraction import ExtractionError, extract_text

        attributes = asset.attributes or {}
        name = attributes.get("name") or "attachment"
        try:
            extracted, _truncated = extract_text(name=name, data=content)
        except ExtractionError as exc:
            return exc.message
        return extracted, name
    if text and str(text).strip():
        from plane.utils.source_extraction import ExtractionError, extract_text

        try:
            extracted, _truncated = extract_text(name="pasted-source.md", text=str(text))
        except ExtractionError as exc:
            return exc.message
        return extracted, "Pasted source"
    return (
        "Give me a source to fill the sections from: paste text (text), name a vault file "
        "(vault_path), or attach a file to the chat (attachment_id)."
    )


def _extra_source(project: Project, *, user=None, slug: str = "", vault_path: str = "", attachment_id: str = ""):
    """A document the user added for the conversion, read as text.

    ``(text, name, error)``. The item's own description is never a parameter
    here: it is read from the item itself, so nothing can be paraphrased on the
    way in (OWNIT-132's invented rows came from a pasted source).
    """
    if not (vault_path or attachment_id):
        return "", "", None
    resolved = _resolve_source(
        project,
        user=user,
        slug=slug,
        vault_path=str(vault_path or "").strip(),
        attachment_id=str(attachment_id or "").strip(),
    )
    if isinstance(resolved, str):
        return "", "", resolved
    text, name = resolved
    return text, name, None


def read_permission_error(project: Project, user, slug: str = "") -> Optional[str]:
    """Why this person cannot write a project template's document, or ``None``.

    The same rule the template routes apply (ADMIN or MEMBER, never a guest),
    checked before any model call so a read-only guest never pays for one.
    """
    from plane.db.models import ProjectMember

    if user is None or getattr(user, "pk", None) is None:
        return "You need edit access to convert this document"
    role = (
        ProjectMember.objects.filter(workspace=project.workspace, project=project, member=user, is_active=True)
        .values_list("role", flat=True)
        .first()
    )
    if role is not None and role <= 5:
        return (
            "You have read-only access to this project, so you cannot change a description. "
            "Ask a project member to convert it."
        )
    return None


def _target_now(project, target_kind: str, target_id, *, user=None, slug: str = ""):
    """One existing document by id, for the acting user (routes through their access)."""
    from plane.utils.copilot._helpers import _resolve_issue, _resolve_page

    if target_kind == "page":
        if user is not None and slug:
            return _resolve_page(user, slug, str(project.id), str(target_id))
        return Page.objects.filter(pk=target_id, workspace=project.workspace).first()
    return _resolve_issue(user, slug, str(project.id), str(target_id))


# ---------------------------------------------------------------------------
# What Markdown cannot carry
# ---------------------------------------------------------------------------

#: What each kept element is called on the card.
PRESERVED_KINDS = {
    "image": "image",
    "attachment": "attachment",
    "mention": "mention",
    "embed": "embed",
    "block": "visual block",
}


def _preserved_label(element, kind: str) -> str:
    """A short, human name for one element that Markdown would drop."""
    if kind == "image":
        return (element.get("alt") or "").strip() or "an image"
    if kind == "mention":
        return (element.get_text() or "").strip() or "a mention"
    if kind == "attachment":
        text = element.get("data-name") or element.get("title") or element.get("href") or ""
        return str(text).strip() or "an attachment"
    if element.name == "a":
        return (element.get_text() or "").strip() or "a link"
    if element.name in ("iframe", "video", "audio"):
        return (element.get("title") or "").strip() or "an embed"
    if kind == "block":
        return (element.get("data-block-kind") or "").strip() or "a visual block"
    return (element.get_text() or "").strip() or kind


def preserved_content(html: Optional[str]) -> list[dict]:
    """The elements in ``html`` that a Markdown round trip would lose.

    ``markdown_of_html`` keeps headings, prose, lists and tables. Images,
    attachments, mentions, embeds (an ``<iframe>``, or a link to another Plane
    item or page) and visual data blocks are reduced to a caption or dropped —
    so they are listed here, and the original stays under "Previous description"
    whenever one of them is present.
    """
    if not html:
        return []
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    found: list[dict] = []
    seen: set[tuple[str, str]] = set()

    def add(element, kind: str) -> None:
        marker = (kind, str(element))
        if marker in seen:
            return
        seen.add(marker)
        found.append({"kind": kind, "label": _preserved_label(element, kind)})

    for element in soup.find_all(["img", "attachment"]):
        add(element, "image" if element.name == "img" else "attachment")
    for element in soup.find_all(attrs={"data-type": "mention"}):
        add(element, "mention")
    for element in soup.find_all(attrs={"data-block": True}):
        add(element, "block")
    for element in soup.find_all(["iframe", "video", "audio"]):
        add(element, "embed")
    for element in soup.find_all("a"):
        href = str(element.get("href") or "")
        if any(part in href for part in ("/issues/", "/pages/", "/projects/")):
            add(element, "embed")
    return found


# ---------------------------------------------------------------------------
# Write: convert an existing document into its template, in one approval
# ---------------------------------------------------------------------------

#: The label the user's chat notes carry in the source, and on the card.
CHAT_NOTES_LABEL = "Added by the user in chat"

#: The single heading the old description is kept under when anything is lost.
PREVIOUS_DESCRIPTION_HEADING = "Previous description"


def description_hash(html: Optional[str]) -> str:
    """A stable fingerprint of a description, for "did it change since the card?"."""
    import hashlib

    return hashlib.sha256((html or "").encode("utf-8")).hexdigest()


def _heading_key(text: str) -> str:
    """A heading's words only (no markup, case or punctuation), for matching."""
    import re

    plain = re.sub(r"[*_`~]+", "", str(text or ""))
    return re.sub(r"[^a-z0-9]+", "", plain.lower())


def _outline(markdown: str) -> list[dict]:
    """``[{"key", "name", "level", "body"}]`` for every heading in a document.

    A heading's body is its own text, from after the heading line to the next
    heading of the same or a higher level.
    """
    from plane.utils.copilot_text import _sections_of

    rows = []
    for heading in _sections_of(markdown or ""):
        body = (markdown or "")[heading["line_end"] : heading["end"]].strip()
        rows.append(
            {
                "key": _heading_key(heading["name"]),
                "name": heading["name"],
                "level": heading["level"],
                "body": body,
                "start": heading["start"],
                "end": heading["end"],
            }
        )
    return rows


def _row_named(rows: list[dict], heading: str) -> Optional[dict]:
    """The document's own outline row for a template heading, if it has one."""
    want = _heading_key(heading)
    return next((row for row in rows if row["key"] == want), None)


def _span_html(current: str, span: tuple[int, int]) -> str:
    """One section node of the document, as stored."""
    return current[span[0] : span[1]]


def _conversion_source(target, extra_text: str, extra_name: str, notes: str) -> str:
    """The item's own text, plus any added document and the user's chat notes.

    Each part is labelled with where it came from, so the model treats the
    user's remarks as remarks and never as the document's facts.
    """
    from plane.utils.copilot_text import markdown_of_html

    parts = ["From the document itself:\n" + (markdown_of_html(getattr(target, "description_html", "") or ""))]
    if extra_text.strip():
        parts.append(f"\nFrom {extra_name or 'an added document'}:\n{extra_text.strip()}")
    if notes.strip():
        parts.append(f"\n{CHAT_NOTES_LABEL}:\n{notes.strip()}")
    return "\n".join(parts)


def _generate_conversion(user, template, source: str, only: Optional[set], project):
    """Generate the template's sections once, before anything is written.

    Returns ``(result, provider, error)``. The provider is resolved once (an
    unconfigured model must fail the whole call, not half of it).
    """
    from plane.utils.ai_provider import AIProviderError, resolve_provider
    from plane.utils.template_generation import generate_document

    try:
        provider = resolve_provider(user, task="sections")
    except AIProviderError as exc:
        return None, None, str(exc)
    try:
        result = generate_document(provider, template, source, only=only, project=project, user=user)
    except AIProviderError as exc:
        return None, None, str(exc)
    return result, provider, None


def conversion_plan(user, slug: str, project: Project, args: dict) -> tuple[Optional[dict], Optional[str]]:
    """Everything a conversion would do, computed once: ``(plan, error)``.

    The plan is plain JSON, kept on the proposal so the write, the preview and
    the card all read the same decisions: which document, at which version
    (``before_hash``), which sections the document already answers, and what
    Markdown cannot carry.
    """
    from plane.utils.copilot_text import markdown_of_html

    target_kind = normalize_target_kind(args.get("target_kind"))
    ref = args.get("target_id") or args.get("identifier")
    if not ref:
        return None, f"Name the {TARGET_LABEL[target_kind]} to convert (target_kind + target_id)."
    template = resolve_for_target(project, args.get("template_id") or args.get("template"), target_kind)
    if isinstance(template, str):
        return None, template
    sections = list(template.sections.all())
    if not sections:
        return None, f"“{template.name}” has no sections to write."
    target, error = resolve_target(project, target_kind, ref, user=user, slug=slug)
    if error:
        return None, error
    current = getattr(target, "description_html", "") or ""
    if is_untouched(current):
        return None, (
            f"“{getattr(target, 'name', ref)}” has no description to convert. Write the empty "
            "sections with apply_template, then fill them with create_document_from_template."
        )

    from copy import deepcopy

    # The description is stored on the plan (the hash is checked against it, and
    # a document that vanished still lets the card say what it said). Two
    # independent copies go out, so no caller can ever alter what the write or
    # the undo snapshot reads.
    before = deepcopy(current)

    headings = [section.heading for section in sections]
    rows = _outline(markdown_of_html(current))
    keys = [section.key for section in sections]
    # A node of this very template is one of the template's sections already:
    # whatever it holds is what that section says (an empty skeleton node is an
    # empty section, and is never sent for again).
    from plane.utils.template_sections_html import find_section_spans

    spans = find_section_spans(current, template.id, keys)

    answered: dict = {}
    to_generate: list[str] = []
    for section in sections:
        # The document's own prose under this heading first: the person's words
        # are what the section says. Then a node of this very template, which is
        # that section already (an empty skeleton node stays an empty section).
        found = _row_named(rows, section.heading)
        if found is not None:
            answered[section.key] = {"heading": found["name"], "body": found["body"]}
        elif section.key in spans:
            answered[section.key] = {"heading": section.heading, "html": _span_html(current, spans[section.key])}
        else:
            to_generate.append(section.key)
    return {
        "template_id": str(template.id),
        "template_name": template.name,
        "template_kind": template.kind,
        "target_kind": target_kind,
        "target_id": str(target.id),
        "target_name": getattr(target, "name", "") or "",
        "identifier": _issue_identifier(target) if target_kind != "page" else "",
        "before": before,
        "before_hash": description_hash(before),
        "before_text": markdown_of_html(before),
        "headings": headings,
        "answered": answered,
        "generate": to_generate,
        "preserved": preserved_content(current),
    }, None


def _plan_text(plan: dict) -> str:
    from plane.utils.copilot_text import markdown_of_html

    return markdown_of_html(plan.get("before") or "")


def generation_for_plan(
    user, slug: str, project: Project, args: dict, plan: dict
) -> tuple[Optional[dict], str, Optional[str]]:
    """Generate a plan's sections from the item's own text: ``(result, source, error)``."""
    extra_text, extra_name, error = _extra_source(
        project,
        user=user,
        slug=slug,
        vault_path=str(args.get("vault_path") or "").strip(),
        attachment_id=str(args.get("attachment_id") or "").strip(),
    )
    if error:
        return None, "", error
    target = _target_now(project, plan["target_kind"], plan["target_id"], user=user, slug=slug)
    if target is not None:
        body = _conversion_source(target, "", "", "")
    else:
        # The document was read when the card was made; its text is on the plan.
        body = f"From the document itself:\n{_plan_text(plan)}"
    parts = [body]
    if extra_text.strip():
        parts.append(f"\nFrom {extra_name or 'an added document'}:\n{extra_text.strip()}")
    notes = str(args.get("notes") or "")
    if notes.strip():
        parts.append(f"\n{CHAT_NOTES_LABEL}:\n{notes.strip()}")
    source = "\n".join(parts)
    template = ProjectTemplate.objects.filter(project=project, pk=plan["template_id"]).first()
    if template is None:
        return None, "", "That template no longer exists in this project."
    only = set(plan.get("generate") or [])
    if not only:
        # Every section is answered by the document's own text; there is nothing
        # to ask the model, and nothing to pay for.
        return {"sections": {}, "open_items": [], "checks": [], "source_truncated": False}, source, None
    result, _provider, error = _generate_conversion(user, template, source, only, project)
    if error:
        return None, "", error
    return result, source, None


def _section_placeholders(html: str) -> list[str]:
    """The parts of a description a reader must not lose, as plain sentences."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    lines = []
    for image in soup.find_all("img"):
        alt = (image.get("alt") or "").strip()
        src = (image.get("src") or "").strip()
        lines.append(f"An image is kept above: {alt}" if alt else "An image is kept above.")
        if src:
            lines.append(src)
    for mention in soup.find_all(attrs={"data-type": "mention"}):
        lines.append(f"A mention is kept above: {(mention.get_text() or '').strip()}")
    for attachment in soup.find_all("attachment"):
        name = attachment.get("data-name") or attachment.get("href") or ""
        lines.append(f"An attachment is kept above: {name}")
    for block in soup.find_all(attrs={"data-block": True}):
        kind = block.get("data-block-kind") or "visual"
        lines.append(f"A {kind} block is kept above.")
    for element in soup.find_all(["iframe", "video", "audio"]):
        lines.append(f"An {element.get('title') or element.name} embed is kept above.")
    return lines


def _escape(text: str) -> str:
    import html as _html

    return _html.escape(str(text or ""))


def _previous_description(html: str) -> str:
    """The old description, marked so the editor keeps its media and nodes.

    Media cannot be reproduced from Markdown (an image URL, a mention id, a
    visual block's payload all live in attributes), so the original HTML stays
    inside an ``ai-section``: the editor has a safe representation for it that
    it round-trips exactly, and the heading above it is a plain ``<h1>`` so no
    template heading (always ``<h2>``) repeats at the same level.
    """
    placeholders = _section_placeholders(html)
    kept = "".join(f"<p>{_escape(line)}</p>" for line in placeholders)
    name = _escape(PREVIOUS_DESCRIPTION_HEADING)
    return (
        f"<h1>{name}</h1>"
        f'<ai-section data-section-key="previous-description" data-section-name="{name}" '
        f'data-status="filled">{kept}{html}</ai-section>'
    )


def replace_description(target, html: str, user) -> None:
    """Write a new description, and record the old one in version history.

    The version row is created before the overwrite, so "what did it say before
    the conversion?" is answerable from the item's history, not only from undo.
    """
    from crum import set_current_user
    from django.utils import timezone

    if target._meta.model_name == "issue":
        from plane.db.models import IssueDescriptionVersion

        IssueDescriptionVersion.objects.create(
            workspace_id=target.workspace_id,
            project_id=target.project_id,
            created_by_id=target.created_by_id,
            updated_by_id=target.updated_by_id,
            owned_by_id=user.id,
            last_saved_at=timezone.now(),
            issue_id=target.id,
            description_binary=target.description_binary,
            description_html=target.description_html,
            description_stripped=target.description_stripped,
            description_json=target.description_json or {},
        )

    from crum import get_current_user

    previous = get_current_user()
    set_current_user(user)
    try:
        target.description_html = html
        target.save(update_fields=["description_html", "updated_at"])
    finally:
        set_current_user(previous)


def _store_conversion_run(user, project, template, target, target_kind, plan, generated, source_text):
    """Store the converted run so regenerate / edit / flags act on the document.

    Each section's row is written from the same outcome the document was drawn
    from — never from an empty one: a section the document already answered is
    ``done`` (it is content, so a later fill never rewrites it), and a section
    that failed keeps the model's own reason ("The AI provider timed out.") even
    when it wrote nothing at all. ``restore_description`` re-splices a section of
    such a run in place (the run is sections-only).
    """
    from plane.utils.template_generation import nothing_to_fill

    sections = list(template.sections.all())
    entries = []
    data_by_key = {}
    for order, section in enumerate(sections):
        answered = (plan.get("answered") or {}).get(section.key)
        outcome = generated.get(section.key) if isinstance(generated.get(section.key), dict) else {}
        if answered is not None:
            node = _answered_node(template, section, answered)
            body = _node_body(node)
            error = ""
            # The run records outcomes ("done", "partial", "failed"), not the
            # node's fill state: a section read from the document is done.
            status = STATUS_DONE
        else:
            body = outcome.get("html") or ""
            data = outcome.get("data")
            if data is None and outcome.get("markdown"):
                # Free text keeps its answer as paragraphs, the same shape the
                # background job stores — so a section with words is not "failed".
                data = {"0": {"paragraphs": [outcome["markdown"]]}}
            error = _outcome_error(outcome)
            if not error and data is None:
                reason = nothing_to_fill({"heading": section.heading, "blocks": section.blocks or []})
                error = reason or "This section was not written; ask to convert again."
            status = outcome.get("status") or (STATUS_FAILED if data is None else STATUS_DONE)
            if data is not None:
                data_by_key[section.key] = data
        entries.append(
            {
                "key": section.key,
                "heading": section.heading,
                "order": order,
                "status": status,
                "data": None if answered is not None else outcome.get("data"),
                "html": body,
                "markdown": "" if answered is not None else (outcome.get("markdown") or ""),
                "error": error,
                "attempts": int(outcome.get("attempts") or 0),
                "elapsed_ms": int(outcome.get("elapsed_ms") or 0),
            }
        )

    flags = _run_flags(template, data_by_key)
    run_target = {
        "target_kind": TemplateGeneration.TARGET_PAGE if target_kind == "page" else TemplateGeneration.TARGET_ISSUE,
        "target_issue": target if target_kind != "page" else None,
        "target_page": target if target_kind == "page" else None,
    }
    _retire_previous_runs(project, template, target, target_kind)
    generation = TemplateGeneration.objects.create(
        project=template.project,
        workspace=template.project.workspace,
        template=template,
        status=JOB_DONE,
        source_text=source_text,
        source_name=f"{getattr(target, 'name', '') or 'Document'} (converted)",
        source_chars=len(source_text or ""),
        open_items=_open_items(sections, data_by_key),
        checks=flags["flags"],
        unchecked_rules=flags["unchecked"],
        write_mode=TemplateGeneration.WRITE_SECTIONS,
        created_by=user,
        updated_by=user,
        **run_target,
    )
    for entry in entries:
        generation.section_runs.create(**entry)
    return generation


def _outcome_error(outcome: dict) -> str:
    """One readable reason from a section's outcome (a list, a sentence, nothing)."""
    error = outcome.get("error_text") or outcome.get("error") or outcome.get("skip_reason")
    if isinstance(error, (list, tuple)):
        return "; ".join(str(part) for part in error if str(part).strip())
    return str(error or "")


def _open_items(sections, data_by_key: dict) -> list:
    from plane.utils.template_blocks import collect_open_items_across

    return collect_open_items_across(
        [{"key": section.key, "heading": section.heading, "blocks": section.blocks or []} for section in sections],
        data_by_key,
    )


def _section_node(template, section, html: str, *, done: bool = False) -> str:
    """One section as its ``templateSection`` node; ``done`` marks it filled.

    ``done`` is what a section the document already answered needs: its body is
    real content even when it is a single empty paragraph.
    """
    return section_html(
        template.id,
        section.key,
        section.heading,
        html or "",
        status=STATUS_FILLED if (done or html) else "empty",
    )


def _conversion_analysis(template, plan, generated) -> dict:
    """The three groups + what happens to the old text, from a plan and its result."""
    from plane.utils.template_generation import nothing_to_fill

    rows = []
    for section in template.sections.all():
        answered = plan.get("answered", {}).get(section.key)
        if answered is not None:
            rows.append(
                {
                    "key": section.key,
                    "heading": section.heading,
                    "status": "done",
                    "error": "",
                    "missing": [],
                    "kept_from_document": True,
                }
            )
            continue
        key = section.key
        outcome = generated.get(key)
        if not isinstance(outcome, dict):
            outcome = None
        if outcome is None:
            # A section the run never asked for. When its only block is a visual
            # the author did not mean, the reason is its own sentence, not
            # "was not written" (every path answers this the same way).
            reason = nothing_to_fill({"heading": section.heading, "blocks": section.blocks or []})
            status = "failed"
            error = reason or "This section was not written; ask to convert again."
            missing = [reason] if reason else []
            html = ""
        else:
            if outcome.get("data") is None and outcome.get("markdown"):
                # Free text keeps its answer as paragraphs (see _store_run).
                outcome = {**outcome, "data": {"0": {"paragraphs": [outcome["markdown"]]}}}
            status = outcome.get("status") or ("failed" if outcome.get("data") is None else "done")
            error = outcome.get("error_text") or ""
            missing = _missing_values(outcome)
            html = outcome.get("html") or ""
        rows.append(
            {
                "key": key,
                "heading": section.heading,
                "status": status,
                "error": error,
                "missing": missing,
                "html": html,
                "kept_from_document": False,
            }
        )
    groups = _three_groups(rows, [])
    preserved = list(plan.get("preserved") or [])
    keeps_old_text = bool(preserved) or bool(groups["partial"]) or bool(groups["failed"])
    return {"rows": rows, "groups": groups, "preserved": preserved, "keeps_old_text": keeps_old_text}


def conversion_preview(user, slug: str, project: Project, args: dict, plan: Optional[dict] = None) -> dict:
    """The card for a conversion: template, outcomes, before/after, what is kept.

    ``plan`` is the conversion's plan (with the generated sections) when the
    caller has one — the proposal that generated it. Without one, the plan is
    read from the document, for a card that has not generated yet.
    """
    payload = {"tool": "convert_to_template", "items": [], "count": 0, "sections": []}
    if not isinstance(plan, dict) or not plan.get("before_hash"):
        candidate = args.get("generated") if isinstance(args.get("generated"), dict) else args.get("conversion")
        if isinstance(candidate, dict) and candidate.get("before_hash"):
            plan = candidate
    if not isinstance(plan, dict) or not plan.get("before_hash"):
        computed, error = conversion_plan(user, slug, project, args)
        if error:
            payload["error"] = error
            return payload
        plan = computed
    template = ProjectTemplate.objects.filter(project=project, pk=plan["template_id"]).first()
    payload.update(
        {
            "template": plan["template_name"],
            "template_kind": plan["template_kind"],
            "identifier": plan.get("identifier") or plan.get("target_name") or "",
            "sections": plan["headings"],
            "count": len(plan["headings"]),
            "before": plan["before_text"],
            "preserved": plan["preserved"],
        }
    )
    if plan.get("preserved"):
        payload["keeps_old_text"] = True
        payload["keeps_old_text_under"] = PREVIOUS_DESCRIPTION_HEADING
        payload["replaces_content"] = False
    generated = plan.get("sections") if isinstance(plan.get("sections"), dict) else None
    if template is None or generated is None:
        # Generation has not run yet: the card can only say what it will keep.
        payload["after"] = plan["before_text"]
        return payload
    analysis = _conversion_analysis(template, plan, generated)
    groups = analysis["groups"]
    payload.update(
        {
            "filled": groups["filled"],
            "partial": groups["partial"],
            "failed": groups["failed"],
            "keeps_old_text": analysis["keeps_old_text"],
            "replaces_content": not analysis["keeps_old_text"],
            "kept_from_document": [row["heading"] for row in analysis["rows"] if row["kept_from_document"]],
            "open_items": list(generated.get("open_items") or []),
            "after": "\n".join(plan["headings"]),
        }
    )
    if analysis["keeps_old_text"]:
        payload["keeps_old_text_under"] = PREVIOUS_DESCRIPTION_HEADING
        if groups["failed"] or groups["partial"]:
            payload["summary"] = (
                f"{groups['summary']} The old text is kept below the converted sections under "
                f"“{PREVIOUS_DESCRIPTION_HEADING}”, so nothing is lost."
            )
        else:
            payload["summary"] = (
                f"All {len(plan['headings'])} sections are filled. Some content Markdown cannot carry is "
                f"kept below under “{PREVIOUS_DESCRIPTION_HEADING}”, so nothing is lost."
            )
    else:
        payload["summary"] = (
            f"All {len(plan['headings'])} sections are filled. The old text is replaced by the converted sections."
        )
    return payload


def convert_to_template(user, slug: str, project: Project, args: dict) -> dict:
    """Rewrite an existing document into its template, from its own text.

    "This does not follow our design document template" used to mean *append the
    empty sections below the old text, then fill them* — so every heading
    appeared twice. This writes one set of sections instead:

    * the source is the item itself (``markdown_of_html`` of its description),
      never a pasted copy; an extra document (``vault_path`` / ``attachment_id``)
      and the user's own chat ``notes`` are added, each labelled;
    * every section is generated **before** anything is written (the proposal
      hook keeps the generated sections on ``generated``), so approving does not
      pay for the model again;
    * when every section landed and nothing Markdown cannot carry would be lost,
      the description becomes the converted document; otherwise the old text is
      kept below the converted sections under one "Previous description"
      heading, so nothing is lost and no heading repeats at the same level;
    * a document that changed since the card was made is refused, and the answer
      offers to run again (``needs_rerun``).

    A document that already carries this template's sections is converted into
    one set: its own nodes are never copied a second time. A section the
    document answers under its heading keeps the person's words (its own prose,
    or a node of this template's body); whatever else the document held — the
    old prose, the skeleton's empty nodes — is only kept below, under one
    heading, when something in it would be lost, so no heading ever appears
    twice at the same level.
    """
    from plane.utils.content_validator import validate_html_content

    problem = read_permission_error(project, user, slug)
    if problem:
        return {"error": problem}

    plan = args.get("generated") if isinstance(args.get("generated"), dict) else None
    if plan is None or "before_hash" not in plan:
        plan = args.get("conversion") if isinstance(args.get("conversion"), dict) else None
    if plan is None or "before_hash" not in plan:
        plan, error = conversion_plan(user, slug, project, args)
        if error:
            return {"error": error}
        plan = {**plan}

    target_kind = plan["target_kind"]
    target = _target_now(project, target_kind, plan["target_id"], user=user, slug=slug)
    if target is None:
        return {"error": f"{TARGET_LABEL[target_kind].capitalize()} not found or access denied"}
    template = ProjectTemplate.objects.filter(project=project, pk=plan["template_id"]).first()
    if template is None:
        return {"error": "That template no longer exists in this project."}

    current = getattr(target, "description_html", "") or ""
    if description_hash(current) != plan["before_hash"]:
        return {
            "error": (
                "This document changed after the card was made, so converting it now would replace "
                "text nobody reviewed. Run convert_to_template again to see the change."
            ),
            "needs_rerun": True,
        }

    # A plan made while proposing carries its generated sections and the exact
    # source text, so approval calls no model at all; one made now generates.
    generated = plan.get("sections") if isinstance(plan.get("sections"), dict) else None
    source_text = plan.get("source_text") or ""
    if generated is None:
        result, source_text, error = generation_for_plan(user, slug, project, args, plan)
        if error:
            return {"error": error}
        generated = (result or {}).get("sections")

    if not isinstance(generated, dict):
        return {
            "error": (
                "The generated sections kept on this card are not usable. Run "
                "convert_to_template again to generate them."
            ),
            "needs_rerun": True,
        }
    written, analysis = _converted_document(template, target, plan, generated)
    valid, message, clean_html = validate_html_content(written)
    if not valid:
        return {"error": f"Generated document rejected: {message}"}
    clean_html = clean_html or written

    replace_description(target, clean_html, user)
    generation = _store_conversion_run(user, project, template, target, target_kind, plan, generated, source_text)

    groups = analysis["groups"]
    payload = {
        "document": getattr(target, "name", ""),
        "kind": target_kind,
        "template": template.name,
        "template_kind": template.kind,
        "id": str(target.id),
        "generation_id": str(generation.id),
        "summary": groups["summary"],
        "filled": groups["filled"],
        "partial": groups["partial"],
        "failed": groups["failed"],
        "failed_sections": groups["failed_sections"],
        "kept": groups["kept"],
        "old_text_replaced": True,
        "kept_from_document": [row["heading"] for row in analysis["rows"] if row["kept_from_document"]],
        "open_items": list(generation.open_items or []),
        "flags": list(generation.checks or []),
        "html": clean_html,
    }
    if analysis["keeps_old_text"]:
        payload["old_text_kept_under"] = PREVIOUS_DESCRIPTION_HEADING
    else:
        # A plan made earlier may have expected to keep it; the write did not.
        payload["old_text_kept_under"] = None
    if analysis["preserved"]:
        payload["preserved"] = analysis["preserved"]
    if target_kind != "page":
        payload["identifier"] = _issue_identifier(target)
    return payload


def _answered_body(markdown_body: str, heading: str) -> str:
    """A document section's own Markdown, as a section body."""
    from plane.utils.markdown_free_text import markdown_to_editor_html

    return markdown_to_editor_html(str(markdown_body or "").strip(), heading)


def _answered_node(template, section, answered: dict) -> str:
    """One section the document already answers, as its ``templateSection`` node.

    Prose is written as the section's body; a node of this template is kept with
    its own body (the heading is written once, by the section).
    """
    if answered.get("html"):
        body = _node_body(answered["html"])
    else:
        body = _answered_body(answered.get("body") or "", section.heading)
    done = _has_content(body)
    return _section_node(template, section, body, done=done)


def _node_body(node_html: str) -> str:
    """A section node's body (everything after its own heading)."""
    from plane.utils.template_sections_html import _body_of

    return _body_of(node_html) if node_html.startswith("<section") else node_html


def _converted_document(template, target, plan, generated) -> tuple[str, dict]:
    """The description a conversion writes, and what it decided."""
    analysis = _conversion_analysis(template, plan, generated)
    rows_by_key = {row["key"]: row for row in analysis["rows"]}
    nodes = {}
    for section in template.sections.all():
        row = rows_by_key[section.key]
        if row["kept_from_document"]:
            nodes[section.key] = _answered_node(template, section, plan["answered"][section.key])
        else:
            # A generated section is drawn exactly as far as its outcome says:
            # a "partial" answer is usable content, a "failed" or blank one is an
            # empty node, so a partial section never renders as a blank card.
            usable = row["status"] != "failed"
            nodes[section.key] = _section_node(
                template, section, (row.get("html") or "") if usable else "", done=usable and bool(row.get("html"))
            )
    # One set of sections, in template order — whether or not the document
    # already carried nodes of this template (which would otherwise be left
    # beside the new ones, so a heading appeared twice). Whatever else the
    # document said is only kept below, under one heading, when something in it
    # would be lost.
    written = "".join(nodes[section.key] for section in template.sections.all())
    current = getattr(target, "description_html", "") or ""
    if analysis["keeps_old_text"]:
        written += _previous_description(current)
    return written, analysis


# ---------------------------------------------------------------------------
# Write: apply a template (the skeleton)
# ---------------------------------------------------------------------------


def apply_template(user, slug: str, project: Project, args: dict) -> dict:
    """Write a template's sections, empty, into a new or existing document.

    This is the plain "create a document from a template": no source and no
    model call. ``target_kind`` is ``issue`` or ``page`` and must match the
    template's kind. Without a ``target_id`` a new document is created — a work
    item with the full field set of ``create_work_item`` (or a page), so one
    call is all it takes. With a ``target_id`` the sections are written into the
    existing document with ``mode`` — ``replace`` (only when the description is
    empty) or ``append`` (the default).

    The run is stored with no source, so a later
    ``create_document_from_template`` with this ``target_id`` fills the empty
    sections in place and the usual regenerate/edit/flags tools work on it.
    """
    from plane.utils.content_validator import validate_html_content

    target_kind = normalize_target_kind(args.get("target_kind"))
    template = resolve_for_target(project, args.get("template_id") or args.get("template"), target_kind)
    if isinstance(template, str):
        return {"error": template}
    if not template.sections.exists():
        return {"error": f"“{template.name}” has no sections to apply."}

    mode = str(args.get("mode") or "append").strip().lower()
    if mode not in ("replace", "append"):
        return {"error": 'mode must be "replace" or "append".'}
    target_id = args.get("target_id") or args.get("identifier")

    skeleton = skeleton_html(template)
    valid, message, clean_skeleton = validate_html_content(skeleton)
    if not valid:
        return {"error": f"Template sections rejected: {message}"}
    clean_skeleton = clean_skeleton or skeleton

    if target_id:
        return _apply_to_existing(args, project, template, target_kind, target_id, mode, clean_skeleton, slug, user)
    return _apply_to_new(args, project, template, target_kind, clean_skeleton, user)


def _apply_to_existing(args, project, template, target_kind, target_id, mode, clean_skeleton, slug, user):
    """Write the sections into an existing document, replace or append."""
    from plane.utils.content_validator import validate_html_content
    from plane.utils.template_sections_html import find_section_spans

    target, error = resolve_target(project, target_kind, target_id, user=user, slug=slug)
    if error:
        return {"error": error}
    current = target.description_html or ""
    already = find_section_spans(current, template.id, template.sections.values_list("key", flat=True))

    if mode == "replace":
        # Replacing a written description destroys it; an empty one has nothing
        # to destroy, and that is the UI's own rule for Replace vs Append.
        if not is_untouched(current):
            return {
                "error": (
                    "This description already has content, so it will not be replaced. "
                    'Use mode "append" to add the sections after it, or edit the description to '
                    "remove what you mean to drop first."
                ),
                "needs_mode": "append",
                "current_html": current,
            }
        written = clean_skeleton
    else:
        written = merge(current, clean_skeleton, "append")

    valid, message, clean_html = validate_html_content(written)
    if not valid:
        return {"error": f"Description rejected: {message}"}
    clean_html = clean_html or written

    from crum import set_current_user

    set_current_user(user)
    try:
        target.description_html = clean_html
        target.save(update_fields=["description_html", "updated_at"])
    finally:
        set_current_user(None)

    # Every skeleton run over the same template becomes this target's one run
    # (a second apply would otherwise leave two runs filling the same nodes).
    # The older runs are retired, never removed: history and any undo still see them.
    from django.utils import timezone

    TemplateGeneration.objects.filter(
        project=project,
        template=template,
        write_mode=TemplateGeneration.WRITE_SECTIONS,
        target_page=target if target_kind == "page" else None,
        target_issue=target if target_kind != "page" else None,
        deleted_at__isnull=True,
    ).update(deleted_at=timezone.now(), updated_at=timezone.now())
    generation = _store_skeleton_run(
        user,
        template,
        target_kind=TemplateGeneration.TARGET_PAGE if target_kind == "page" else TemplateGeneration.TARGET_ISSUE,
        target_issue=target if target_kind != "page" else None,
        target_page=target if target_kind == "page" else None,
        base_html=current,
    )
    name = getattr(target, "name", "")
    return {
        "document": name,
        "kind": target_kind,
        "mode": mode,
        "id": str(target.id),
        "template": template.name,
        "template_kind": template.kind,
        "generation_id": str(generation.id),
        "sections_written": [section.heading for section in template.sections.all()],
        "sections_already_present": [section.heading for section in template.sections.all() if section.key in already],
        "html": clean_html,
        "next": (
            "The sections are empty. Ask the user for a document and call create_document_from_template "
            f'with target_kind="{target_kind}" and target_id="{target.id}" to fill them in place.'
        ),
    }


def _apply_to_new(args, project, template, target_kind, clean_skeleton, user):
    """Create the document with the sections written in, in this one call."""

    name = str(args.get("name") or "").strip() or template.name
    if target_kind == "page":
        page, error = _create_page(project, name, clean_skeleton, user)
        if error:
            return {"error": error}
        generation = _store_skeleton_run(user, template, target_kind=TemplateGeneration.TARGET_PAGE, target_page=page)
        return {
            "document": page.name,
            "kind": "page",
            "mode": "template",
            "id": str(page.id),
            "template": template.name,
            "template_kind": template.kind,
            "generation_id": str(generation.id),
            "sections_written": [section.heading for section in template.sections.all()],
            "html": clean_skeleton,
        }

    issue, error = _create_issue(project, name, clean_skeleton, args.get("fields") or args, user)
    if error:
        return error
    generation = _store_skeleton_run(user, template, target_kind=TemplateGeneration.TARGET_ISSUE, target_issue=issue)
    result = {
        "document": issue.name,
        "kind": "issue",
        "mode": "template",
        "id": str(issue.id),
        "identifier": _issue_identifier(issue),
        "template": template.name,
        "template_kind": template.kind,
        "generation_id": str(generation.id),
        "sections_written": [section.heading for section in template.sections.all()],
        "html": clean_skeleton,
        "next": (
            "The sections are empty. Offer to fill them from a document (fill_empty_sections or "
            f'create_document_from_template with target_id="{issue.id}").'
        ),
    }
    for attribute, key in (("copilot_unresolved", "unresolved"), ("copilot_warnings", "warnings")):
        value = getattr(issue, attribute, None)
        if value:
            result[key] = value
    return result


def _issue_identifier(issue) -> str:
    from plane.utils.copilot._helpers import _issue_identifier as identifier

    return identifier(issue)


def _scalar_issue_fields(project, project_id, fields: dict) -> dict:
    """Validate the work-item scalar fields a create would write.

    Returns ``{"payload": …}`` or ``{"error": …}``. State, parent and estimate
    ids are only accepted when they are real rows of this project, exactly as
    ``create_work_item`` does; the rest are left to the serializer.
    """
    from plane.db.models import EstimatePoint, State

    payload: dict = {"priority": fields.get("priority") or "none"}
    state_id = fields.get("state_id")
    if state_id:
        if not State.objects.filter(pk=state_id, project_id=project_id).exists():
            return {"error": "State not found in this project"}
        payload["state_id"] = str(state_id)
    parent_id = fields.get("parent_id")
    if parent_id:
        if not Issue.issue_objects.filter(pk=parent_id, project_id=project_id).exists():
            return {"error": "Parent work item not found in this project"}
        payload["parent_id"] = str(parent_id)
    for date_field in ("start_date", "target_date"):
        if fields.get(date_field):
            payload[date_field] = fields[date_field]
    estimate_point = fields.get("estimate_point")
    if estimate_point:
        if not EstimatePoint.objects.filter(pk=estimate_point, estimate__project_id=project_id).exists():
            return {"error": "Estimate point not found in this project"}
        payload["estimate_point"] = str(estimate_point)
    return {"payload": payload}


def _resolve_issue_links(project_id, fields: dict) -> dict:
    """Assignees, labels, module and cycle, resolved to this project's rows."""
    from plane.utils.copilot._helpers import _resolve_label_objects, _resolve_member_ids

    resolved: dict = {"assignees": [], "labels": [], "problems": []}
    if fields.get("assignee_ids"):
        resolved["assignees"], problems = _resolve_member_ids(project_id, fields["assignee_ids"])
        resolved["problems"].extend(problems)
    if fields.get("label_ids"):
        labels, problems = _resolve_label_objects(project_id, fields["label_ids"])
        resolved["labels"] = [str(label.id) for label in labels]
        resolved["problems"].extend(problems)
    return resolved


def _create_issue(project, name: str, description_html: str, fields: dict, user) -> tuple[object | None, dict | None]:
    """Create one work item with the whole field set of ``create_work_item``."""
    from crum import set_current_user

    from plane.app.serializers import IssueCreateSerializer
    from plane.db.models import Cycle, CycleIssue, Module, ModuleIssue

    project_id = str(project.id)
    checked = _scalar_issue_fields(project, project_id, fields)
    if "error" in checked:
        return None, {"error": checked["error"]}
    links = _resolve_issue_links(project_id, fields)
    problems = links["problems"]

    payload = {
        "name": name[:255],
        "description_html": description_html or "<p></p>",
        "assignee_ids": links["assignees"],
        "label_ids": links["labels"],
        **checked["payload"],
    }
    serializer = IssueCreateSerializer(
        data=payload,
        context={
            "project_id": project_id,
            "workspace_id": str(project.workspace_id),
            "default_assignee_id": str(project.default_assignee_id) if project.default_assignee_id else None,
        },
    )
    if not serializer.is_valid():
        return None, {"error": "Invalid work item", "details": serializer.errors}

    set_current_user(user)
    try:
        issue = serializer.save()
    finally:
        set_current_user(None)

    # Module and cycle live in through models, so they are attached after the
    # item exists; a missing one is a warning, never a silent drop.
    warnings = []
    module_id = fields.get("module_id")
    if module_id:
        module = Module.objects.filter(pk=module_id, project_id=project_id).first()
        if module is None:
            warnings.append("Work item created, but the module was not found")
        else:
            ModuleIssue.objects.get_or_create(
                module=module, issue=issue, project_id=project_id, workspace_id=project.workspace_id
            )
    cycle_id = fields.get("cycle_id")
    if cycle_id:
        if Cycle.objects.filter(pk=cycle_id, project_id=project_id).exists():
            set_current_user(user)
            try:
                CycleIssue.objects.get_or_create(
                    cycle_id=cycle_id, issue=issue, project_id=project_id, workspace_id=project.workspace_id
                )
            finally:
                set_current_user(None)
        else:
            warnings.append("Work item created, but the cycle was not found")

    issue.copilot_unresolved = problems
    issue.copilot_warnings = warnings
    return issue, None


def _create_page(project, name: str, description_html: str, user) -> tuple[object | None, str | None]:
    from crum import set_current_user

    set_current_user(user)
    try:
        page = Page.objects.create(
            workspace=project.workspace,
            name=name[:255] or "Untitled",
            description_html=description_html,
            owned_by=user,
        )
        ProjectPage.objects.create(
            project=project, page=page, workspace=project.workspace, created_by=user, updated_by=user
        )
    finally:
        set_current_user(None)
    return page, None


def create_issue_with_sections(
    project, user, *, name: str, fields: dict, template
) -> tuple[object | None, dict | None]:
    """Create a work item whose description is a template's skeleton.

    Used by ``create_work_items``' ``template_id``, so creating fields +
    skeleton stays one call. Returns ``(issue, error)``.
    """
    from plane.utils.content_validator import validate_html_content

    skeleton = skeleton_html(template)
    valid, message, clean = validate_html_content(skeleton)
    if not valid:
        return None, {"error": f"Template sections rejected: {message}"}
    return _create_issue(project, name, clean or skeleton, fields, user)


# ---------------------------------------------------------------------------
# Write: create a document from a template + source
# ---------------------------------------------------------------------------


def create_document(user, slug: str, project: Project, args: dict) -> dict:
    """Generate every section from a source and write it into a new or existing document.

    ``target_kind`` is ``issue`` or ``page`` and must match the template's kind.
    Without a ``target_id`` a new document is created; with one, the sections
    are written *in place* — a skeleton applied earlier is filled where it
    stands and everything around it is kept — or appended to the description
    when it carries no sections of this template yet. The run is stored so the
    sections can be regenerated or edited.

    Only the sections that are empty (or missing) are generated when filling an
    existing document; ``all_sections: true`` regenerates every section.
    """
    from plane.utils.ai_provider import AIProviderError, resolve_provider
    from plane.utils.template_generation import generate_document

    target_kind = normalize_target_kind(args.get("target_kind"))
    template = resolve_for_target(project, args.get("template_id") or args.get("template"), target_kind)
    if isinstance(template, str):
        return {"error": template}
    if not template.sections.exists():
        return {"error": "This template has no sections"}

    mode = str(args.get("mode") or "append").strip().lower()
    if mode not in ("replace", "append"):
        return {"error": 'mode must be "replace" or "append".'}

    source = _resolve_source(
        project,
        user=user,
        slug=slug,
        text=args.get("text") or "",
        vault_path=str(args.get("vault_path") or "").strip(),
        attachment_id=str(args.get("attachment_id") or "").strip(),
    )
    if isinstance(source, str):
        return {"error": source}
    source_text, source_name = source

    target_id = args.get("target_id")
    target = None
    already: dict[str, str] = {}
    if target_id:
        target, error = resolve_target(project, target_kind, target_id, user=user, slug=slug)
        if error:
            return {"error": error}
        already = section_bodies(
            getattr(target, "description_html", "") or "",
            template.id,
            template.sections.values_list("key", flat=True),
        )

    """Which sections the model writes: everything for a new document, every
    section on an explicit "all_sections", and otherwise only the empty ones.
    """
    if target is None or args.get("all_sections"):
        to_generate = {section.key for section in template.sections.all()}
    else:
        to_generate = {section.key for section in template.sections.all() if not _has_content(already.get(section.key))}
        if not to_generate:
            return {
                "error": (
                    f"Every section of “{template.name}” on this document already has content. "
                    "Pass all_sections: true to regenerate them, or regenerate one section "
                    "(regenerate_template_section) or edit a card or row."
                ),
                "filled_sections": sorted(already),
            }

    # A partly filled section is worth another try (see fill_empty_sections) — but
    # never at the cost of a person's edit on the document itself.
    previous = _live_run(project, template, target, target_kind) if target is not None else None
    preserved = _kept_partial_keys(previous, template, to_generate, already, previous) if previous else set()
    for key in preserved:
        to_generate.discard(key)

    try:
        provider = resolve_provider(user, task="sections")
        # The project and the acting person are where a document too large to
        # inline is stored: this path has no stored run yet to read them from.
        result = generate_document(provider, template, source_text, only=to_generate, project=project, user=user)
    except AIProviderError as exc:
        return {"error": str(exc), "code": getattr(exc, "code", None)}

    if target is not None:
        return _fill_existing(
            user,
            project,
            template,
            target,
            target_kind,
            mode,
            result,
            source_text,
            source_name,
            provider,
            to_generate,
            preserved,
        )
    return _fill_new(user, project, template, target_kind, result, source_text, source_name, provider, args)


def _live_run(project, template, target, target_kind):
    """The document's current run for this template, or ``None``."""
    runs = TemplateGeneration.objects.filter(project=project, template=template, deleted_at__isnull=True)
    runs = runs.filter(target_page=target) if target_kind == "page" else runs.filter(target_issue=target)
    return runs.order_by("-created_at").first()


def _has_content(body_html: Optional[str]) -> bool:
    """Whether a section node's body carries real content (not just ``<p></p>``)."""
    if not body_html:
        return False
    from plane.utils.copilot_text import markdown_of_html

    return bool((markdown_of_html(body_html) or "").strip())


def _normalize_html(html: Optional[str]) -> str:
    """HTML with whitespace between tags collapsed, for "did a person change it?"."""
    import re

    return re.sub(r">\s+<", "><", str(html or "")).strip()


# ---------------------------------------------------------------------------
# The three outcomes: filled, partial, failed
# ---------------------------------------------------------------------------


def _outcome_sections(template, result: dict) -> list[dict]:
    """Every section's outcome, in template order, as the result payloads say."""
    rows = []
    for section in template.sections.all():
        outcome = result.get("sections", {}).get(section.key) or {}
        error_text = outcome.get("error_text")
        if error_text is None:
            error = outcome.get("error")
            error_text = "; ".join(str(item) for item in error) if isinstance(error, list) else (error or "")
        status = outcome.get("status") or ("failed" if outcome.get("data") is None else "done")
        rows.append(
            {
                "key": section.key,
                "heading": section.heading,
                "status": status,
                "data": outcome.get("data"),
                "html": outcome.get("html") or "",
                "missing": _missing_values(outcome),
                "error": error_text or "",
            }
        )
    return rows


def _missing_values(outcome: dict) -> list[str]:
    """What a partly blank section is still missing, as short readable lines."""
    raw = outcome.get("error") or []
    items = raw if isinstance(raw, (list, tuple)) else [raw]
    missing = []
    for item in items:
        text = str(item).strip()
        # "Row row 1 is missing "from" (From). Write a value, or …" -> the first sentence.
        sentence = text.split(". Write a value")[0].split(". Return the whole")[0].strip()
        if sentence:
            missing.append(sentence)
    return missing


def _three_groups(rows: list[dict], kept: list[str] | None = None) -> dict:
    """``filled`` / ``partial`` / ``failed`` (+ ``failed_sections``, ``summary``).

    ``filled`` is only the sections that are complete: attempted is never the same
    as filled. ``kept`` names sections left alone because they already had content.
    """
    filled = [row["heading"] for row in rows if row["status"] == "done"]
    partial = [
        {"key": row["key"], "heading": row["heading"], "missing": row["missing"] or [row["error"]]}
        for row in rows
        if row["status"] == "partial"
    ]
    failed = [
        {"key": row["key"], "heading": row["heading"], "error": row["error"] or "Not written."}
        for row in rows
        if row["status"] == "failed"
    ]
    kept = list(kept or [])
    attempted = len(filled) + len(partial) + len(failed)
    total = attempted + len(kept)
    if total == 0:
        summary = "Nothing was filled." if not kept else f"All {len(kept)} sections were kept."
    else:
        pieces = [f"{len(filled)} of {total} section{'s' if total != 1 else ''} filled"]
        if partial:
            pieces.append(f"{len(partial)} partly filled")
        if failed:
            pieces.append(f"{len(failed)} failed")
        summary = ", ".join(pieces) + "."
        if kept:
            summary += f" {len(kept)} kept as they were."
    return {
        "filled": filled,
        "partial": partial,
        "failed": failed,
        "failed_sections": [row["key"] for row in failed],
        "kept": kept,
        "summary": summary,
    }


def _short_result(groups: dict, rows: list[dict]) -> dict:
    """The short outcome keys, first in the payload so a shortened result keeps them."""
    return {
        "summary": groups["summary"],
        "filled": groups["filled"],
        "partial": groups["partial"],
        "failed": groups["failed"],
        "failed_sections": groups["failed_sections"],
        "kept": groups["kept"],
        "sections": [
            {"key": row["key"], "heading": row["heading"], "status": row["status"], "error": row["error"]}
            for row in rows
        ],
    }


def _auth_stop_message(result: dict) -> str | None:
    """A sentence when the provider refused the key, so the copilot says so plainly."""
    if result.get("stopped_by") != "provider":
        return None
    for outcome in (result.get("sections") or {}).values():
        if outcome.get("error_text"):
            return str(outcome["error_text"])
    return None


def _kept_partial_keys(generation, template, to_generate, already: dict[str, str], previous) -> set[str]:
    """Partial sections being retried that a person has since edited in the document.

    A partial section is worth another try, but not at the cost of work a person
    did: the section's current HTML is compared with the HTML the previous run
    stored, and any difference means it was edited by hand — so it is left alone.
    """
    kept: set[str] = set()
    if previous is None:
        return kept
    rows = {row.key: row for row in previous.section_runs.all()}
    for section in template.sections.all():
        row = rows.get(section.key)
        # Only a section the earlier run already tried: a completed one is not in
        # ``to_generate`` anyway, and a never-tried one has nothing to compare.
        if row is None or row.status not in (STATUS_PARTIAL, STATUS_FAILED):
            continue
        if section.key not in to_generate or not _has_content(already.get(section.key)):
            continue
        if _normalize_html(already.get(section.key)) != _normalize_html(row.html):
            kept.add(section.key)
    return kept


def _fill_existing(
    user,
    project,
    template,
    target,
    target_kind,
    mode,
    result,
    source_text,
    source_name,
    provider,
    to_generate,
    preserved=(),
):
    """Write generated sections into an existing document, in place."""
    from plane.utils.content_validator import validate_html_content

    current = getattr(target, "description_html", "") or ""
    keys = [section.key for section in template.sections.all()]
    rendered = {}
    for section in template.sections.all():
        if section.key not in to_generate:
            continue
        outcome = result.get("sections", {}).get(section.key) or {}
        rendered[section.key] = _filled_node(template, section, outcome.get("html") or "")
    if preserved:
        # These keep exactly the body the person wrote: splicing the node back
        # with its current content leaves their edit untouched.
        bodies = section_bodies(current, template.id, list(preserved))
        for section in template.sections.all():
            if section.key in bodies:
                rendered[section.key] = _filled_node(template, section, bodies[section.key])

    spans_before = section_bodies(current, template.id, keys)
    has_sections = bool(spans_before)
    sections_html = "".join(rendered.get(section.key) for section in template.sections.all())
    written, replaced, appended = sections_html, [], list(rendered)
    if has_sections:
        headings = {section.key: section.heading for section in template.sections.all()}
        written, replaced, appended = splice_sections(current, template.id, rendered, headings)
    elif mode == "replace":
        if not is_untouched(current):
            return {
                "error": (
                    "This description already has content and no sections of this template. "
                    'Use mode "append" to add the generated sections after it.'
                ),
                "needs_mode": "append",
            }
    else:
        written = merge(current, sections_html, "append")

    valid, message, clean_html = validate_html_content(written)
    if not valid:
        return {"error": f"Generated document rejected: {message}"}
    clean_html = clean_html or written

    from crum import set_current_user

    set_current_user(user)
    try:
        target.description_html = clean_html
        target.save(update_fields=["description_html", "updated_at"])
    finally:
        set_current_user(None)

    # One run per document: the previous run's sections are folded into this
    # one's, so regenerate/edit/flags act on the whole document's state and a
    # second fill never leaves two runs competing for the same nodes.
    previous_keys = _retire_previous_runs(project, template, target, target_kind)
    generation = _store_run(
        user,
        template,
        source_text,
        source_name,
        result.get("source_truncated", False),
        result=result,
        provider=provider,
        target_kind=TemplateGeneration.TARGET_PAGE if target_kind == "page" else TemplateGeneration.TARGET_ISSUE,
        target_issue=target if target_kind != "page" else None,
        target_page=target if target_kind == "page" else None,
        write_mode=TemplateGeneration.WRITE_SECTIONS,
        base_html="",
    )
    if previous_keys:
        _seed_untouched_sections(generation, template, to_generate | set(preserved), set(previous_keys))

    rows = _outcome_sections(template, result)
    handled = {row["key"] for row in rows if row["status"] != "skipped"} | set(preserved)
    kept = [section.heading for section in template.sections.all() if section.key not in handled]
    groups = _three_groups(rows, kept)
    payload = {
        "document": getattr(target, "name", ""),
        "kind": target_kind,
        "mode": mode,
        "id": str(target.id),
        "generation_id": str(generation.id),
    }
    payload.update(_short_result(groups, rows))
    if preserved:
        payload["kept_because_edited"] = [
            section.heading for section in template.sections.all() if section.key in preserved
        ]
    if message := _auth_stop_message(result):
        payload["stopped"] = message
    payload["replaced_in_place"] = [template.sections.get(key=key).heading for key in replaced]
    payload["appended"] = [template.sections.get(key=key).heading for key in appended]
    payload["flags"] = list(generation.checks or [])
    payload["open_items"] = list(generation.open_items or [])
    return payload


def _retire_previous_runs(project, template, target, target_kind) -> list[str]:
    """Soft-delete earlier runs for this document + template; return their section keys.

    A fill supersedes the run it builds on. Keeping one run per document means
    "regenerate", "edit a card" and "list flags" always name the live document's
    state instead of a stale earlier attempt.
    """
    from django.utils import timezone

    previous = TemplateGeneration.objects.filter(project=project, template=template, deleted_at__isnull=True)
    if target_kind == "page":
        previous = previous.filter(target_page=target)
    else:
        previous = previous.filter(target_issue=target)
    rows = list(previous)
    if not rows:
        return []
    keys = sorted({row.key for generation in rows for row in generation.section_runs.all()})
    previous.update(deleted_at=timezone.now(), updated_at=timezone.now())
    return keys


def _seed_untouched_sections(generation, template, to_generate: set[str], previously: set[str]) -> None:
    """Leave not-regenerated sections queued (still empty), so a later fill picks them up.

    Sections the previous run had filled stay out of ``to_generate`` only when
    they still carry content on the document — they are marked done-but-kept so
    a section list is honest about them, without re-running the model.
    """
    from django.utils import timezone

    for row in generation.section_runs.all():
        if row.key in to_generate or row.key not in previously:
            continue
        TemplateGenerationSection.objects.filter(pk=row.pk).update(status=STATUS_DONE, updated_at=timezone.now())
    generation.refresh_from_db()


def _fill_new(user, project, template, target_kind, result, source_text, source_name, provider, args):
    """Generate every section and write it into a new work item or page."""
    from plane.utils.content_validator import validate_html_content

    html = _assemble_html(template, result)
    valid, message, clean_html = validate_html_content(html)
    if not valid:
        return {"error": f"Generated document rejected: {message}"}

    name = str(args.get("name") or "").strip() or template.name
    if target_kind == "page":
        target_page, error = _create_page(project, name, clean_html, user)
        if error:
            return {"error": error}
        target_issue = None
    else:
        target_issue, error = _create_issue(project, name, clean_html, args.get("fields") or args, user)
        if error:
            return error
        target_page = None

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
        write_mode=TemplateGeneration.WRITE_DOCUMENT,
    )

    rows = _outcome_sections(template, result)
    groups = _three_groups(rows, [])
    payload = {
        "document": (target_page or target_issue).name,
        "kind": target_kind,
        "mode": "generated",
        "id": str((target_page or target_issue).id),
        "generation_id": str(generation.id),
    }
    payload.update(_short_result(groups, rows))
    if message := _auth_stop_message(result):
        payload["stopped"] = message
    payload["flags"] = list(generation.checks or [])
    payload["open_items"] = list(generation.open_items or [])
    if target_issue is not None:
        payload["identifier"] = _issue_identifier(target_issue)
        for attribute in ("copilot_unresolved", "copilot_warnings"):
            value = getattr(target_issue, attribute, None)
            if value:
                payload["unresolved" if attribute == "copilot_unresolved" else "warnings"] = value
    return payload


def _section_summary(template, result: dict) -> dict:
    """A stable, ordered summary of each section's outcome.

    Kept for callers that predate ``filled``/``partial``/``failed``: it reads the
    same section results, with each error as one readable sentence.
    """
    summary = []
    for row in _outcome_sections(template, result):
        summary.append(
            {
                "key": row["key"],
                "heading": row["heading"],
                "error": row["error"] or None,
                "status": row["status"],
                "missing": row["missing"],
            }
        )
    return {"sections": summary}


# ---------------------------------------------------------------------------
# Write: fill the empty sections of an applied skeleton (no new source)
# ---------------------------------------------------------------------------


def fill_empty_sections(user, slug: str, project: Project, args: dict) -> dict:
    """Fill a skeleton's empty sections from a source — the UI's "Fill from document".

    This is the one-step form of "apply, then fill": it uses the run an
    ``apply_template`` stored (by ``generation_id``) or the template applied to
    a document (by ``target_id``), so the model never has to know which run is
    current. The section set is the empty ones plus the partly filled ones (a
    second attempt may complete what the first left blank — but a partial section
    a person has edited on the document is kept exactly as they wrote it, and a
    new attempt that is no better never replaces what is there); a section that
    already has complete content is kept. The source may be pasted text, a vault
    file or a chat attachment, exactly as ``create_document_from_template``.
    """
    generation = None
    if args.get("generation_id"):
        found = _generation(project, args.get("generation_id"))
        if isinstance(found, str):
            return {"error": found}
        generation = found
    elif args.get("target_id"):
        target_kind = normalize_target_kind(args.get("target_kind"))
        template = resolve_for_target(project, args.get("template_id"), target_kind)
        if isinstance(template, str):
            return {"error": template}
        target, error = resolve_target(project, target_kind, args.get("target_id"), user=user, slug=slug)
        if error:
            return {"error": error}
        runs = TemplateGeneration.objects.filter(project=project, template=template, deleted_at__isnull=True)
        runs = runs.filter(target_page=target) if target_kind == "page" else runs.filter(target_issue=target)
        generation = runs.order_by("-created_at").first()
    if generation is None:
        return {
            "error": "There is no template applied here yet. Apply one first (apply_template), or create "
            "the document from a template and a source (create_document_from_template)."
        }
    return create_document(
        user,
        slug,
        project,
        {
            "template_id": str(generation.template_id),
            "target_kind": generation.target_kind,
            "target_id": str(generation.target_issue_id or generation.target_page_id),
            "text": args.get("text") or "",
            "vault_path": args.get("vault_path") or "",
            "attachment_id": args.get("attachment_id") or "",
            "mode": "append",
        },
    )


# ---------------------------------------------------------------------------
# Write: one template across many documents (one approval card)
# ---------------------------------------------------------------------------


#: How many documents a bulk apply names in its result before folding the rest
#: into a count. The card shows the count; the model gets the first rows.
BULK_NAMED = 10


def bulk_target_refs(user, slug: str, project: Project, args: dict) -> tuple[Optional[list], str]:
    """``(refs, error)``: every document a bulk template write names, in order.

    ``identifiers`` (and a single ``target_id``) merge with a ``scope`` — a saved
    view or the same filter object the bulk work-item tools take — through the
    shared ``_bulk_targets`` helper, so the two spellings behave identically and
    the scope also gets drift protection when the card is approved. Each
    reference is checked to exist in this project: a bulk write never applies to
    part of what was named, so the first unknown one is an error naming it.
    """
    from plane.utils.copilot._helpers import _bulk_targets

    explicit = args.get("identifiers") or []
    if not isinstance(explicit, list):
        explicit = [explicit]
    if args.get("target_id"):
        explicit = [args["target_id"], *explicit]
    error, refs = _bulk_targets(user, slug, str(project.id), {**args, "identifiers": list(explicit)})
    if error:
        return None, error
    target_kind = normalize_target_kind(args.get("target_kind"))
    label = TARGET_LABEL[target_kind]
    ordered, seen = [], set()
    for raw in refs:
        ref = str(raw or "").strip()
        if not ref:
            continue
        target, problem = resolve_target(project, target_kind, ref, user=user, slug=slug)
        if problem:
            # The helper's sentence starts with the label; put the reference first.
            return None, f"{label.capitalize()} “{ref}” {problem[0].lower() + problem[1:]}. Nothing was changed."
        if target.id in seen:
            continue
        seen.add(target.id)
        ordered.append(ref)
    return ordered, ""


def bulk_apply_template(user, slug: str, project: Project, args: dict) -> dict:
    """Write one template across many work items (or pages) — one approval card.

    "Apply the Design Document template to all 18 Tenancy items" is a single
    write: every target is named by ``identifiers`` or resolved from a ``scope``,
    the skeleton is written into each (``mode`` append by default, or replace a
    description that is empty), and ``fill`` generates the empty sections from
    one source document in the same call — the bulk twin of
    ``fill_empty_sections``.

    All-or-nothing: the write runs inside :func:`plane.utils.copilot.bulk.bulk_apply`,
    so the first document that fails rolls the whole batch back and the error
    names it. Each document gets its own stored run in the same transaction, so
    the regenerate/edit/flags tools act on any of them afterwards.

    Generated sections are returned under the ``generated`` key so the proposal
    keeps them: approving a card must not pay for the same model calls twice.
    """
    from plane.utils.copilot.bulk import bulk_apply
    from plane.utils.content_validator import validate_html_content
    from plane.utils.template_sections_html import section_bodies, splice_sections

    target_kind = normalize_target_kind(args.get("target_kind"))
    label = TARGET_LABEL[target_kind]
    template = resolve_for_target(project, args.get("template_id") or args.get("template"), target_kind)
    if isinstance(template, str):
        return {"error": template}
    if not template.sections.exists():
        return {"error": f"“{template.name}” has no sections to apply."}
    mode = str(args.get("mode") or "append").strip().lower()
    if mode not in ("replace", "append"):
        return {"error": 'mode must be "replace" or "append".'}

    refs, error = bulk_target_refs(user, slug, project, args)
    if error:
        return {"error": error}
    if not refs:
        return {"error": f"Nothing to apply “{template.name}” to: name {label}s or a scope."}

    fill = bool(args.get("fill"))
    source_text = source_name = ""
    raw_generated = args.get("generated") if fill else None
    if fill:
        source = _resolve_source(
            project,
            user=user,
            slug=slug,
            text=args.get("text") or "",
            vault_path=str(args.get("vault_path") or "").strip(),
            attachment_id=str(args.get("attachment_id") or "").strip(),
        )
        if isinstance(source, str):
            return {"error": source}
        source_text, source_name = source
        if isinstance(raw_generated, dict) and set(raw_generated) == set(refs):
            # Generated when the card was proposed: reuse it rather than asking
            # the model for every document a second time on approval.
            generated = raw_generated
        else:
            generated, error = _generate_for(user, template, refs, source_text)
            if error:
                return {"error": error}

    skeleton = skeleton_html(template)
    valid, message, clean_skeleton = validate_html_content(skeleton)
    if not valid:
        return {"error": f"Template sections rejected: {message}"}
    clean_skeleton = clean_skeleton or skeleton
    sections = list(template.sections.all())
    keys = [section.key for section in sections]
    headings = {section.key: section.heading for section in sections}

    from crum import get_current_user, set_current_user

    applied: list[dict] = []

    def write(ref):
        target, problem = resolve_target(project, target_kind, ref, user=user, slug=slug)
        if problem:
            raise ValueError(problem)
        current = getattr(target, "description_html", "") or ""
        if mode == "replace" and not is_untouched(current):
            raise ValueError('it already has a description, so mode "replace" would destroy it — use mode "append"')
        written = clean_skeleton if mode == "replace" else merge(current, clean_skeleton, "append")
        entry_groups: dict | None = None
        result = generated.get(ref) if fill else None
        if result is not None:
            rendered = {
                section.key: _filled_node(
                    template, section, (result.get("sections", {}).get(section.key) or {}).get("html") or ""
                )
                for section in sections
            }
            # A document that already carries nodes of this template fills them
            # where they stand; one that does not yet gets the skeleton just
            # written, with every section filled in.
            base = current if section_bodies(current, template.id, keys) else written
            written, _replaced, _appended = splice_sections(base, template.id, rendered, headings)
            rows = _outcome_sections(template, result)
            entry_groups = _three_groups(rows, [])

        ok, reason, clean_html = validate_html_content(written)
        if not ok:
            raise ValueError(f"its description was rejected: {reason}")
        previous = get_current_user()
        set_current_user(user)
        try:
            target.description_html = clean_html or written
            target.save(update_fields=["description_html", "updated_at"])
        finally:
            set_current_user(previous)

        run_target = {
            "target_kind": TemplateGeneration.TARGET_PAGE if target_kind == "page" else TemplateGeneration.TARGET_ISSUE,
            "target_issue": target if target_kind != "page" else None,
            "target_page": target if target_kind == "page" else None,
        }
        # One run per document, exactly as a single apply or fill leaves it.
        _retire_previous_runs(project, template, target, target_kind)
        if result is not None:
            generation = _store_run(
                user,
                template,
                source_text,
                source_name,
                bool(result.get("source_truncated")),
                result=result,
                provider=None,
                write_mode=TemplateGeneration.WRITE_SECTIONS,
                base_html="",
                **run_target,
            )
        else:
            generation = _store_skeleton_run(user, template, base_html=current, **run_target)
        applied.append(
            {
                "id": str(target.id),
                "name": getattr(target, "name", ""),
                "identifier": _issue_identifier(target) if target_kind != "page" else None,
                "generation_id": str(generation.id),
                "sections_written": keys,
                "sections_filled": (entry_groups or {}).get("filled", []),
            }
        )
        if entry_groups is not None:
            # The same three groups the single-document fill reports, per document:
            # a complete section is filled, a partly blank one is partial with what
            # is missing, and a failed one carries its reason.
            applied[-1].update(
                {
                    "summary": entry_groups["summary"],
                    "partial": entry_groups["partial"],
                    "failed": entry_groups["failed"],
                }
            )

    rollback = bulk_apply(list(refs), write, str, "apply the template")
    if rollback is not None:
        return rollback

    payload = {
        "template": template.name,
        "template_kind": template.kind,
        "kind": target_kind,
        "mode": mode,
        "count": len(applied),
        "documents": applied[:BULK_NAMED],
    }
    if len(applied) > BULK_NAMED:
        payload["more"] = len(applied) - BULK_NAMED
    if fill:
        payload["filled_from"] = source_name
        payload["filled"] = sum(len(entry["sections_filled"]) for entry in applied)
        # How the batch went across every document, short enough to survive a
        # shortened result: how many sections landed, how many are partly blank,
        # how many failed, and in which documents.
        partially_filled = sum(len(entry.get("partial") or []) for entry in applied)
        failed_count = sum(len(entry.get("failed") or []) for entry in applied)
        sections_word = "1 section" if payload["filled"] == 1 else f"{payload['filled']} sections"
        documents_word = "1 document" if len(applied) == 1 else f"{len(applied)} documents"
        summary = f"{sections_word} filled across {documents_word}"
        if partially_filled:
            summary += f", {partially_filled} partly filled"
        if failed_count:
            summary += f", {failed_count} failed"
        payload["summary"] = summary + "."
        payload["documents_with_failures"] = sum(1 for entry in applied if entry.get("failed"))
        payload["generated"] = generated
        # Per-document flags stay on each document's stored run (list_template_flags
        # reads them there); repeating them in this result would be per-batch noise.
        payload["documents_with_open_items"] = sum(1 for result in generated.values() if result.get("open_items"))
    return payload


def _generate_for(user, template, refs, source_text) -> tuple[dict, Optional[str]]:
    """Generate every target's sections from one source, before anything is written.

    The provider is resolved once (an unconfigured model must fail the whole
    call, not half of it) and one run per document is generated and kept as
    plain JSON, so a failure midway writes nothing either.
    """
    from plane.utils.ai_provider import AIProviderError, resolve_provider
    from plane.utils.template_generation import generate_document

    try:
        provider = resolve_provider(user, task="sections")
    except AIProviderError as exc:
        return {}, str(exc)
    generated: dict[str, dict] = {}
    try:
        for ref in refs:
            generated[ref] = generate_document(provider, template, source_text, project=template.project, user=user)
    except AIProviderError as exc:
        return {}, str(exc)
    return generated, None


# ---------------------------------------------------------------------------
# Regenerate one section
# ---------------------------------------------------------------------------


def regenerate_section(user, slug: str, project: Project, args: dict) -> dict:
    """Regenerate one section of a stored run from its source."""
    from plane.utils.ai_provider import AIProviderError, resolve_provider

    generation = _generation(project, args.get("generation_id"))
    if isinstance(generation, str):
        return {"error": generation}
    if not (generation.source_text or "").strip():
        return {
            "error": (
                "This run has no source document to regenerate from. Fill the sections first "
                "(create_document_from_template with this target), or edit the section directly "
                "with edit_template_card / edit_template_row."
            )
        }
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
        generation = TemplateGeneration.objects.filter(pk=ref, project=project, deleted_at__isnull=True).first()
    except Exception:
        generation = None
    if generation is None:
        return "Generation not found in this project"
    return generation


def _refresh(generation: TemplateGeneration) -> None:
    """Recompute flags and open items after a section edit."""
    from plane.utils.template_blocks import collect_open_items_across
    from plane.utils.template_rules import collect_flags

    # A partial section is content too, so its flags and open items count.
    done = {
        row.key: row.data
        for row in generation.section_runs.filter(status__in=STATUS_WITH_CONTENT)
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
    """The document rebuilt from the run's sections, in template order."""
    parts = []
    for row in generation.section_runs.order_by("order"):
        parts.append(
            section_html(
                generation.template_id,
                row.key,
                row.heading,
                row.html or "",
                status=STATUS_FILLED if row.html else "empty",
            )
        )
    return "".join(parts)


def _target_html(generation: TemplateGeneration, rebuilt: str) -> Optional[str]:
    """What the target should say after a section changed, or ``None`` to skip.

    Whole-document runs own the description: it is rebuilt from the sections.
    Sections-only runs (a skeleton, or a fill into one) only replace their own
    nodes in the target's current text — the rest of the description, written
    by a person or another run, is never touched.
    """
    if generation.write_mode != TemplateGeneration.WRITE_SECTIONS:
        return rebuilt
    if generation.target_page_id:
        current = Page.objects.filter(pk=generation.target_page_id).values_list("description_html", flat=True).first()
    elif generation.target_issue_id:
        current = (
            Issue.issue_objects.filter(pk=generation.target_issue_id).values_list("description_html", flat=True).first()
        )
    else:
        return None
    if current is None or is_untouched(current):
        return rebuilt
    nodes = {
        row.key: section_html(
            generation.template_id,
            row.key,
            row.heading,
            row.html or "",
            status=STATUS_FILLED if row.html else "empty",
        )
        for row in generation.section_runs.order_by("order")
    }
    headings = {row.key: row.heading for row in generation.section_runs.order_by("order")}
    return splice_sections(current, generation.template_id, nodes, headings)[0]


def _apply_target(generation: TemplateGeneration) -> None:
    """Write the (possibly re-generated) document back to its target."""
    from plane.utils.content_validator import validate_html_content

    html = _target_html(generation, _rebuild_html(generation))
    if html is None:
        return
    valid, _message, clean = validate_html_content(html)
    if not valid:
        return
    if generation.target_page_id:
        Page.objects.filter(pk=generation.target_page_id).update(description_html=clean)
    elif generation.target_issue_id:
        Issue.issue_objects.filter(pk=generation.target_issue_id).update(description_html=clean)


def _rebuilt(generation: TemplateGeneration) -> dict:
    from plane.utils.content_validator import validate_html_content

    html = _target_html(generation, _rebuild_html(generation)) or ""
    _valid, _message, clean = validate_html_content(html)
    return {"html": clean}


# ---------------------------------------------------------------------------
# Undo support
# ---------------------------------------------------------------------------


def _load_target(target_kind: str, target_id, *, archived: bool = False):
    """One document by id, regardless of who can now see it — for a restore.

    Undo has to put back what was written even if the editor has since lost the
    role that let them write it, so this is deliberately not permission-scoped:
    the caller is the copilot's undo endpoint, acting on a proposal the same
    person made.
    """
    if not target_id:
        return None
    if target_kind == "page":
        return Page.objects.filter(pk=target_id).first()
    queryset = Issue.objects.all() if archived else Issue.issue_objects
    return queryset.filter(pk=target_id).first()


def restore_description(target_kind: str, target_id, html: Optional[str]) -> bool:
    """Put a document's description back to ``html`` (``None`` restores nothing)."""
    if html is None:
        return False
    target = _load_target(target_kind, target_id, archived=True)
    if target is None:
        return False
    target.description_html = html
    target.save(update_fields=["description_html", "updated_at"])
    return True


def discard_generation(project: Project, generation_id) -> None:
    """Retire the run a write created, so nothing later acts on an undone document."""
    if not generation_id:
        return
    from django.utils import timezone

    TemplateGeneration.objects.filter(pk=generation_id, project=project).update(
        deleted_at=timezone.now(), updated_at=timezone.now()
    )


def current_description(target_kind: str, target_id) -> str:
    """A document's description as it stands now (``""`` when it cannot be read)."""
    target = _load_target(target_kind, target_id, archived=True)
    return (getattr(target, "description_html", "") or "") if target is not None else ""


def has_content(html: Optional[str]) -> bool:
    """Whether a description carries anything a Replace would destroy."""
    return not is_untouched(html)
