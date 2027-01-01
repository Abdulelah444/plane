# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

import json
import time

from django.http import StreamingHttpResponse
from django.utils import timezone
from rest_framework import status
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.negotiation import BaseContentNegotiation
from rest_framework.renderers import BaseRenderer
from rest_framework.response import Response

from plane.app.permissions import ROLE, allow_permission
from plane.db.models import Issue, Page, Project, ProjectTemplate, TemplateGeneration, TemplateGenerationSection
from plane.db.models.template_generation import (
    JOB_DONE,
    JOB_FAILED,
    JOB_PENDING,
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
from plane.utils.ai_provider import AIProviderError, resolve_provider
from plane.utils.exception_logger import log_exception
from plane.utils.source_extraction import (
    MAX_UPLOAD_BYTES,
    ExtractionError,
    extract_text,
)
from plane.utils.template_generation import MAX_SOURCE_CHARS
from plane.utils.template_generation_job import prepare_sections, request_stop

from .base import BaseAPIView


# A run untouched for this long is abandoned: its worker died (a restart, an OOM)
# and nothing will ever finish it, so it must not look "still running" forever.
STALE_RUN_MINUTES = 10


def _reap_if_stale(generation: TemplateGeneration) -> TemplateGeneration:
    """Mark a long-untouched running run as failed, so the UI can stop waiting."""
    if generation.status not in (JOB_RUNNING, JOB_PENDING):
        return generation
    age_minutes = (timezone.now() - generation.updated_at).total_seconds() / 60
    if age_minutes < STALE_RUN_MINUTES:
        return generation

    TemplateGeneration.objects.filter(pk=generation.pk).update(
        status=JOB_FAILED,
        error=(
            f"This generation stopped after {int(age_minutes)} minutes without progress. "
            "The background worker that was running it is no longer available (for example, "
            "the server restarted). Start a new generation to try again."
        ),
    )
    generation.section_runs.filter(status__in=(STATUS_QUEUED, STATUS_GENERATING)).update(status=STATUS_FAILED)
    generation.refresh_from_db()
    return generation


def _section_payload(row: TemplateGenerationSection, source: str = "generated", collector: str = "") -> dict:
    # A "collected" section is built by code from the other sections (open items,
    # checks), not by the model. The UI shows it as "Built from the other
    # sections" rather than "Done" with nothing to show.
    return {
        "key": row.key,
        "heading": row.heading,
        "order": row.order,
        "status": row.status,
        "source": source,
        "collector": collector,
        "html": row.html,
        "markdown": row.markdown,
        "error": row.error,
        "attempts": row.attempts,
        "elapsed_ms": row.elapsed_ms,
    }


def _run_payload(generation: TemplateGeneration, include_results: bool = True) -> dict:
    rows = list(generation.section_runs.order_by("order"))
    # One lookup for every section's source and collector, so a "collected"
    # section is marked without a query per row.
    template_sections = {section.key: section for section in generation.template.sections.all()}
    payload = {
        "id": str(generation.id),
        "status": generation.status,
        "template_id": str(generation.template_id),
        "provider": generation.provider_label,
        "model": generation.model_name,
        "source_name": generation.source_name,
        "source_chars": generation.source_chars,
        "source_truncated": generation.source_truncated,
        "source_limit": MAX_SOURCE_CHARS,
        # The pasted/uploaded source is kept with the run and shown again on return.
        "source_text": generation.source_text,
        "target_kind": generation.target_kind,
        "target_id": str(generation.target_issue_id or generation.target_page_id or ""),
        "draft_html": generation.draft_html,
        "draft_title": generation.draft_title,
        "resolution": generation.resolution,
        "error": generation.error,
        "sections": [
            _section_payload(
                row,
                template_sections.get(row.key).source if template_sections.get(row.key) else "generated",
                template_sections.get(row.key).collector if template_sections.get(row.key) else "",
            )
            for row in rows
        ],
    }
    if include_results:
        # Named for people: flags, dismissals, and the rules that could not be run.
        payload["flags"] = generation.checks or []
        payload["dismissed_flags"] = generation.dismissed_flags or []
        payload["unchecked_rules"] = generation.unchecked_rules or []
        payload["open_items"] = generation.open_items or []
    return payload


def _refresh_flags(generation: TemplateGeneration) -> None:
    """Recompute flags for a run from its finished sections.

    Flags are pointers for a person to judge: they never block or change
    anything. Unchecked rules travel with them so the UI can say how many were
    not run instead of implying everything is clear.
    """
    from plane.utils.template_rules import collect_flags

    # A partial section is content too: its flags are as worth showing as a
    # complete section's.
    done = {
        row.key: row.data
        for row in TemplateGenerationSection.objects.filter(generation=generation, status__in=STATUS_WITH_CONTENT)
        if row.data is not None
    }
    template_sections = [
        {
            "key": section.key,
            "heading": section.heading,
            "rules": section.rules or [],
            "blocks": section.blocks or [],
        }
        for section in generation.template.sections.all()
    ]
    result = collect_flags(template_sections, done)
    TemplateGeneration.objects.filter(pk=generation.pk).update(
        checks=result["flags"], unchecked_rules=result["unchecked"]
    )


def _refresh_open_items(generation: TemplateGeneration) -> None:
    """Recompute the run's open items after a section changed."""
    from plane.utils.template_blocks import collect_open_items_across

    done = {
        row.key: row.data
        for row in TemplateGenerationSection.objects.filter(generation=generation, status__in=STATUS_WITH_CONTENT)
        if row.data is not None
    }
    template_sections = [
        {"key": section.key, "heading": section.heading, "blocks": section.blocks or []}
        for section in generation.template.sections.all()
    ]
    TemplateGeneration.objects.filter(pk=generation.pk).update(
        open_items=collect_open_items_across(template_sections, done)
    )


class TemplateGenerationEndpoint(BaseAPIView):
    """Start (and read) a generation run.

    Starting never blocks on the model: it stores the source, creates one row per
    section and returns the run immediately. Progress is read from
    ``TemplateGenerationStreamEndpoint``.
    """

    # A source may be a pasted JSON body or an uploaded file.
    parser_classes = (JSONParser, MultiPartParser, FormParser)

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER])
    def post(self, request, slug, project_id, template_id):
        project = Project.objects.filter(pk=project_id, workspace__slug=slug).first()
        if project is None:
            return Response({"error": "Project not found"}, status=status.HTTP_404_NOT_FOUND)

        template = (
            ProjectTemplate.objects.filter(pk=template_id, project=project, deleted_at__isnull=True)
            .prefetch_related("sections")
            .first()
        )
        if template is None:
            return Response({"error": "Template not found"}, status=status.HTTP_404_NOT_FOUND)
        if not template.sections.exists():
            return Response({"error": "This template has no sections"}, status=status.HTTP_400_BAD_REQUEST)

        upload = request.FILES.get("file")
        pasted = request.data.get("source")
        if upload is None and not (isinstance(pasted, str) and pasted.strip()):
            return Response({"error": "A source document is required"}, status=status.HTTP_400_BAD_REQUEST)

        try:
            if upload is not None:
                if upload.size > MAX_UPLOAD_BYTES:
                    return Response(
                        {
                            "error": f"This file is {upload.size / 1024 / 1024:.1f} MB; "
                            f"the limit is {MAX_UPLOAD_BYTES // 1024 // 1024} MB."
                        },
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                text, truncated = extract_text(name=upload.name, data=upload.read())
                source_name = upload.name
            else:
                text, truncated = extract_text(name="pasted-source.md", text=pasted)
                source_name = "Pasted source"
        except ExtractionError as exc:
            return Response({"error": exc.message}, status=status.HTTP_400_BAD_REQUEST)

        # Where the result belongs, so regenerate can reuse this exact source.
        target_kind = request.data.get("target_kind") or TemplateGeneration.TARGET_ISSUE
        target_issue = None
        target_page = None
        if target_kind == TemplateGeneration.TARGET_ISSUE and request.data.get("target_id"):
            target_issue = Issue.issue_objects.filter(pk=request.data["target_id"], project=project).first()
        elif target_kind == TemplateGeneration.TARGET_PAGE and request.data.get("target_id"):
            target_page = Page.objects.filter(pk=request.data["target_id"], workspace=project.workspace).first()

        try:
            provider = resolve_provider(request.user, task="sections")
        except AIProviderError as exc:
            return Response({"error": str(exc), "code": getattr(exc, "code", None)}, status=status.HTTP_400_BAD_REQUEST)

        generation = TemplateGeneration.objects.create(
            project=project,
            workspace=project.workspace,
            template=template,
            source_text=text,
            source_name=source_name,
            source_chars=len(text),
            source_truncated=truncated,
            target_kind=target_kind,
            target_issue=target_issue,
            target_page=target_page,
            # A run for a new, unsaved work item keeps the typed draft so Accept
            # has somewhere to land when the dialog is reopened.
            draft_html=request.data.get("draft_html") or "",
            draft_title=request.data.get("draft_title") or "",
            provider_label=getattr(provider, "label", "") or provider.model,
            model_name=provider.model,
            created_by=request.user,
            updated_by=request.user,
        )
        prepare_sections(generation)
        try:
            # The job runs in the app's background worker, not a daemon thread,
            # so a run survives an API restart.
            from plane.bgtasks.template_generation_task import run_template_generation

            run_template_generation.delay(str(generation.pk))
        except Exception as exc:  # a worker that cannot be enqueued is reported, not silent
            log_exception(exc)
            TemplateGeneration.objects.filter(pk=generation.pk).update(status=JOB_FAILED, error=str(exc)[:300])
            return Response(
                {"error": "The generation job could not start."},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        generation.refresh_from_db()
        return Response(_run_payload(generation), status=status.HTTP_201_CREATED)

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER])
    def get(self, request, slug, project_id, template_id, generation_id=None):
        project = Project.objects.filter(pk=project_id, workspace__slug=slug).first()
        if project is None:
            return Response({"error": "Project not found"}, status=status.HTTP_404_NOT_FOUND)
        generation = (
            TemplateGeneration.objects.filter(pk=generation_id, project=project).first() if generation_id else None
        )
        if generation is None:
            return Response({"error": "Generation not found"}, status=status.HTTP_404_NOT_FOUND)
        generation = _reap_if_stale(generation)
        return Response(_run_payload(generation), status=status.HTTP_200_OK)


class TemplateGenerationListEndpoint(BaseAPIView):
    """List a target's unfinished or unaccepted runs, newest first.

    This is how the UI finds a run to reopen after a close, minimise, reload or
    in-app navigation: the run is a server row, and this endpoint returns the
    ones that still matter (running, or finished but not yet accepted/dismissed).
    """

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER])
    def get(self, request, slug, project_id, template_id):
        project = Project.objects.filter(pk=project_id, workspace__slug=slug).first()
        if project is None:
            return Response({"error": "Project not found"}, status=status.HTTP_404_NOT_FOUND)

        target_kind = request.query_params.get("target_kind") or TemplateGeneration.TARGET_ISSUE
        target_id = request.query_params.get("target_id") or ""

        runs = TemplateGeneration.objects.filter(project=project, template_id=template_id)
        if target_kind == TemplateGeneration.TARGET_ISSUE:
            runs = runs.filter(target_kind=TemplateGeneration.TARGET_ISSUE, target_issue_id=target_id)
        elif target_kind == TemplateGeneration.TARGET_PAGE:
            runs = runs.filter(target_kind=TemplateGeneration.TARGET_PAGE, target_page_id=target_id)
        else:
            runs = runs.filter(target_kind=TemplateGeneration.TARGET_NEW_ISSUE)

        # Only runs that still matter: running/pending, or finished but waiting
        # for the person to accept or dismiss.
        runs = runs.filter(resolution="").order_by("-created_at")
        return Response({"runs": [_run_payload(run) for run in runs]}, status=status.HTTP_200_OK)


class TemplateGenerationTargetListEndpoint(BaseAPIView):
    """List a target's unfinished or unaccepted runs across every template.

    The banner on a work item or Page uses this: it does not know which template
    a run used, only the target. Returns the runs that still matter (running, or
    finished but not yet accepted/dismissed), newest first.
    """

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER])
    def get(self, request, slug, project_id):
        project = Project.objects.filter(pk=project_id, workspace__slug=slug).first()
        if project is None:
            return Response({"error": "Project not found"}, status=status.HTTP_404_NOT_FOUND)

        target_kind = request.query_params.get("target_kind") or TemplateGeneration.TARGET_ISSUE
        target_id = request.query_params.get("target_id") or ""

        runs = TemplateGeneration.objects.filter(project=project, resolution="")
        if target_kind == TemplateGeneration.TARGET_ISSUE:
            runs = runs.filter(target_kind=TemplateGeneration.TARGET_ISSUE)
            if target_id:
                runs = runs.filter(target_issue_id=target_id)
        elif target_kind == TemplateGeneration.TARGET_PAGE:
            runs = runs.filter(target_kind=TemplateGeneration.TARGET_PAGE)
            if target_id:
                runs = runs.filter(target_page_id=target_id)
        else:
            runs = runs.filter(target_kind=TemplateGeneration.TARGET_NEW_ISSUE)

        return Response({"runs": [_run_payload(run) for run in runs.order_by("-created_at")]}, status=status.HTTP_200_OK)


class TemplateGenerationResolveEndpoint(BaseAPIView):
    """Accept or dismiss a finished run, so it stops waiting for the person.

    Accepting/dismissing is a person's judgement recorded on the run; it never
    changes the document (the host writes the document on Accept). A resolved
    run is no longer offered by the list endpoint and is kept by the cleanup.
    """

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER])
    def post(self, request, slug, project_id, template_id, generation_id):
        project = Project.objects.filter(pk=project_id, workspace__slug=slug).first()
        generation = TemplateGeneration.objects.filter(pk=generation_id, project=project).first() if project else None
        if generation is None:
            return Response({"error": "Generation not found"}, status=status.HTTP_404_NOT_FOUND)

        action = str(request.data.get("action") or "")
        if action not in (TemplateGeneration.RESOLUTION_ACCEPTED, TemplateGeneration.RESOLUTION_DISMISSED):
            return Response({"error": "action must be accepted or dismissed"}, status=status.HTTP_400_BAD_REQUEST)

        TemplateGeneration.objects.filter(pk=generation.pk).update(resolution=action)
        generation.refresh_from_db()
        return Response(_run_payload(generation), status=status.HTTP_200_OK)


class AlwaysEventStream(BaseContentNegotiation):
    """Accept whatever the client asked for and answer with the stream renderer."""

    def select_parser(self, request, parsers):
        return parsers[0] if parsers else None

    def select_renderer(self, request, renderers, format_suffix=None):
        renderer = renderers[0]
        return renderer, renderer.media_type


class ServerSentEventRenderer(BaseRenderer):
    """An ``EventSource`` sends ``Accept: text/event-stream``; without a renderer
    that advertises it, DRF answers 406 before the view ever runs."""

    media_type = "text/event-stream"
    format = "event-stream"
    charset = "utf-8"

    def render(self, data, accepted_media_type=None, renderer_context=None):
        return data


class TemplateGenerationStreamEndpoint(BaseAPIView):
    """Stream one run's progress as server-sent events.

    Each event is the whole run so far, so a client never has to reconcile
    deltas: queued → generating → done/failed per section, with elapsed time.
    """

    renderer_classes = (ServerSentEventRenderer,)
    # Skip content negotiation: an EventSource's Accept header must not be able
    # to turn a working stream into a 406.
    content_negotiation_class = AlwaysEventStream

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER])
    def get(self, request, slug, project_id, template_id, generation_id):
        project = Project.objects.filter(pk=project_id, workspace__slug=slug).first()
        if project is None:
            return Response({"error": "Project not found"}, status=status.HTTP_404_NOT_FOUND)
        if not TemplateGeneration.objects.filter(pk=generation_id, project=project).exists():
            return Response({"error": "Generation not found"}, status=status.HTTP_404_NOT_FOUND)

        def event_stream():
            last = None
            deadline = time.monotonic() + 6 * 60
            while time.monotonic() < deadline:
                generation = TemplateGeneration.objects.filter(pk=generation_id).first()
                if generation is not None:
                    generation = _reap_if_stale(generation)
                if generation is None:
                    yield "event: error\ndata: {}\n\n"
                    return
                payload = _run_payload(generation)
                snapshot = json.dumps(payload, sort_keys=True)
                if snapshot != last:
                    last = snapshot
                    yield f"event: progress\ndata: {snapshot}\n\n"
                if generation.status in (JOB_DONE, JOB_FAILED, JOB_STOPPED):
                    yield f"event: end\ndata: {snapshot}\n\n"
                    return
                time.sleep(0.6)
            yield "event: end\ndata: {}\n\n"

        response = StreamingHttpResponse(event_stream(), content_type="text/event-stream")
        response["Cache-Control"] = "no-cache"
        response["X-Accel-Buffering"] = "no"
        return response


class TemplateGenerationStopEndpoint(BaseAPIView):
    """Stop a run: the worker finishes the section it is on and then stops."""

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER])
    def post(self, request, slug, project_id, template_id, generation_id):
        project = Project.objects.filter(pk=project_id, workspace__slug=slug).first()
        if project is None:
            return Response({"error": "Project not found"}, status=status.HTTP_404_NOT_FOUND)
        generation = TemplateGeneration.objects.filter(pk=generation_id, project=project).first()
        if generation is None:
            return Response({"error": "Generation not found"}, status=status.HTTP_404_NOT_FOUND)

        if generation.status == JOB_RUNNING:
            request_stop(generation)
        # Anything still queued will never run now.
        generation.section_runs.filter(status=STATUS_QUEUED).update(status=STATUS_STOPPED)
        generation.refresh_from_db()
        return Response(_run_payload(generation), status=status.HTTP_200_OK)


def regenerate_section(generation: TemplateGeneration, key: str, provider) -> tuple[dict | None, str | None, int]:
    """Regenerate one section of a run from its stored source.

    Returns ``(payload, error, status_code)``: the section plus its dependants on
    success, or a message and the status the endpoint should return. Shared by the
    single-section endpoint and the dependants cascade, so both behave identically.
    """
    from plane.utils.markdown_free_text import markdown_to_editor_html
    from plane.utils.template_blocks import render_blocks
    from plane.utils.template_generation import (
        _attach_coverage,
        _attach_relations,
        discard_stored,
        generate_free_text,
        generate_section,
        nothing_to_fill,
        section_for_model,
        store_large_documents,
    )

    row = generation.section_runs.filter(key=key).first()
    if row is None:
        return None, "Section not found in this run", status.HTTP_404_NOT_FOUND

    section = generation.template.sections.filter(key=key).first()
    if section is None:
        return None, "This section is no longer in the template", status.HTTP_400_BAD_REQUEST

    started = time.monotonic()
    earlier = {
        other.key: other.data
        for other in generation.section_runs.exclude(key=key).filter(status__in=STATUS_WITH_CONTENT)
        if other.data is not None
    }
    declared = section.blocks or []
    # The same section settings as the job and the synchronous fill: one helper.
    plain_section = {**section_for_model(generation.template, section), "source": section.source}
    # Where a document too large to inline is stored: the project and the person
    # who asked for this regeneration.
    project = generation.project
    user = generation.created_by

    errors = None
    stored: list = []
    try:
        if not declared:
            outcome = generate_free_text(
                provider,
                {
                    "key": section.key,
                    "heading": section.heading,
                    "prompt": section.prompt,
                    "rules": plain_section["rules"],
                },
                generation.source_text or "",
                earlier,
            )
            markdown = outcome.get("markdown") or ""
            if not markdown:
                return None, outcome.get("error") or "The model returned nothing.", status.HTTP_400_BAD_REQUEST
            data = {"0": {"paragraphs": [markdown]}}
            html = "".join(markdown_to_editor_html(markdown, section.heading))
        elif reason := nothing_to_fill(plain_section):
            # Every block is a visual the author turned off: say so, no model call.
            return None, reason, status.HTTP_400_BAD_REQUEST
        else:
            outcome = generate_section(provider, plain_section, generation.source_text or "", earlier)
            data = outcome.get("data")
            errors = outcome.get("error")
            if data is None:
                return None, "; ".join(errors or ["Generation failed"]), status.HTTP_400_BAD_REQUEST
            data = _attach_coverage(declared, data)
            data = _attach_relations(declared, data, section.heading)
            # One shared step: a document too large to inline lives in the Vault,
            # and the section keeps a reference.
            data, stored, storage_errors = store_large_documents(data, declared, section, project=project, user=user)
            render_errors: list = []
            html = render_blocks(declared, data, section=plain_section, errors=render_errors)
            errors = list(errors or []) + list(storage_errors)
            if render_errors:
                # A document was stored, then the section could not be drawn:
                # remove the file rather than leave one nobody will ever see.
                kept = discard_stored(stored, project=project, user=user)
                errors += list(render_errors)
                if kept:
                    errors.append(f"Stored documents could not be removed from the Vault: {', '.join(kept)}.")
                # The old content is kept, as for any other failed regeneration,
                # and the section is told plainly why the new one was not used.
                return None, "; ".join(errors), status.HTTP_400_BAD_REQUEST
            markdown = ""
    except Exception as exc:
        log_exception(exc)
        for file_id in stored:
            discard_stored([file_id], project=project, user=user)
        return None, "Regeneration failed.", status.HTTP_500_INTERNAL_SERVER_ERROR

    error_text = "; ".join(errors) if errors else ""
    TemplateGenerationSection.objects.filter(pk=row.pk).update(
        # Data with remaining errors is a partial section, not a failure: it keeps
        # what it has and says what is still missing.
        status=STATUS_DONE if not errors else STATUS_PARTIAL,
        data=data,
        html=html,
        markdown=markdown,
        error=error_text,
        elapsed_ms=int((time.monotonic() - started) * 1000),
        updated_at=timezone.now(),
    )
    row.refresh_from_db()
    _refresh_open_items(generation)
    _refresh_flags(generation)

    if errors:
        # A partial section keeps its data and stores the errors; it is not a
        # plain success, so the caller is told what is still missing — and the
        # section that was rewritten is returned so its document can be rebuilt
        # around the content that did land.
        from plane.utils.template_dependants import dependants_of

        unique = dependants_of(key, list(generation.template.sections.all()))
        return (
            {"section": _section_payload(row), "dependants": unique, "may_be_out_of_date": unique},
            error_text,
            status.HTTP_400_BAD_REQUEST,
        )

    from plane.utils.template_dependants import dependants_of

    unique = dependants_of(key, list(generation.template.sections.all()))
    return (
        {
            "section": _section_payload(row),
            "dependants": unique,
            "may_be_out_of_date": unique,
        },
        None,
        status.HTTP_200_OK,
    )


class TemplateGenerationSectionRegenerateEndpoint(BaseAPIView):
    """Regenerate ONE section from the run's stored source.

    The stored source is reused, and the sections already generated are passed
    back as structured context, so the new section agrees with its neighbours.
    """

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER])
    def post(self, request, slug, project_id, template_id, generation_id, key):
        project = Project.objects.filter(pk=project_id, workspace__slug=slug).first()
        generation = TemplateGeneration.objects.filter(pk=generation_id, project=project).first() if project else None
        if generation is None:
            return Response({"error": "Generation not found"}, status=status.HTTP_404_NOT_FOUND)

        try:
            provider = resolve_provider(request.user, task="sections")
        except AIProviderError as exc:
            return Response({"error": str(exc), "code": getattr(exc, "code", None)}, status=status.HTTP_400_BAD_REQUEST)

        payload, error, code = regenerate_section(generation, key, provider)
        if payload is None:
            return Response({"error": error}, status=code)
        return Response(payload, status=code)


class TemplateGenerationDependantsRegenerateEndpoint(BaseAPIView):
    """Regenerate every section that depends on ``key``, in template order.

    Returned one at a time in the response body: each dependant is regenerated
    from the stored source with the updated sections as context, so a section
    regenerated earlier in the list is already visible to the later ones.
    A dependant that fails is reported and the rest still run.
    """

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER])
    def post(self, request, slug, project_id, template_id, generation_id, key):
        project = Project.objects.filter(pk=project_id, workspace__slug=slug).first()
        generation = TemplateGeneration.objects.filter(pk=generation_id, project=project).first() if project else None
        if generation is None:
            return Response({"error": "Generation not found"}, status=status.HTTP_404_NOT_FOUND)

        from plane.utils.template_dependants import dependants_of

        dependants = dependants_of(key, list(generation.template.sections.all()))
        if not dependants:
            return Response({"regenerated": [], "failed": [], "dependants": []}, status=status.HTTP_200_OK)

        try:
            provider = resolve_provider(request.user, task="sections")
        except AIProviderError as exc:
            return Response({"error": str(exc), "code": getattr(exc, "code", None)}, status=status.HTTP_400_BAD_REQUEST)

        regenerated: list[dict] = []
        failed: list[dict] = []

        for dependant in dependants:
            if not generation.section_runs.filter(key=dependant["key"]).exists():
                continue
            payload, error, _code = regenerate_section(generation, dependant["key"], provider)
            if payload is not None:
                regenerated.append(payload.get("section"))
            else:
                failed.append({"key": dependant["key"], "heading": dependant["heading"], "error": error})

        _refresh_open_items(generation)
        generation.refresh_from_db()
        return Response(
            {
                "regenerated": regenerated,
                "failed": failed,
                "dependants": dependants,
                "run": _run_payload(generation),
            },
            status=status.HTTP_200_OK,
        )


class TemplateGenerationFlagDismissEndpoint(BaseAPIView):
    """Dismiss a flag with a reason, or restore one.

    A flag is a pointer for a person to judge. This records that judgement (who
    and why) so it can be shown and undone; it never changes the document, the
    run, or any other flag, and it is never done automatically.
    """

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER])
    def post(self, request, slug, project_id, template_id, generation_id):
        project = Project.objects.filter(pk=project_id, workspace__slug=slug).first()
        generation = TemplateGeneration.objects.filter(pk=generation_id, project=project).first() if project else None
        if generation is None:
            return Response({"error": "Generation not found"}, status=status.HTTP_404_NOT_FOUND)

        action = str(request.data.get("action") or "dismiss")
        flag = request.data.get("flag") or {}
        if action not in ("dismiss", "restore"):
            return Response({"error": "action must be dismiss or restore"}, status=status.HTTP_400_BAD_REQUEST)
        if not isinstance(flag, dict) or not (flag.get("rule") and flag.get("value")):
            return Response({"error": "A flag needs its rule and value"}, status=status.HTTP_400_BAD_REQUEST)

        dismissed = list(generation.dismissed_flags or [])
        key = (str(flag.get("rule")), str(flag.get("value")))

        if action == "dismiss":
            reason = str(request.data.get("reason") or "").strip()
            if not reason:
                return Response({"error": "A reason is required to dismiss a flag"}, status=status.HTTP_400_BAD_REQUEST)
            dismissed = [entry for entry in dismissed if (str(entry.get("rule")), str(entry.get("value"))) != key]
            dismissed.append(
                {
                    "rule": key[0],
                    "value": key[1],
                    "section": flag.get("section"),
                    "message": flag.get("message"),
                    "reason": reason[:500],
                    "dismissed_by": request.user.email,
                    "dismissed_at": timezone.now().isoformat(),
                }
            )
        else:
            dismissed = [entry for entry in dismissed if (str(entry.get("rule")), str(entry.get("value"))) != key]

        TemplateGeneration.objects.filter(pk=generation.pk).update(dismissed_flags=dismissed)
        generation.refresh_from_db()
        return Response(_run_payload(generation), status=status.HTTP_200_OK)
