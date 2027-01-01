# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Run a template generation in the background, one section at a time.

The run row (``TemplateGeneration``) is the job's whole state: each section's
status, data and timing is written there as it lands, and the UI polls/streams
that. No HTTP request ever waits on the whole document, a slow local model cannot
trip a proxy timeout, and "Stop" only has to set a flag the worker checks between
sections.

The job runs in the app's Celery worker (``plane.template_generation.run``), not
a daemon thread, so a run survives an API restart. ``run_generation`` is the
shared entry point the task calls.

Sections run in template order. Each one receives the template rules, its prompt,
its block schema, the source, and the *structured data* of the sections already
done, so later sections agree with earlier ones. ``collected`` sections run last,
by code.
"""

from __future__ import annotations

import time

from django.db import close_old_connections

from plane.db.models import TemplateGeneration, TemplateGenerationSection
from plane.db.models.template_generation import (
    JOB_DONE,
    JOB_FAILED,
    JOB_RUNNING,
    JOB_STOPPED,
    STATUS_DONE,
    STATUS_FAILED,
    STATUS_GENERATING,
    STATUS_PARTIAL,
    STATUS_QUEUED,
    STATUS_STOPPED,
    STATUS_WITH_CONTENT,
)
from plane.utils.ai_provider import ResolvedAIProvider
from plane.utils.exception_logger import log_exception
from plane.utils.copilot.document_storage import is_inline
from plane.utils.template_blocks import collect_open_items_across, render_blocks
from plane.utils.template_generation import (
    MAX_SOURCE_CHARS,
    _attach_coverage,
    _attach_relations,
    _friendly_error,
    discard_stored,
    generate_free_text,
    generate_section,
    nothing_to_fill,
    section_for_model,
    store_large_documents,
)

# A run that has not been touched for this long is treated as abandoned.
STALE_AFTER_SECONDS = 900

#: What a section says when it has a large document and nobody to store it as.
_NO_ONE_TO_STORE = (
    "This document is larger than 64 KB, so it belongs in the project Vault, and it was not saved "
    "there because this run has no person to store it under."
)


def request_stop(generation: TemplateGeneration) -> None:
    """Ask a running job to stop after the section it is on."""
    TemplateGeneration.objects.filter(pk=generation.pk, status=JOB_RUNNING).update(status=JOB_STOPPED)


def start_generation(
    *,
    project,
    template,
    source_text: str,
    source_name: str,
    source_truncated: bool,
    target_kind: str,
    target_issue=None,
    target_page=None,
    draft_html: str = "",
    draft_title: str = "",
    provider=None,
    user=None,
) -> TemplateGeneration:
    """Create a run, prepare its sections and enqueue the background job.

    The one way a generation starts, shared by the window's endpoint and the
    Copilot's template tools, so there is exactly one code path for generation.
    Returns the run (status ``pending``) once the worker is enqueued; raises
    ``RuntimeError`` when the worker cannot be enqueued, after marking the run
    failed so it never looks "still running".
    """
    from plane.db.models import TemplateGeneration as TG

    generation = TG.objects.create(
        project=project,
        workspace=project.workspace,
        template=template,
        source_text=source_text,
        source_name=source_name,
        source_chars=len(source_text),
        source_truncated=source_truncated,
        target_kind=target_kind,
        target_issue=target_issue,
        target_page=target_page,
        draft_html=draft_html,
        draft_title=draft_title,
        provider_label=(getattr(provider, "label", "") or getattr(provider, "model", "")) if provider else "",
        model_name=getattr(provider, "model", "") if provider else "",
        created_by=user,
        updated_by=user,
    )
    prepare_sections(generation)
    try:
        from plane.bgtasks.template_generation_task import run_template_generation

        run_template_generation.delay(str(generation.pk))
    except Exception as exc:  # a worker that cannot be enqueued is reported, not silent
        log_exception(exc)
        TG.objects.filter(pk=generation.pk).update(status=JOB_FAILED, error=str(exc)[:300])
        raise RuntimeError("The generation job could not start.") from exc
    generation.refresh_from_db()
    return generation


def _stopped(generation_id: str) -> bool:
    """A stop request flips the run's status; the worker checks between sections."""
    current = TemplateGeneration.objects.filter(pk=generation_id).values_list("status", flat=True).first()
    return current == JOB_STOPPED


def prepare_sections(generation: TemplateGeneration) -> list[TemplateGenerationSection]:
    """Create one row per template section, in run order (generated first, collected last)."""
    generation.section_runs.all().delete()
    sections = list(generation.template.sections.all())
    generated = [section for section in sections if section.source != "collected"]
    collected = [section for section in sections if section.source == "collected"]
    rows = []
    for order, section in enumerate(generated + collected):
        rows.append(
            TemplateGenerationSection.objects.create(
                generation=generation,
                key=section.key,
                heading=section.heading,
                order=order,
                status=STATUS_QUEUED,
            )
        )
    return rows


def run_generation(generation_id: str, provider: ResolvedAIProvider, manage_connections: bool = True) -> None:
    """Run a prepared generation to completion, one section at a time.

    Called by the Celery task (``plane.template_generation.run``), which
    re-resolves the provider from the run's author. A worker process must not
    inherit a stale connection; a caller that owns the connection (tests, a
    shared transaction) passes ``manage_connections=False``.
    """
    if manage_connections:
        close_old_connections()
    try:
        generation = TemplateGeneration.objects.select_related("template", "workspace", "project").get(pk=generation_id)
        TemplateGeneration.objects.filter(pk=generation.pk).update(
            status=JOB_RUNNING,
            provider_label=getattr(provider, "label", "") or provider.model,
            model_name=provider.model,
        )

        source = generation.source_text or ""
        template = generation.template
        rules = template.rules or ""
        sections = {section.key: section for section in template.sections.all()}
        data_by_key: dict = {}
        ordered = list(generation.section_runs.order_by("order"))

        for row in ordered:
            if _stopped(generation.pk):
                TemplateGenerationSection.objects.filter(generation=generation, status=STATUS_QUEUED).update(
                    status=STATUS_STOPPED
                )
                TemplateGeneration.objects.filter(pk=generation.pk).update(status=JOB_STOPPED)
                return

            section = sections.get(row.key)
            if section is None:
                TemplateGenerationSection.objects.filter(pk=row.pk).update(
                    status=STATUS_FAILED, error="This section no longer exists in the template."
                )
                continue

            TemplateGenerationSection.objects.filter(pk=row.pk).update(status=STATUS_GENERATING)
            started = time.monotonic()
            declared = section.blocks or []
            # The same settings in every path: one helper builds the section.
            plain_section = {**section_for_model(template, section), "source": section.source}
            try:
                if section.source == "collected":
                    data, html, markdown, error, attempts = _collected(section, rows=ordered, data_by_key=data_by_key)
                elif not declared:
                    outcome = generate_free_text(
                        provider,
                        {"key": section.key, "heading": section.heading, "prompt": section.prompt, "rules": rules},
                        source,
                        dict(data_by_key),
                    )
                    markdown = outcome.get("markdown") or ""
                    error = outcome.get("error")
                    from plane.utils.markdown_free_text import markdown_to_editor_html

                    data = {"0": {"paragraphs": [markdown]}} if markdown else None
                    html = markdown_to_editor_html(markdown, section.heading) if markdown else ""
                    attempts = 1
                elif nothing_to_fill(plain_section):
                    # Every block is a visual the author turned off: there is
                    # nothing to fill, and the reason is the whole answer.
                    data, html, markdown = None, "", ""
                    error = nothing_to_fill(plain_section)
                    attempts = 0
                    # Nothing was generated, so nothing is kept as content for
                    # later sections or as a partial outcome.
                    TemplateGenerationSection.objects.filter(pk=row.pk).update(
                        status=STATUS_FAILED,
                        data=None,
                        html="",
                        markdown="",
                        error=error,
                        attempts=0,
                        elapsed_ms=int((time.monotonic() - started) * 1000),
                    )
                    continue
                else:
                    outcome = generate_section(
                        provider,
                        plain_section,
                        source,
                        dict(data_by_key),
                    )
                    data = outcome.get("data")
                    error = "; ".join(outcome.get("error") or []) or None
                    attempts = outcome.get("attempts") or 0
                    if data is not None:
                        data = _attach_coverage(declared, data)
                        data = _attach_relations(declared, data, section.heading)
                        # A document too large to inline is written to the Vault
                        # now, so what is stored is a reference (see 6/8). The one
                        # shared step: the synchronous fill and regenerate use it too.
                        data, stored, storage_errors = store_large_documents(
                            data, declared, section, project=generation.project, user=_author(generation)
                        )
                        render_errors: list[str] = []
                        html = render_blocks(declared, data, section=plain_section, errors=render_errors)
                        markdown = ""
                        if storage_errors:
                            if any(
                                not is_inline(item.get("html") or "")
                                for item in data.values()
                                if isinstance(item, dict)
                            ):
                                # A document this section keeps as source instead
                                # of a reference was meant for the Vault: the run
                                # knows nobody to store it as, and says so.
                                storage_errors = [*storage_errors, _NO_ONE_TO_STORE]
                            error = "; ".join(part for part in (error, *storage_errors) if part)
                        if render_errors:
                            # A visual that cannot be drawn never leaves the
                            # section looking done: it fails, in words, and a
                            # document it already stored is removed again.
                            undrawable = "; ".join(render_errors)
                            kept = _discard(stored, generation)
                            error = "; ".join(
                                part
                                for part in (
                                    error,
                                    undrawable,
                                    f"Stored documents could not be removed from the Vault: {', '.join(kept)}."
                                    if kept
                                    else "",
                                )
                                if part
                            )
                            data = None
                    else:
                        html, markdown = "", ""
            except Exception as exc:  # one section failing must never kill the run
                log_exception(exc)
                data, html, markdown = None, "", ""
                # A plain sentence, never the exception's own message (which can
                # echo the API key or the request); the class stays for logs.
                reason, _kind = _friendly_error(exc)
                error = reason
                attempts = 0

            elapsed = int((time.monotonic() - started) * 1000)
            if error or data is None:
                # A partial section keeps its data and stores the errors with it;
                # only a section with no data at all is a plain failure.
                TemplateGenerationSection.objects.filter(pk=row.pk).update(
                    status=STATUS_PARTIAL if data is not None else STATUS_FAILED,
                    data=data,
                    html=html,
                    markdown=markdown,
                    error=error or "Generation failed",
                    attempts=attempts,
                    elapsed_ms=elapsed,
                )
                if data is not None:
                    # A partial section is content: later sections, flags and open
                    # items read it exactly as they read a complete one.
                    data_by_key[section.key] = data
                continue

            data_by_key[section.key] = data
            TemplateGenerationSection.objects.filter(pk=row.pk).update(
                status=STATUS_DONE,
                data=data,
                html=html,
                markdown=markdown,
                error="",
                attempts=attempts,
                elapsed_ms=elapsed,
            )

        # Whole-run results, recomputed from what landed.
        done_rows = {
            row.key: row.data
            for row in TemplateGenerationSection.objects.filter(generation=generation, status__in=STATUS_WITH_CONTENT)
            if row.data is not None
        }
        template_sections = [
            {"key": section.key, "heading": section.heading, "blocks": section.blocks or []}
            for section in template.sections.all()
        ]
        # Flags: pointers for a person to judge, plus the rules that could not be
        # run. They never block, change or fix anything.
        from plane.utils.template_rules import collect_flags

        rule_sections = [
            {
                "key": section.key,
                "heading": section.heading,
                "rules": section.rules or [],
                "blocks": section.blocks or [],
            }
            for section in template.sections.all()
        ]
        flag_result = collect_flags(rule_sections, done_rows)
        TemplateGeneration.objects.filter(pk=generation.pk).update(
            status=JOB_DONE,
            open_items=collect_open_items_across(template_sections, done_rows),
            checks=flag_result["flags"],
            unchecked_rules=flag_result["unchecked"],
        )
    except Exception as exc:
        log_exception(exc)
        try:
            TemplateGeneration.objects.filter(pk=generation_id).update(status=JOB_FAILED, error=str(exc)[:500])
        except Exception:
            pass
    finally:
        if manage_connections:
            close_old_connections()


def _author(generation: TemplateGeneration):
    """The person a generated document is stored as, or ``None`` when unknown.

    The run's author is the person the document is stored as. `created_by=user`
    on create is *not* what records it (see `BaseModel.save`: under no current
    user it stores NULL), so the acting user is what to trust too. Without either
    there is nobody to store the file as, and nothing is written under a guess.
    """
    from crum import get_current_user

    user = generation.created_by or get_current_user()
    return user if getattr(user, "pk", None) is not None else None


def _discard(stored, generation: TemplateGeneration) -> list[str]:
    """Remove documents a failed section was stored as, and log what stayed."""
    if not stored:
        return []
    kept = discard_stored(stored, project=generation.project, user=_author(generation))
    if kept:
        log_exception(RuntimeError(f"Stored documents could not be removed from the Vault: {', '.join(kept)}"))
    return kept


def _collected(section, rows, data_by_key):
    """Build a collected section by code from the sections already generated."""
    template_sections = [{"key": row.key, "heading": row.heading} for row in rows]
    open_rows = collect_open_items_across(template_sections, data_by_key)
    if getattr(section, "collector", "open_items") == "checks":
        # The checks strip is filled by the caller once every section is known.
        data = {"0": {"problems": []}}
        return data, render_blocks(section.blocks or [], data), "", None, 0

    payload = {"rows": [{"question": item["question"], "section": item.get("section", "")} for item in open_rows]}
    data = {"0": payload}
    return data, render_blocks(section.blocks or [{"type": "open_items"}], data), "", None, 0


def source_truncated(generation: TemplateGeneration) -> bool:
    return len(generation.source_text or "") > MAX_SOURCE_CHARS
