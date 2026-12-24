# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Run a template generation in the background, one section at a time.

The run row (``TemplateGeneration``) is the job's whole state: each section's
status, data and timing is written there as it lands, and the UI polls/streams
that. No HTTP request ever waits on the whole document, a slow local model cannot
trip a proxy timeout, and "Stop" only has to set a flag the worker checks between
sections.

Sections run in template order. Each one receives the template rules, its prompt,
its block schema, the source, and the *structured data* of the sections already
done, so later sections agree with earlier ones. ``collected`` sections run last,
by code.
"""

from __future__ import annotations

import threading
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
from plane.utils.template_blocks import collect_open_items_across, render_blocks
from plane.utils.template_generation import (
    MAX_SOURCE_CHARS,
    _attach_coverage,
    _attach_relations,
    _friendly_error,
    generate_free_text,
    generate_section,
)

# A run that has not been touched for this long is treated as abandoned.
STALE_AFTER_SECONDS = 900


def request_stop(generation: TemplateGeneration) -> None:
    """Ask a running job to stop after the section it is on."""
    TemplateGeneration.objects.filter(pk=generation.pk, status=JOB_RUNNING).update(status=JOB_STOPPED)


def start_generation(generation: TemplateGeneration, provider: ResolvedAIProvider) -> threading.Thread:
    """Start the worker for a prepared run and return its thread."""
    thread = threading.Thread(
        target=_run,
        args=(str(generation.pk), provider),
        name=f"template-generation-{generation.pk}",
        daemon=True,
    )
    thread.start()
    return thread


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


def _run(generation_id: str, provider: ResolvedAIProvider, manage_connections: bool = True) -> None:
    # A worker thread must not inherit a stale connection. A caller that owns the
    # connection (tests, a shared transaction) passes manage_connections=False.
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
                else:
                    outcome = generate_section(
                        provider,
                        {
                            "key": section.key,
                            "heading": section.heading,
                            "prompt": section.prompt,
                            "blocks": declared,
                            "rules": rules,
                            "allow_html": bool(getattr(template, "allow_html", False)),
                        },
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
                        # now, so what is stored is a reference (see 6/8).
                        data = _vault_large_documents(data, declared, generation, section)
                        html = render_blocks(declared, data)
                        markdown = ""
                    else:
                        html, markdown = "", ""
            except _VaultedDocumentError as exc:
                # The model produced a document that could not be stored where it
                # has to live: say so in words, not as an exception class name.
                log_exception(exc)
                data, html, markdown = None, "", ""
                error = str(exc) or "The document could not be saved to the Vault."
                attempts = 0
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
            {"key": section.key, "heading": section.heading, "rules": section.rules or []}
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


def _vault_large_documents(data: dict, declared: list, generation: TemplateGeneration, section) -> dict:
    """Store a too-large generated document in the Vault, leaving a reference.

    The section's data is what gets stored, so a large document has to be
    replaced *here* — before it is written — by the reference form
    (:mod:`plane.utils.copilot.document_storage`). A document the Vault refuses
    is left as source and the section is marked failed: a run must not report
    success while a visual it was asked for silently went missing.
    """
    from plane.utils.copilot import visuals

    if not isinstance(data, dict):
        return data
    # The run's author is the person the document is stored as. `created_by=user`
    # on create is *not* what records it (see `BaseModel.save`: under no current
    # user it stores NULL), so the acting user is what to trust — both `_run` and
    # the Copilot's synchronous path create section rows the same way. Without
    # either, there is nobody to store the file as, and the document is left as
    # source to fail the section's own size check rather than be written under a
    # guessed identity.
    from crum import get_current_user

    user = generation.created_by or get_current_user()
    project = generation.project
    if user is None or getattr(user, "pk", None) is None or project is None:
        return data
    out = dict(data)
    for key, payload in list(out.items()):
        if not isinstance(payload, dict):
            continue
        source = payload.get("html")
        if not isinstance(source, str) or not source.strip():
            continue
        block = declared[int(key)] if key.isdigit() and int(key) < len(declared) else {}
        block = block if isinstance(block, dict) else {}
        try:
            visual = visuals.build_payload(
                "html",
                html=source,
                caption=str(payload.get("caption") or payload.get("title") or block.get("title") or ""),
            )
            visual = visuals.split_large_document(
                visual,
                block_id=f"{section.key}-{key}",
                project=project,
                user=user,
            )
        except visuals.VisualError as error:
            raise _VaultedDocumentError(str(error)) from error
        if "ref" in visual:
            out[key] = {**payload, "ref": visual["ref"]}
            out[key].pop("html", None)
    return out


class _VaultedDocumentError(Exception):
    """A large document could not be stored; the section's data is unusable."""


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
