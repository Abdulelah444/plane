# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

import json

from django.http import StreamingHttpResponse
from rest_framework import status
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response

from plane.app.permissions import ROLE, allow_permission
from plane.app.serializers import ProjectAISettingsSerializer
from plane.db.models import CopilotSession, FileAsset, Project, Workspace
from plane.utils.ai_copilot import (
    disabled_tools_for,
    execute_action,
    is_destructive,
    log_copilot_action,
    propose_turn,
    resume_turn,
    session_attachments,
)
from plane.utils.ai_provider import AIProviderError, require_personal_provider, resolve_provider
from plane.utils.ai_sections import SectionGenerationError, generate_sections, markdown_to_html, regenerate_section_body
from plane.utils.exception_logger import log_exception
from plane.utils.source_extraction import MAX_UPLOAD_BYTES, ExtractionError, extract_text

from .base import BaseAPIView

# How many prior read results the client may hand back for the model to recall.
MAX_READ_MEMORY_ENTRIES = 20


def _sanitize_read_memory(raw) -> list[dict]:
    """Turn the client's ``read_memory`` into a bounded list of memory records.

    The client sends prior read results as ``[{tool, result}]``; here they are
    compacted and trimmed server-side so a huge or malformed replay cannot
    inflate the prompt unboundedly.
    """
    from plane.utils.copilot_memory import DEFAULT_MEMORY_CHARS, compact_result, trim_memory

    if not isinstance(raw, list):
        return []
    records = []
    for entry in raw[-MAX_READ_MEMORY_ENTRIES:]:
        result = entry.get("result") if isinstance(entry, dict) else entry
        if not isinstance(result, dict):
            continue
        try:
            record = compact_result(result)
        except Exception:
            continue
        if record:
            records.append(record)
    return trim_memory(records, DEFAULT_MEMORY_CHARS)


def _card_status_event(action_id, applied_or_failed: str, *, error=None, result=None) -> dict:
    """Build one per-card ``card_status`` SSE event for the resume stream."""
    event: dict = {"type": "card_status", "id": action_id, "status": applied_or_failed}
    if result is not None:
        event["result"] = result
    if error is not None:
        event["error"] = str(error)
    return event


class CopilotStreamEndpoint(BaseAPIView):
    """Stream one copilot turn as server-sent events.

    Read-only turns answer directly. Any write is emitted as
    ``tool_call_proposed`` and executed later through ``CopilotActionEndpoint``
    once the user approves it.
    """

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER], level="WORKSPACE")
    def post(self, request, slug):
        messages = request.data.get("messages")
        if not isinstance(messages, list) or not messages:
            return Response({"error": "messages is required"}, status=status.HTTP_400_BAD_REQUEST)

        # Only user/assistant turns are accepted from the client; the system
        # prompt and tool messages are built server-side.
        sanitized = []
        for message in messages[-20:]:
            role = message.get("role")
            content = message.get("content")
            if role not in ("user", "assistant") or not isinstance(content, str):
                return Response({"error": "Invalid message"}, status=status.HTTP_400_BAD_REQUEST)
            sanitized.append({"role": role, "content": content[:8000]})

        # The copilot runs only on the user's own provider; it never falls back
        # to the instance key. A user without a personal provider gets a distinct
        # code the panel turns into a setup prompt instead of an error mid-chat.
        try:
            provider = require_personal_provider(request.user, task="chat")
        except AIProviderError as e:
            return Response({"error": str(e), "code": e.code}, status=status.HTTP_400_BAD_REQUEST)

        context = request.data.get("context") if isinstance(request.data.get("context"), dict) else None
        user = request.user
        # Tools switched off for this workspace never reach the model.
        workspace = Workspace.objects.filter(slug=slug).first()
        disabled_tools = disabled_tools_for(workspace)

        # Prior turns' read results, replayed so the model remembers what it
        # already read. The client owns the transcript; it sends a bounded list
        # and the server trims it again defensively.
        memory = _sanitize_read_memory(request.data.get("read_memory"))

        # The conversation's attachments, listed on every turn so the model
        # always knows which files exist, even when the client did not re-send
        # them in this turn's context.
        attachments = session_attachments(user, slug)

        def event_stream():
            try:
                for event in propose_turn(
                    provider,
                    user,
                    slug,
                    sanitized,
                    context,
                    disabled_tools,
                    memory=memory,
                    session_attachments=attachments,
                ):
                    yield f"data: {json.dumps(event, default=str)}\n\n"
            except Exception as e:
                log_exception(e)
                # Names the actual failure so the user can report it, instead of
                # the generic wording that hid every bug behind one string.
                detail = str(e)[:200] or e.__class__.__name__
                yield (
                    "data: "
                    + json.dumps(
                        {
                            "type": "error",
                            "message": f"The copilot stopped unexpectedly ({e.__class__.__name__}: {detail}).",
                        }
                    )
                    + "\n\n"
                )

        response = StreamingHttpResponse(event_stream(), content_type="text/event-stream")
        response["Cache-Control"] = "no-cache"
        response["X-Accel-Buffering"] = "no"
        return response


class CopilotResumeEndpoint(BaseAPIView):
    """Continue a turn after the user decided on its cards.

    Receives the full transcript, the assistant turn the card belongs to (its
    tool calls and read results), and the whole decision: ``outcomes`` — one
    entry per proposed write — either ``{id, approved, arguments?}``,
    ``{id, rejected, note?}`` or ``{id, skipped}``. Executes only the approved
    subset, streams a per-card ``card_status`` event first, then streams the
    model continuation so it can finish with a short message or a second card.
    """

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER], level="WORKSPACE")
    def post(self, request, slug):
        messages = request.data.get("messages")
        if not isinstance(messages, list) or not messages:
            return Response({"error": "messages is required"}, status=status.HTTP_400_BAD_REQUEST)

        sanitized = []
        for message in messages[-20:]:
            role = message.get("role")
            content = message.get("content")
            if role not in ("user", "assistant") or not isinstance(content, str):
                return Response({"error": "Invalid message"}, status=status.HTTP_400_BAD_REQUEST)
            sanitized.append({"role": role, "content": content[:8000]})

        turn = request.data.get("turn") if isinstance(request.data.get("turn"), dict) else None
        decision = request.data.get("decision") if isinstance(request.data.get("decision"), dict) else None
        if turn is None or decision is None:
            return Response({"error": "turn and decision are required"}, status=status.HTTP_400_BAD_REQUEST)
        outcomes = decision.get("outcomes")
        if not isinstance(outcomes, list):
            return Response({"error": "decision.outcomes must be a list"}, status=status.HTTP_400_BAD_REQUEST)

        # Same personal-provider rule as the stream endpoint: the resume runs the
        # model continuation, so it also refuses the instance fallback.
        try:
            provider = require_personal_provider(request.user, task="chat")
        except AIProviderError as e:
            return Response({"error": str(e), "code": e.code}, status=status.HTTP_400_BAD_REQUEST)

        context = request.data.get("context") if isinstance(request.data.get("context"), dict) else None
        user = request.user
        workspace = Workspace.objects.filter(slug=slug).first()
        disabled_tools = disabled_tools_for(workspace)
        memory = _sanitize_read_memory(request.data.get("read_memory"))
        attachments = session_attachments(user, slug)

        # Index the proposed writes by id so an outcome can recover the action's
        # tool and original arguments without trusting the decision to carry them.
        actions_by_id: dict = {}
        for action in turn.get("actions") or []:
            if isinstance(action, dict) and action.get("id"):
                actions_by_id[str(action["id"])] = action

        # Idempotency: a re-sent decision (a double-click that raced the first
        # response, a network retry, or the panel's Retry after a dropped stream)
        # must not run an already-executed write twice. The audit log records the
        # tool-call id of every executed action, so an id that is already present
        # is skipped and its stored result replayed instead of re-running the tool.
        # The lookup is scoped to this request's action ids — never the user's
        # whole history — so it stays a single bounded ``IN`` query no matter how
        # large the audit log grows.
        from plane.db.models import CopilotAuditLog

        executed_ids = set(
            CopilotAuditLog.objects.filter(user=user, action_id__in=[*actions_by_id])
            .values_list("action_id", flat=True)
        )

        # Execute only the approved subset — re-checking the workspace permission
        # per action and writing the audit entry — then enrich each outcome with
        # its result for the model and queue a per-card ``card_status`` event to
        # stream ahead of the continuation.
        card_status_events: list[dict] = []
        for outcome in outcomes:
            if not isinstance(outcome, dict) or not outcome.get("approved"):
                continue
            action_id = outcome.get("id")
            action = actions_by_id.get(str(action_id)) if action_id else None
            tool = action.get("tool") if action else None
            args = (
                outcome.get("arguments")
                if isinstance(outcome.get("arguments"), dict)
                else (action.get("arguments") if action and isinstance(action.get("arguments"), dict) else {})
            )
            if not tool:
                outcome["result"] = {"error": "Unknown action"}
                card_status_events.append(_card_status_event(action_id, "failed", error="Unknown action"))
                continue
            if tool in disabled_tools:
                result = {"error": "This action is disabled in workspace settings."}
                outcome["result"] = result
                card_status_events.append(
                    _card_status_event(action_id, "failed", error=result["error"], result=result)
                )
                continue
            # Already executed: replay the stored result instead of running again.
            if action_id and str(action_id) in executed_ids:
                prior = (
                    CopilotAuditLog.objects.filter(user=user, action_id=str(action_id))
                    .order_by("-created_at")
                    .values_list("result", flat=True)
                    .first()
                )
                result = prior if isinstance(prior, dict) else {}
                outcome["result"] = result
                card_status_events.append(_card_status_event(action_id, "applied", result=result))
                continue
            result = execute_action(request.user, slug, tool, args)
            log_copilot_action(
                request.user,
                slug,
                tool,
                kind="destructive" if is_destructive(tool) else "write",
                args=args,
                result=result,
                action_id=str(action_id) if action_id else None,
            )
            outcome["result"] = result
            if result.get("error"):
                card_status_events.append(
                    _card_status_event(action_id, "failed", error=result["error"], result=result)
                )
            else:
                card_status_events.append(_card_status_event(action_id, "applied", result=result))

        def event_stream():
            try:
                # The real per-card outcome streams before the model speaks, so a
                # failed write is visible on the card, not buried in the prose.
                for event in card_status_events:
                    yield f"data: {json.dumps(event, default=str)}\n\n"
                for event in resume_turn(
                    provider,
                    user,
                    slug,
                    sanitized,
                    context=context,
                    disabled_tools=disabled_tools,
                    memory=memory,
                    turn=turn,
                    decision=decision,
                    session_attachments=attachments,
                ):
                    yield f"data: {json.dumps(event, default=str)}\n\n"
            except Exception as e:
                log_exception(e)
                detail = str(e)[:200] or e.__class__.__name__
                yield (
                    "data: "
                    + json.dumps(
                        {
                            "type": "error",
                            "message": f"The copilot stopped unexpectedly ({e.__class__.__name__}: {detail}).",
                        }
                    )
                    + "\n\n"
                )

        response = StreamingHttpResponse(event_stream(), content_type="text/event-stream")
        response["Cache-Control"] = "no-cache"
        response["X-Accel-Buffering"] = "no"
        return response


class CopilotActionEndpoint(BaseAPIView):
    """Execute one approved copilot action."""

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER], level="WORKSPACE")
    def post(self, request, slug):
        tool = request.data.get("tool")
        args = request.data.get("arguments")
        if not tool or not isinstance(args, dict):
            return Response({"error": "tool and arguments are required"}, status=status.HTTP_400_BAD_REQUEST)

        # The tool list may have been narrowed after the proposal was rendered;
        # re-check here so an old panel cannot execute a now-disabled action.
        workspace = Workspace.objects.filter(slug=slug).first()
        if tool in disabled_tools_for(workspace):
            return Response(
                {"error": "This action is disabled in workspace settings."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        result = execute_action(request.user, slug, tool, args)
        # The audit log records the action as the signed-in user, whether it
        # succeeded or was refused: a receipt of what the Copilot was asked to do.
        log_copilot_action(
            request.user,
            slug,
            tool,
            kind="destructive" if is_destructive(tool) else "write",
            args=args,
            result=result,
        )
        if result.get("error"):
            return Response(result, status=status.HTTP_400_BAD_REQUEST)
        return Response(result, status=status.HTTP_200_OK)


class CopilotAttachmentEndpoint(BaseAPIView):
    """Upload a file dropped into the Copilot chat.

    Stores it as a workspace-scoped ``FileAsset`` owned by the uploader and
    returns its ``attachment_id`` (and extracted size) so the panel can hand the
    reference to the turn's context. The copilot then reads the file's text
    through ``read_attachment``, and can save or attach it with approval.
    """

    parser_classes = (JSONParser, MultiPartParser, FormParser)

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER], level="WORKSPACE")
    def post(self, request, slug):
        from uuid import uuid4

        from django.core.files.base import ContentFile

        from plane.utils.path_validator import sanitize_filename

        workspace = Workspace.objects.filter(slug=slug).first()
        if workspace is None:
            return Response({"error": "Workspace not found"}, status=status.HTTP_404_NOT_FOUND)

        upload = request.FILES.get("file")
        if upload is None:
            return Response({"error": "A file is required"}, status=status.HTTP_400_BAD_REQUEST)

        if upload.size > MAX_UPLOAD_BYTES:
            return Response(
                {
                    "error": f"This file is {upload.size / 1024 / 1024:.1f} MB; "
                    f"the limit is {MAX_UPLOAD_BYTES // 1024 // 1024} MB."
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        content = upload.read()
        try:
            text, truncated = extract_text(name=upload.name, data=content)
        except ExtractionError as exc:
            return Response({"error": exc.message}, status=status.HTTP_400_BAD_REQUEST)

        name = sanitize_filename(upload.name) or "attachment"
        content_type = (upload.content_type or "").split(";")[0].strip()

        # Link the attachment to the user's active session in this workspace, so
        # it belongs to the conversation for its whole life and is listed on every
        # turn. Create the session if the user has not started one yet.
        session = CopilotSession.objects.filter(
            user=request.user, workspace=workspace, is_archived=False, deleted_at__isnull=True
        ).first()
        if session is None:
            session = CopilotSession.objects.create(workspace=workspace, user=request.user)

        asset = FileAsset.objects.create(
            attributes={"name": upload.name, "type": content_type, "size": len(content)},
            asset=f"{uuid4().hex}-{name}",
            size=len(content),
            user=request.user,
            created_by=request.user,
            updated_by=request.user,
            entity_type=FileAsset.EntityTypeContext.COPILOT_ATTACHMENT,
            workspace=workspace,
            session=session,
        )
        try:
            asset.asset.save(name, ContentFile(content), save=False)
            asset.is_uploaded = True
            asset.save(update_fields=["asset", "is_uploaded"])
        except Exception as exc:  # noqa: BLE001 - storage failure becomes a sentence
            log_exception(exc)
            asset.delete()
            return Response(
                {"error": "The file could not be written to storage."},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        return Response(
            {
                "attachment_id": str(asset.id),
                "name": upload.name,
                "type": content_type,
                "size": len(content),
                "characters": len(text),
                "truncated_on_extract": truncated,
            },
            status=status.HTTP_201_CREATED,
        )


class ProjectSectionGenerateEndpoint(BaseAPIView):
    """Generate a project's template sections from a source document."""

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER], level="WORKSPACE")
    def post(self, request, slug, project_id):
        project = Project.objects.filter(pk=project_id, workspace__slug=slug).first()
        if not project:
            return Response({"error": "Project not found"}, status=status.HTTP_404_NOT_FOUND)

        source = request.data.get("source")
        if not isinstance(source, str) or not source.strip():
            return Response({"error": "A source document is required"}, status=status.HTTP_400_BAD_REQUEST)

        configured = (project.ai_settings or {}).get("sections") or []
        if not configured:
            return Response(
                {"error": "This project has no section template configured", "code": "empty_template"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        requested_keys = request.data.get("section_keys")
        if isinstance(requested_keys, list) and requested_keys:
            configured = [section for section in configured if section["key"] in requested_keys]
            if not configured:
                return Response({"error": "None of the requested sections exist"}, status=status.HTTP_400_BAD_REQUEST)

        # Validate the stored template before using it: a project edited
        # through an older client could hold an invalid shape.
        settings_serializer = ProjectAISettingsSerializer(data={"sections": configured})
        if not settings_serializer.is_valid():
            log_exception(ValueError(f"Invalid ai_settings for project {project_id}: {settings_serializer.errors}"))
            return Response(
                {"error": "This project's section template is invalid. Fix it in Project settings → AI."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        include_html = bool(request.data.get("include_html", True))
        include_json = bool(request.data.get("include_json", True))

        try:
            provider = resolve_provider(request.user, task="sections")
            result = generate_sections(
                provider,
                settings_serializer.validated_data["sections"],
                source,
                include_html=include_html,
                include_json=include_json,
            )
        except AIProviderError as e:
            return Response({"error": str(e), "code": e.code}, status=status.HTTP_400_BAD_REQUEST)
        except SectionGenerationError as e:
            return Response({"error": str(e), "code": e.code}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            log_exception(e)
            return Response({"error": "Section generation failed"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

        return Response(result, status=status.HTTP_200_OK)


class ProjectSectionRegenerateEndpoint(BaseAPIView):
    """Rewrite one section's body to better satisfy its own prompt.

    Per-section regenerate has no source document: it polishes the section's
    current body. The heading, prompt and current body come from the editor (the
    prompt is the section's placeholder hint), and the result is returned as both
    Markdown and HTML so the editor can swap the body in place.
    """

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER], level="WORKSPACE")
    def post(self, request, slug, project_id):
        project = Project.objects.filter(pk=project_id, workspace__slug=slug).first()
        if not project:
            return Response({"error": "Project not found"}, status=status.HTTP_404_NOT_FOUND)

        heading = request.data.get("heading")
        if not isinstance(heading, str) or not heading.strip():
            return Response({"error": "A section heading is required"}, status=status.HTTP_400_BAD_REQUEST)

        prompt = request.data.get("prompt")
        prompt = prompt if isinstance(prompt, str) else ""
        current_body = request.data.get("current_body")
        current_body = current_body if isinstance(current_body, str) else ""

        try:
            provider = resolve_provider(request.user, task="sections")
            markdown, error = regenerate_section_body(provider, heading.strip(), prompt, current_body)
        except AIProviderError as e:
            return Response({"error": str(e), "code": e.code}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            log_exception(e)
            return Response({"error": "Section regeneration failed"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

        if error:
            return Response({"error": error, "code": "regenerate_failed"}, status=status.HTTP_400_BAD_REQUEST)

        return Response(
            {"heading": heading.strip(), "markdown": markdown, "html": markdown_to_html(markdown or "")},
            status=status.HTTP_200_OK,
        )
