# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

import json
import time

from django.http import StreamingHttpResponse
from django.utils import timezone
from rest_framework import status
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response

from plane.app.permissions import ROLE, allow_permission
from plane.db.models import Issue, Page, Project, ProjectTemplate, TemplateGeneration, TemplateGenerationSection
from plane.db.models.template_generation import (
    JOB_DONE,
    JOB_FAILED,
    JOB_RUNNING,
    JOB_STOPPED,
    STATUS_DONE,
    STATUS_QUEUED,
    STATUS_STOPPED,
)
from plane.utils.ai_provider import AIProviderError, resolve_provider
from plane.utils.exception_logger import log_exception
from plane.utils.source_extraction import (
    MAX_EXTRACT_CHARS,
    MAX_UPLOAD_BYTES,
    ExtractionError,
    extract_text,
)
from plane.utils.template_generation_job import prepare_sections, request_stop, start_generation

from .base import BaseAPIView


def _section_payload(row: TemplateGenerationSection) -> dict:
    return {
        "key": row.key,
        "heading": row.heading,
        "order": row.order,
        "status": row.status,
        "html": row.html,
        "markdown": row.markdown,
        "error": row.error,
        "attempts": row.attempts,
        "elapsed_ms": row.elapsed_ms,
    }


def _run_payload(generation: TemplateGeneration, include_results: bool = True) -> dict:
    rows = list(generation.section_runs.order_by("order"))
    payload = {
        "id": str(generation.id),
        "status": generation.status,
        "provider": generation.provider_label,
        "model": generation.model_name,
        "source_name": generation.source_name,
        "source_chars": generation.source_chars,
        "source_truncated": generation.source_truncated,
        "source_limit": MAX_EXTRACT_CHARS,
        "error": generation.error,
        "sections": [_section_payload(row) for row in rows],
    }
    if include_results:
        payload["checks"] = generation.checks or []
        payload["open_items"] = generation.open_items or []
    return payload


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
            provider_label=getattr(provider, "label", "") or provider.model,
            model_name=provider.model,
            created_by=request.user,
            updated_by=request.user,
        )
        prepare_sections(generation)
        try:
            start_generation(generation, provider)
        except Exception as exc:  # a worker that cannot start is reported, not silent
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
        return Response(_run_payload(generation), status=status.HTTP_200_OK)


class TemplateGenerationStreamEndpoint(BaseAPIView):
    """Stream one run's progress as server-sent events.

    Each event is the whole run so far, so a client never has to reconcile
    deltas: queued → generating → done/failed per section, with elapsed time.
    """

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


class TemplateGenerationSectionRegenerateEndpoint(BaseAPIView):
    """Regenerate ONE section from the run's stored source.

    The stored source is reused, and the sections already generated are passed
    back as structured context, so the new section agrees with its neighbours.
    """

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER])
    def post(self, request, slug, project_id, template_id, generation_id, key):
        project = Project.objects.filter(pk=project_id, workspace__slug=slug).first()
        generation = (
            TemplateGeneration.objects.filter(pk=generation_id, project=project).first() if project else None
        )
        if generation is None:
            return Response({"error": "Generation not found"}, status=status.HTTP_404_NOT_FOUND)

        row = generation.section_runs.filter(key=key).first()
        if row is None:
            return Response({"error": "Section not found in this run"}, status=status.HTTP_404_NOT_FOUND)

        try:
            provider = resolve_provider(request.user, task="sections")
        except AIProviderError as exc:
            return Response({"error": str(exc), "code": getattr(exc, "code", None)}, status=status.HTTP_400_BAD_REQUEST)

        started = time.monotonic()
        from plane.utils.template_generation import generate_free_text, generate_section
        from plane.utils.markdown_free_text import markdown_to_editor_html
        from plane.utils.template_blocks import render_blocks
        from plane.utils.template_generation import _attach_coverage, _attach_relations

        section = generation.template.sections.filter(key=key).first()
        if section is None:
            return Response({"error": "This section is no longer in the template"}, status=status.HTTP_400_BAD_REQUEST)

        earlier = {
            other.key: other.data
            for other in generation.section_runs.exclude(key=key).filter(status=STATUS_DONE)
            if other.data is not None
        }
        declared = section.blocks or []

        try:
            if not declared:
                outcome = generate_free_text(
                    provider,
                    {
                        "key": section.key,
                        "heading": section.heading,
                        "prompt": section.prompt,
                        "rules": generation.template.rules or "",
                    },
                    generation.source_text or "",
                    earlier,
                )
                markdown = outcome.get("markdown") or ""
                if not markdown:
                    return Response(
                        {"error": outcome.get("error") or "The model returned nothing."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                data = {"0": {"paragraphs": [markdown]}}
                html = "".join(markdown_to_editor_html(markdown, section.heading))
            else:
                outcome = generate_section(
                    provider,
                    {
                        "key": section.key,
                        "heading": section.heading,
                        "prompt": section.prompt,
                        "blocks": declared,
                        "rules": generation.template.rules or "",
                    },
                    generation.source_text or "",
                    earlier,
                )
                data = outcome.get("data")
                if data is None:
                    return Response(
                        {"error": "; ".join(outcome.get("error") or ["Generation failed"])},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                data = _attach_coverage(declared, data)
                data = _attach_relations(declared, data, section.heading)
                html = render_blocks(declared, data)
                markdown = ""
        except Exception as exc:
            log_exception(exc)
            return Response({"error": "Regeneration failed."}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

        TemplateGenerationSection.objects.filter(pk=row.pk).update(
            status=STATUS_DONE,
            data=data,
            html=html,
            markdown=markdown,
            error="",
            elapsed_ms=int((time.monotonic() - started) * 1000),
            updated_at=timezone.now(),
        )
        row.refresh_from_db()

        # Sections that reference this one may now be out of date.
        dependants = []
        for other in generation.template.sections.all():
            for block in other.blocks or []:
                for column in block.get("columns") or []:
                    if isinstance(column, dict) and str(column.get("ref", "")).startswith(f"{key}."):
                        dependants.append({"key": other.key, "heading": other.heading})
                for field in block.get("fields") or []:
                    if isinstance(field, dict) and str(field.get("ref", "")).startswith(f"{key}."):
                        dependants.append({"key": other.key, "heading": other.heading})
        seen = set()
        unique = []
        for dependant in dependants:
            if dependant["key"] not in seen:
                seen.add(dependant["key"])
                unique.append(dependant)

        return Response(
            {"section": _section_payload(row), "dependants": unique, "may_be_out_of_date": unique},
            status=status.HTTP_200_OK,
        )
