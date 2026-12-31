# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

import json
from typing import Optional

from django.db import transaction
from rest_framework import status
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response

from plane.app.permissions import ROLE, allow_permission
from plane.app.serializers import ProjectAISettingsSerializer
from plane.db.models import (
    CopilotProposal,
    CopilotSession,
    CopilotTurn,
    FileAsset,
    Project,
    Workspace,
)
from plane.throttles.copilot import CopilotTurnRateThrottle
from plane.utils.ai_copilot import (
    active_copilot_session,
    create_proposal,
    decide_plan,
    decide_proposal,
    describe_action,
    disabled_tools_for,
    resume_turn,
    session_attachments,
)
from plane.utils.ai_provider import AIProviderError, require_personal_provider, resolve_provider, resolve_provider_by_id
from plane.utils.ai_sections import SectionGenerationError, generate_sections, markdown_to_html, regenerate_section_body
from plane.utils.copilot_usage import CopilotBudgetError, check_token_budget, record_copilot_usage
from plane.utils.copilot_documents import session_documents
from plane.utils.exception_logger import log_exception
from plane.utils.source_extraction import MAX_UPLOAD_BYTES, ExtractionError, extract_text
from plane.utils.sse_stream import is_asgi, sse_response

from .base import BaseAPIView
from .template_generation import AlwaysEventStream, ServerSentEventRenderer

# Read memory is sized by the model's budget (``copilot_context.memory_char_budget``),
# not a fixed entry count or character constant: the budget decides how many
# records fit, and when text or records are dropped the rendered memory says so.


def _sanitize_read_memory(raw, provider=None) -> list[dict]:
    """Turn the client's ``read_memory`` into a list of memory records.

    The client sends prior read results as ``[{tool, result}]``; here they are
    compacted and trimmed to the model's read-memory budget, never to a fixed
    entry or character cap. A trimmed record (text omitted or dropped) is marked
    so the rendered memory tells the model to re-read it.
    """
    from plane.utils.copilot_context import memory_char_budget
    from plane.utils.copilot_memory import compact_result, trim_memory

    if not isinstance(raw, list):
        return []
    records = []
    for entry in raw:
        result = entry.get("result") if isinstance(entry, dict) else entry
        if not isinstance(result, dict):
            continue
        try:
            record = compact_result(result)
        except Exception:
            continue
        if record:
            records.append(record)
    return trim_memory(records, memory_char_budget(provider))


def _card_status_event(action_id, applied_or_failed: str, *, error=None, result=None, undoable=False) -> dict:
    """Build one per-card ``card_status`` SSE event for the resume stream."""
    event: dict = {"type": "card_status", "id": action_id, "status": applied_or_failed}
    if result is not None:
        event["result"] = result
    if error is not None:
        event["error"] = str(error)
    if applied_or_failed == "applied":
        event["undoable"] = bool(undoable)
    return event


def _sanitize_messages(raw) -> tuple[list[dict] | None, str | None]:
    """Validate the client's ``messages`` for a background turn.

    Only user/assistant turns are accepted; the system prompt and tool messages
    are built server-side by the worker. The whole transcript is kept — there is
    no fixed message cap — so the worker can budget it against the provider's
    context window and summarise the older turns, instead of silently dropping
    them. A message is never cut mid-word: it is kept whole, and a user message
    too large for the model's input is turned into a chat attachment (see
    :func:`_attachment_for_oversized_message`) instead.
    """
    if not isinstance(raw, list) or not raw:
        return None, "messages is required"
    sanitized = []
    for message in raw:
        if not isinstance(message, dict):
            return None, "Invalid message"
        role = message.get("role")
        content = message.get("content")
        if role not in ("user", "assistant") or not isinstance(content, str):
            return None, "Invalid message"
        sanitized.append({"role": role, "content": content})
    return sanitized, None


def _context_window_problem_response(provider):
    """A 400 response when the model is too small for the prompt and tools, else ``None``."""
    from plane.utils.copilot_context import context_budget_problem

    problem = context_budget_problem(provider)
    if problem:
        return Response({"error": problem, "code": "context_window_too_small"}, status=status.HTTP_400_BAD_REQUEST)
    return None


def _message_fits(content: str, provider) -> bool:
    """Whether one user message fits the model's input budget whole.

    The budget is the provider's context window minus the reserve for the system
    prompt, tool schemas and the completion (see ``copilot_context``). A message
    that fits is sent verbatim; one that does not becomes an attachment.
    """
    from plane.utils.copilot_context import conversation_budget, estimate_tokens

    return estimate_tokens(content) <= conversation_budget(provider)


def _attachment_for_oversized_message(user, slug: str, content: str) -> dict | None:
    """Store an oversized pasted message as a chat attachment, or ``None``.

    The pasted text is written as a ``FileAsset`` (``COPILOT_ATTACHMENT``) on the
    user's active session, exactly like a dropped file, so ``session_attachments``
    lists it on every turn and the model reads it through ``read_attachment``
    (paged). Returns the compact ``{id, name, type, size, characters}`` entry the
    client shows as a "Pasted text, N characters" chip; ``None`` when storage
    fails, so the caller can fall back to sending the text inline.
    """
    from uuid import uuid4

    from django.core.files.base import ContentFile

    from plane.utils.path_validator import sanitize_filename

    workspace = Workspace.objects.filter(slug=slug).first()
    if workspace is None:
        return None
    session = CopilotSession.objects.filter(
        user=user, workspace=workspace, is_archived=False, deleted_at__isnull=True
    ).first()
    if session is None:
        session = CopilotSession.objects.create(workspace=workspace, user=user)

    import hashlib

    from plane.utils.copilot_attachment import read_bytes

    name = "Pasted text"
    data = content.encode("utf-8")
    pasted_hash = hashlib.sha256(data).hexdigest()
    # Reuse the attachment when this chat already holds the same pasted text: a
    # long message stays in the transcript, so every later turn would otherwise
    # create a duplicate attachment.
    for existing in FileAsset.objects.filter(
        session=session,
        entity_type=FileAsset.EntityTypeContext.COPILOT_ATTACHMENT,
        user=user,
        workspace=workspace,
        is_deleted=False,
        is_uploaded=True,
    ).order_by("created_at"):
        existing_attrs = existing.attributes or {}
        if not existing_attrs.get("pasted_text"):
            continue
        # Match only on the content hash. A legacy row saved before the hash
        # existed is hashed from its stored bytes and matched only if equal —
        # never by size, which would let a different text of the same size be
        # replaced by the old one.
        existing_hash = existing_attrs.get("pasted_hash")
        if not existing_hash:
            stored = read_bytes(existing) if existing.asset else None
            if stored is None:
                continue
            existing_hash = hashlib.sha256(stored).hexdigest()
        if existing_hash != pasted_hash:
            continue
        needs_backfill = (
            not existing_attrs.get("pasted_hash")
            or existing_attrs.get("characters") != len(content)
        )
        if needs_backfill:
            existing.attributes = {
                **existing_attrs,
                "pasted_hash": existing_hash,
                "characters": len(content),
            }
            existing.save(update_fields=["attributes"])
        return {
            "id": str(existing.id),
            "name": existing_attrs.get("name") or name,
            "type": "text/plain",
            "size": existing_attrs.get("size") or len(data),
            "characters": len(content),
        }

    asset = FileAsset.objects.create(
        attributes={
            "name": name,
            "type": "text/plain",
            "size": len(data),
            "pasted_text": True,
            "pasted_hash": pasted_hash,
            "characters": len(content),
        },
        asset=f"{uuid4().hex}-pasted-text",
        size=len(data),
        user=user,
        created_by=user,
        updated_by=user,
        entity_type=FileAsset.EntityTypeContext.COPILOT_ATTACHMENT,
        workspace=workspace,
        session=session,
    )
    try:
        asset.asset.save(sanitize_filename(name) or "pasted-text", ContentFile(data), save=False)
        asset.is_uploaded = True
        asset.save(update_fields=["asset", "is_uploaded"])
    except Exception as exc:  # noqa: BLE001 - storage failure falls back to inline
        log_exception(exc)
        asset.delete()
        return None
    return {
        "id": str(asset.id),
        "name": name,
        "type": "text/plain",
        "size": len(data),
        "characters": len(content),
    }


def _convert_oversized_messages(user, slug: str, messages: list[dict], provider) -> tuple[list[dict], list[dict]]:
    """Turn any user message too large for the model into a chat attachment.

    Each oversized user message is stored as a ``FileAsset`` and its content is
    replaced with a one-line note naming the attachment, so the model reads the
    full text through ``read_attachment`` instead of receiving a silent cut. The
    returned attachment entries are what the client shows as "Pasted text, N
    characters" chips. A message that cannot be stored (storage failure) is left
    whole, so the user's words are never dropped.
    """
    converted: list[dict] = []
    pasted: list[dict] = []
    for message in messages:
        if message.get("role") != "user" or not isinstance(message.get("content"), str):
            converted.append(message)
            continue
        content = message["content"]
        if _message_fits(content, provider):
            converted.append(message)
            continue
        attachment = _attachment_for_oversized_message(user, slug, content)
        if attachment is None:
            # Storage failed: keep the text whole rather than dropping it.
            converted.append(message)
            continue
        pasted.append(attachment)
        # Also register the paste as a side document so the model can navigate it
        # with document_outline / document_read / document_find / document_quote,
        # never reading it front to back. Best-effort: a document registration
        # failure keeps the attachment path above.
        try:
            from plane.utils import copilot_documents

            copilot_documents.register_text(user, slug, "Pasted text", content)
        except Exception:  # noqa: BLE001 - the attachment still carries the text
            pass
        converted.append(
            {
                "role": "user",
                "content": (
                    f"I pasted a long text ({len(content):,} characters). It is attached to this chat as "
                    f"\"{attachment['name']}\" (attachment id: {attachment['id']}). Read it with "
                    f"`read_attachment` before answering."
                ),
            }
        )
    return converted, pasted


def _enqueue_turn(request, slug, kind, payload) -> CopilotTurn:
    """Create a turn row and hand it to the copilot worker queue."""
    from plane.bgtasks.copilot_turn_task import run_copilot_turn

    workspace = Workspace.objects.filter(slug=slug).first()
    turn = CopilotTurn.objects.create(
        user=request.user,
        workspace=workspace,
        kind=kind,
        payload=payload,
    )
    run_copilot_turn.delay(str(turn.id))
    return turn


#: The most visuals a turn may hand over to the user's own place action.
MAX_IMPORTED_VISUALS = 8

#: The largest visual source a turn may hand over. A diagram or a chart is a few
#: kilobytes; a document over this is the model shipping a whole page through the
#: chat instead of writing it with `insert_visual`, which also decides Vault
#: storage. Refusing here keeps the turn's stored payload small.
MAX_IMPORTED_VISUAL_CHARS = 512 * 1024

_MERMAID_KEYWORDS = {
    "graph",
    "flowchart",
    "sequenceDiagram",
    "classDiagram",
    "stateDiagram",
    "stateDiagram-v2",
    "erDiagram",
    "gantt",
    "pie",
    "journey",
    "mindmap",
    "timeline",
    "quadrantChart",
    "requirementDiagram",
    "gitGraph",
    "C4Context",
    "sankey-beta",
    "xychart-beta",
    "block-beta",
    "packet-beta",
    "architecture-beta",
}

_CHART_KINDS = ("bar", "line", "pie", "burndown")


def _imported_visual(raw) -> Optional[dict]:
    """One visual the turn hands to the chat's place action, or ``None``.

    The chat draws a visual the model shows before it is stored (the same thing
    it shows in a ```mermaid or ```html fence), and placing it is the user's own
    approved write. The list is a *copy of what the conversation already shows*,
    not a hidden extra payload: it is validated to exactly the shape
    ``insert_visual`` accepts, so a place action sends arguments the tool would
    have accepted from the model itself.

    Deliberately strict and silent: anything malformed is dropped, never
    corrected. Nothing here is executed — it only rides back in the transcript
    so the card can render it.
    """
    if not isinstance(raw, dict):
        return None
    kind = str(raw.get("kind") or "").strip().lower()
    caption = raw.get("caption")
    caption = caption.strip()[:200] if isinstance(caption, str) else ""
    title = raw.get("title")
    title = title.strip()[:200] if isinstance(title, str) else ""
    if kind == "mermaid":
        diagram = raw.get("diagram")
        if not isinstance(diagram, str) or not diagram.strip() or len(diagram) > MAX_IMPORTED_VISUAL_CHARS:
            return None
        first = next(
            (line.strip() for line in diagram.splitlines() if line.strip() and not line.strip().startswith("%%")), ""
        )
        if (first.split()[0] if first else "") not in _MERMAID_KEYWORDS:
            return None
        visual = {"kind": "mermaid", "diagram": diagram.strip()}
    elif kind == "chart":
        from plane.utils.copilot.visuals import VisualError, validate_chart

        try:
            chart = validate_chart(raw.get("chart"))
        except VisualError:
            return None
        visual = {"kind": "chart", "chart": chart}
    elif kind == "html":
        source = raw.get("html")
        if not isinstance(source, str) or not source.strip() or len(source) > MAX_IMPORTED_VISUAL_CHARS:
            return None
        visual = {"kind": "html", "html": source}
    else:
        return None
    if caption:
        visual["caption"] = caption
    if title and kind != "chart":
        visual["title"] = title
    return visual


def _sanitize_imported_visuals(raw) -> list[dict]:
    """The bounded, validated list of visuals a turn carries to the chat."""
    if not isinstance(raw, list):
        return []
    visuals = []
    for entry in raw:
        if len(visuals) >= MAX_IMPORTED_VISUALS:
            break
        visual = _imported_visual(entry)
        if visual is not None:
            visuals.append(visual)
    return visuals


def _merge_imported_visuals(previous, current) -> list[dict]:
    """The visuals a resumed turn shows: this turn's, plus any earlier one not repeated.

    The chat carries the whole conversation's visuals on every turn. A resume
    stores its own message, so it takes only the ones its propose turn did not
    already hold — otherwise approving one Place card would erase the visual the
    answer showed above it.
    """
    kept = list(previous or [])
    seen = {_visual_key(visual) for visual in kept}
    for visual in current or []:
        key = _visual_key(visual)
        if key in seen:
            continue
        seen.add(key)
        kept.append(visual)
    return kept[:MAX_IMPORTED_VISUALS]


def _visual_key(visual: dict) -> tuple:
    """A visual's identity, so a resent copy never renders twice."""
    return (visual.get("kind"), visual.get("diagram") or visual.get("html") or str(visual.get("chart") or ""))


class CopilotStreamEndpoint(BaseAPIView):
    """Start one copilot turn as a background job.

    The model loop no longer runs inside this request: the turn is created and
    enqueued on the copilot queue, and this endpoint returns its ``turn_id``.
    The client then streams ``GET turns/<id>/events``, so a dropped connection,
    a reload or a closed tab resumes from the turn's Redis stream instead of
    losing the answer. Any write is still emitted as ``tool_call_proposed`` and
    executed later through ``CopilotResumeEndpoint`` once approved.
    """

    throttle_classes = [CopilotTurnRateThrottle]

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER], level="WORKSPACE")
    def post(self, request, slug):
        messages, error = _sanitize_messages(request.data.get("messages"))
        if error:
            return Response({"error": error}, status=status.HTTP_400_BAD_REQUEST)

        # The copilot runs only on the user's own provider; it never falls back
        # to the instance key. A user without a personal provider gets a distinct
        # code the panel turns into a setup prompt instead of an error mid-chat.
        # A ``provider_id`` chosen in the chat's model picker overrides the
        # default for this conversation; it must be one of the user's own rows.
        provider_id = request.data.get("provider_id")
        try:
            if provider_id:
                provider = resolve_provider_by_id(request.user, str(provider_id))
                if provider is None:
                    return Response(
                        {"error": "Provider not found", "code": "provider_not_found"},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
            else:
                provider = require_personal_provider(request.user, task="chat")
        except AIProviderError as e:
            return Response({"error": str(e), "code": e.code}, status=status.HTTP_400_BAD_REQUEST)

        # A model too small for the system prompt and tools is refused plainly,
        # with the numbers, instead of silently starving the conversation.
        problem = _context_window_problem_response(provider)
        if problem is not None:
            return problem

        # A user message too large for the model's input is never cut: it becomes
        # a chat attachment the model reads through ``read_attachment``. The
        # message content is replaced with a one-line note naming the attachment.
        messages, pasted_attachments = _convert_oversized_messages(request.user, slug, messages, provider)

        # Refuse a turn that would spend the day's token budget before enqueuing,
        # so the user sees the clear error immediately instead of a dead turn.
        workspace = Workspace.objects.filter(slug=slug).first()
        try:
            check_token_budget(workspace, request.user)
        except CopilotBudgetError as e:
            return Response({"error": e.message, "code": e.code}, status=status.HTTP_429_TOO_MANY_REQUESTS)

        context = request.data.get("context") if isinstance(request.data.get("context"), dict) else None
        user = request.user
        # Prior turns' read results, replayed so the model remembers what it
        # already read. The client sends a bounded list; the worker trims again.
        memory = _sanitize_read_memory(request.data.get("read_memory"), provider)
        # The conversation's attachments, listed on every turn so the model
        # always knows which files exist in this chat.
        attachments = session_attachments(user, slug)
        # The conversation's stored documents (oversized pastes, large files and
        # tool results), so the client can list them and the model can navigate
        # them without losing any wording.
        documents = session_documents(user, slug)

        turn = _enqueue_turn(
            request,
            slug,
            CopilotTurn.KIND_PROPOSE,
            {
                "messages": messages,
                "context": context,
                "read_memory": memory,
                "session_attachments": attachments,
                "session_documents": documents,
                # The provider the user picked in the chat's model picker, so the
                # worker runs this turn on that model (not the default).
                "provider_id": str(provider.provider_id) if getattr(provider, "provider_id", None) else None,
                # The visuals the assistant already showed in the conversation,
                # carried back so its message can render them (and offer Place).
                "imported_visuals": _sanitize_imported_visuals(request.data.get("imported_visuals")),
            },
        )
        return Response(
            {"turn_id": str(turn.id), "pasted_attachments": pasted_attachments, "documents": documents},
            status=status.HTTP_201_CREATED,
        )


class CopilotInlineEditEndpoint(BaseAPIView):
    """One tool-free inline edit for the editor (``/ai``, selection menu, continue).

    Streams a single model call on the copilot provider with no tools, using the
    fenced document context. Token usage is captured from the stream and counted
    against the daily budget (card 16). The response is SSE with the same event
    shapes as the turn loop (``text_delta`` / ``done`` / ``error``).
    """

    renderer_classes = (ServerSentEventRenderer,)
    content_negotiation_class = AlwaysEventStream

    throttle_classes = [CopilotTurnRateThrottle]

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER], level="WORKSPACE")
    def post(self, request, slug):
        from plane.utils.ai_inline_edit import INLINE_EDIT_TASKS, stream_inline_edit

        task = request.data.get("task") if isinstance(request.data, dict) else None
        if not isinstance(task, str) or task not in INLINE_EDIT_TASKS:
            return Response(
                {"error": f"task must be one of: {', '.join(INLINE_EDIT_TASKS)}"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        prompt = request.data.get("prompt")
        prompt = prompt if isinstance(prompt, str) else ""
        selection = request.data.get("selection")
        selection = selection if isinstance(selection, str) else ""
        document = request.data.get("document")
        document = document if isinstance(document, str) else ""
        tone = request.data.get("tone")
        tone = tone if isinstance(tone, str) else ""
        language = request.data.get("language")
        language = language if isinstance(language, str) else ""

        # The inline edit runs on the user's own provider, like the copilot.
        try:
            provider = require_personal_provider(request.user, task="chat")
        except AIProviderError as e:
            return Response({"error": str(e), "code": e.code}, status=status.HTTP_400_BAD_REQUEST)

        workspace = Workspace.objects.filter(slug=slug).first()
        try:
            check_token_budget(workspace, request.user)
        except CopilotBudgetError as e:
            return Response({"error": e.message, "code": e.code}, status=status.HTTP_429_TOO_MANY_REQUESTS)

        def event_stream():
            usage = None
            try:
                for event in stream_inline_edit(
                    provider,
                    task=task,
                    prompt=prompt,
                    selection=selection,
                    document=document,
                    tone=tone,
                    language=language,
                ):
                    if event.get("type") == "done" and isinstance(event.get("usage"), dict):
                        usage = event.get("usage")
                    yield f"data: {json.dumps(event, default=str)}\n\n"
                record_copilot_usage(workspace, request.user, usage, calls=(usage or {}).get("calls") or 1)
            except Exception as e:
                log_exception(e)
                detail = str(e)[:200] or e.__class__.__name__
                yield (
                    "data: "
                    + json.dumps(
                        {
                            "type": "error",
                            "message": f"The inline edit stopped unexpectedly ({e.__class__.__name__}: {detail}).",
                        }
                    )
                    + "\n\n"
                )

        return sse_response(event_stream(), asgi=is_asgi(request))


def _suggestion_context(payload) -> dict:
    """The selection's situation, as the editor sent it, trimmed to known fields.

    Nothing here is trusted to be well-formed: it all belongs to a person who
    is typing, and a suggestion must never fail because a field arrived odd.
    """
    if not isinstance(payload, dict):
        return {}
    cleaned: dict = {}
    for key in (
        "text_kind",
        "document_type",
        "document_title",
        "surface",
        "state",
        "section_heading",
        "section_key",
        "block_type",
        "column_label",
        "row_label",
        "card_field",
        "card_label",
        "selection_shape",
        "near_text",
    ):
        value = payload.get(key)
        if isinstance(value, (str, int, float)) and str(value).strip():
            cleaned[key] = str(value)[:2000]
    for key in ("outline", "open_markers", "flags", "comment_threads"):
        value = payload.get(key)
        if isinstance(value, list):
            cleaned[key] = [str(item)[:500] for item in value if str(item).strip()][:32]
    if payload.get("selection_has_open") is True:
        cleaned["selection_has_open"] = True
    return cleaned


def _selection_suggestions_allowed(request) -> bool:
    """Whether inferred suggestions are on for this person (their own switch)."""
    from plane.db.models import UserCopilotSettings

    row = UserCopilotSettings.objects.filter(user=request.user).only("selection_suggestions_enabled").first()
    return row is None or row.selection_suggestions_enabled


class CopilotSelectionSuggestionsEndpoint(BaseAPIView):
    """What to do with the selected text: three to five actions for THIS selection.

    One tool-free call on the user's ``suggestions`` provider (a small, quick
    model when they pinned one), streamed as SSE so the dropdown fills in. An
    ``instant`` list is computed by rule from the selection alone and sent before
    the model is asked anything, so the dropdown is never empty and never waits.

    A missing provider, a spent budget or a model failure is a soft empty
    ``inferred`` list, never an error the editor has to handle: suggestions are a
    convenience and the instant rules still answer.
    """

    renderer_classes = (ServerSentEventRenderer,)
    content_negotiation_class = AlwaysEventStream

    throttle_classes = [CopilotTurnRateThrottle]

    def _instant_payload(self, selection: str, context: dict) -> dict:
        from plane.utils.ai_selection_suggestions import instant_suggestions

        return {"type": "instant", "items": instant_suggestions(selection, context)}

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER], level="WORKSPACE")
    def post(self, request, slug):
        from plane.utils.ai_provider import AGENT_SUGGESTIONS_TASK_KEY
        from plane.utils.ai_selection_suggestions import SUGGESTION_KINDS, stream_suggestions

        selection = request.data.get("selection") if isinstance(request.data, dict) else None
        selection = selection if isinstance(selection, str) else ""
        context = _suggestion_context(request.data.get("context") if isinstance(request.data, dict) else None)

        if not _selection_suggestions_allowed(request):
            return Response(
                {"error": "Selection suggestions are switched off.", "code": "disabled"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # A list the device kept from an earlier answer for this selection, offered when a
        # transient failure means the model cannot answer right now (see stream_suggestions).
        fallback = (
            [
                {key: item.get(key) for key in ("kind", "label", "instruction", "action") if item.get(key)}
                for item in (request.data.get("cached") or [])[:5]
                if isinstance(item, dict) and item.get("kind") in SUGGESTION_KINDS and item.get("label")
            ]
            if isinstance(request.data, dict)
            else []
        )

        provider = None
        disabled_reason = None
        try:
            provider = require_personal_provider(request.user, task=AGENT_SUGGESTIONS_TASK_KEY)
        except AIProviderError as e:
            disabled_reason = str(e)
        workspace = Workspace.objects.filter(slug=slug).first()
        if provider is not None:
            try:
                check_token_budget(workspace, request.user)
            except CopilotBudgetError as e:
                provider = None
                disabled_reason = str(e)

        def event_stream():
            yield f"data: {json.dumps(self._instant_payload(selection, context))}\n\n"
            if provider is None:
                yield (
                    "data: "
                    + json.dumps({"type": "suggestions", "items": [], "partial": False, "reason": disabled_reason})
                    + "\n\n"
                )
                yield f"data: {json.dumps({'type': 'done', 'usage': None})}\n\n"
                return
            usage = None
            try:
                for event in stream_suggestions(provider, selection=selection, context=context, fallback=fallback):
                    if event.get("type") == "done" and isinstance(event.get("usage"), dict):
                        usage = event.get("usage")
                    yield f"data: {json.dumps(event, default=str)}\n\n"
                record_copilot_usage(workspace, request.user, usage, calls=(usage or {}).get("calls") or 1)
            except Exception as e:  # noqa: BLE001 - a failed suggestion is an empty suggestion
                log_exception(e)
                yield (
                    "data: "
                    + json.dumps({"type": "error", "message": "The suggestions could not be generated."})
                    + "\n\n"
                )

        return sse_response(event_stream(), asgi=is_asgi(request))


class CopilotSelectionPicksEndpoint(BaseAPIView):
    """Record which kind of selection suggestion a person picked.

    The dropdown ranks the kinds that work in a given context first. Only the
    kind, the text kind and the templated section's key are stored — never the
    text, the suggestion or its label — so learning never keeps anyone's words.
    """

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER], level="WORKSPACE")
    def post(self, request, slug):
        from plane.db.models import CopilotSelectionPick
        from plane.utils.ai_selection_suggestions import SUGGESTION_KINDS, TEXT_KINDS

        data = request.data if isinstance(request.data, dict) else {}
        kind = str(data.get("kind") or "").strip().lower()
        if kind not in SUGGESTION_KINDS:
            return Response(
                {"error": f"kind must be one of: {', '.join(SUGGESTION_KINDS)}"}, status=status.HTTP_400_BAD_REQUEST
            )
        text_kind = str(data.get("text_kind") or "").strip().lower()
        if text_kind not in TEXT_KINDS:
            text_kind = ""
        section_key = str(data.get("section_key") or "").strip()[:255]
        workspace = Workspace.objects.filter(slug=slug).first()
        if workspace is None:
            return Response({"error": "Workspace not found"}, status=status.HTTP_404_NOT_FOUND)
        CopilotSelectionPick.objects.create(
            workspace=workspace,
            user=request.user,
            kind=kind,
            text_kind=text_kind,
            section_key=section_key,
        )
        return Response({"ok": True}, status=status.HTTP_201_CREATED)


class CopilotWorkItemSuggestionsEndpoint(BaseAPIView):
    """Suggest labels, an assignee, a priority and a module for a new work item.

    The create form calls this while the person types a title and description.
    One tool-free model call reads a catalogue of the project's own choices and
    returns ids from it; nothing is written, so no approval card is involved and
    the person applies each suggestion with a click. A missing provider or a
    provider failure is a soft empty answer, never an error the form has to
    handle: suggestions are a convenience.
    """

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER], level="PROJECT")
    def post(self, request, slug, project_id):
        from plane.utils.copilot_work_item_suggestions import (
            build_catalogue_for,
            filter_suggestions,
            suggest_work_item_attributes,
        )

        title = request.data.get("title") if isinstance(request.data, dict) else None
        title = title.strip() if isinstance(title, str) else ""
        if not title:
            return Response({"error": "title is required"}, status=status.HTTP_400_BAD_REQUEST)
        description = request.data.get("description")
        description = description if isinstance(description, str) else ""

        catalogue = build_catalogue_for(project_id, slug)
        if catalogue is None:
            return Response({"error": "Project not found"}, status=status.HTTP_404_NOT_FOUND)

        empty = {"label_ids": [], "assignee_id": None, "priority": None, "module_id": None, "state_id": None}
        try:
            provider = require_personal_provider(request.user, task="chat")
        except AIProviderError:
            # No provider yet: offer nothing rather than failing the form.
            return Response(empty, status=status.HTTP_200_OK)

        workspace = Workspace.objects.filter(slug=slug).first()
        try:
            check_token_budget(workspace, request.user)
        except CopilotBudgetError:
            # Over budget: the form simply shows no suggestions.
            return Response(empty, status=status.HTTP_200_OK)

        try:
            suggestions = suggest_work_item_attributes(
                provider, title=title, description=description, catalogue=catalogue
            )
            record_copilot_usage(workspace, request.user, None, calls=1)
            # Normalised once more at the HTTP edge, so the response shape is the
            # same whatever produced it, and re-validated against the catalogue
            # the request actually read (a second read could drift).
            return Response(filter_suggestions(suggestions, catalogue), status=status.HTTP_200_OK)
        except Exception as e:  # noqa: BLE001 - a failed suggestion is an empty suggestion
            log_exception(e)
            return Response(empty, status=status.HTTP_200_OK)


class CopilotTurnEventsEndpoint(BaseAPIView):
    """Stream one turn's events from its Redis stream, resumable by id.

    The client passes the last SSE ``id`` it saw (the Redis stream entry id) as
    ``Last-Event-ID``, so a reconnect or reload replays every event after it and
    never a duplicate. The stream closes after the turn's terminal event.
    """

    # An SSE client sends ``Accept: text/event-stream``. DRF's global renderer set is
    # JSON-only, so without these two lines content negotiation answers 406 before this
    # view ever runs. Same treatment as the template-generation stream.
    renderer_classes = (ServerSentEventRenderer,)
    content_negotiation_class = AlwaysEventStream

    # How long a blocking read waits for the next event before re-checking that
    # the turn is still running. The worker appends every event the moment it is
    # produced, so ``XREAD BLOCK`` returns at once and the reader never sleeps
    # between tokens; the timeout only bounds how long a dead worker can leave
    # the viewer waiting before the row's terminal status closes the stream.
    BLOCK_SECONDS = 1
    MAX_OPEN_SECONDS = 60 * 60 * 6  # exceed the longest possible model turn

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER], level="WORKSPACE")
    def get(self, request, slug, turn_id):
        turn = CopilotTurn.objects.filter(pk=turn_id, user=request.user, workspace__slug=slug).first()
        if turn is None:
            return Response({"error": "Turn not found"}, status=status.HTTP_404_NOT_FOUND)

        from plane.utils.copilot_turn_reader import TurnEventReader, terminal
        from plane.utils.copilot_turn_stream import read_events_after, redis_client

        last_id = request.query_params.get("last_id") or request.headers.get("Last-Event-ID") or None
        reader = TurnEventReader(turn.id, last_id, max_open_seconds=self.MAX_OPEN_SECONDS)

        def event_stream():
            redis = redis_client()
            while reader.next_block_ms(self.BLOCK_SECONDS * 1000):
                events = read_events_after(redis, str(turn.id), reader.last_id, block_ms=reader.block_ms)
                yield from reader.read(events)
                if reader.closed:
                    return
                # The worker appends every event the moment it has one, so a read
                # that waited its whole block saw nothing: the worker may have
                # died (it writes no ``done``), and a terminal row says so.
                if not events and terminal(turn.id):
                    break
            yield from reader.end_thinking()

        if is_asgi(request):
            return sse_response(self._async_event_stream(turn, reader), asgi=True)
        return sse_response(event_stream(), asgi=False)

    async def _async_event_stream(self, turn, reader):
        """The same stream as ``event_stream``, awaited on the event loop.

        A worker serves every request in one loop: a sync ``XREAD BLOCK`` there
        would freeze the worker for each block, so the read and the terminal-row
        check are awaited instead. The stream (and its Redis client) opens on the
        first chunk, so a refused request is still a plain error response.
        """
        from plane.utils.copilot_turn_async import read_events_after, redis_client
        from plane.utils.copilot_turn_reader import terminal_async

        redis = redis_client()
        try:
            while reader.next_block_ms(self.BLOCK_SECONDS * 1000):
                events = await read_events_after(redis, str(turn.id), reader.last_id, block_ms=reader.block_ms)
                frames = reader.read(events)
                if frames:
                    yield "".join(frames)
                if reader.closed:
                    return
                if not events and await terminal_async(turn.id):
                    break
            yield "".join(reader.end_thinking())
        finally:
            await redis.aclose()


class CopilotTurnCancelEndpoint(BaseAPIView):
    """Ask a running turn to stop between chunks or tool calls.

    "Stop" is a flag, not a kill: the worker finishes the chunk it is on, ends
    the turn as ``stopped``, and the stream emits a ``stopped`` event the panel
    renders as a marker. If the turn already finished the flag is a no-op.
    """

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER], level="WORKSPACE")
    def post(self, request, slug, turn_id):
        turn = CopilotTurn.objects.filter(pk=turn_id, user=request.user, workspace__slug=slug).first()
        if turn is None:
            return Response({"error": "Turn not found"}, status=status.HTTP_404_NOT_FOUND)

        from plane.utils.copilot_turn_stream import redis_client, set_cancelled

        if turn.status == CopilotTurn.STATUS_RUNNING:
            set_cancelled(redis_client(), str(turn.id))
        return Response({"turn_id": str(turn.id), "status": turn.status}, status=status.HTTP_200_OK)


class CopilotResumeEndpoint(BaseAPIView):
    """Continue a turn after the user decided on its cards.

    Receives the full transcript, the assistant turn the card belongs to (its
    tool calls and read results), and the whole decision: ``outcomes`` — one
    entry per proposed write — either ``{id, approved, arguments?}``,
    ``{id, rejected, note?}`` or ``{id, skipped}``. Executes only the approved
    subset, streams a per-card ``card_status`` event first, then streams the
    model continuation so it can finish with a short message or a second card.
    """

    # Streams raw SSE like the turn-events view, so it needs the same renderer and
    # negotiation override — ``Accept: text/event-stream`` must not 406 it either.
    renderer_classes = (ServerSentEventRenderer,)
    content_negotiation_class = AlwaysEventStream

    throttle_classes = [CopilotTurnRateThrottle]

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER], level="WORKSPACE")
    def post(self, request, slug):
        messages = request.data.get("messages")
        if not isinstance(messages, list) or not messages:
            return Response({"error": "messages is required"}, status=status.HTTP_400_BAD_REQUEST)

        sanitized = []
        for message in messages:
            role = message.get("role")
            content = message.get("content")
            if role not in ("user", "assistant") or not isinstance(content, str):
                return Response({"error": "Invalid message"}, status=status.HTTP_400_BAD_REQUEST)
            sanitized.append({"role": role, "content": content})

        turn = request.data.get("turn") if isinstance(request.data.get("turn"), dict) else None
        decision = request.data.get("decision") if isinstance(request.data.get("decision"), dict) else None
        if turn is None or decision is None:
            return Response({"error": "turn and decision are required"}, status=status.HTTP_400_BAD_REQUEST)
        outcomes = decision.get("outcomes")
        if not isinstance(outcomes, list):
            return Response({"error": "decision.outcomes must be a list"}, status=status.HTTP_400_BAD_REQUEST)

        # Same personal-provider rule as the stream endpoint: the resume runs the
        # model continuation, so it also refuses the instance fallback. A
        # ``provider_id`` picked in the chat's model picker overrides the default.
        provider_id = request.data.get("provider_id")
        try:
            if provider_id:
                provider = resolve_provider_by_id(request.user, str(provider_id))
                if provider is None:
                    return Response(
                        {"error": "Provider not found", "code": "provider_not_found"},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
            else:
                provider = require_personal_provider(request.user, task="chat")
        except AIProviderError as e:
            return Response({"error": str(e), "code": e.code}, status=status.HTTP_400_BAD_REQUEST)

        # A model too small for the system prompt and tools is refused plainly,
        # with the numbers, instead of silently starving the conversation.
        problem = _context_window_problem_response(provider)
        if problem is not None:
            return problem

        # A user message too large for the model's input is never cut: it becomes
        # a chat attachment the model reads through ``read_attachment``.
        sanitized, _pasted = _convert_oversized_messages(request.user, slug, sanitized, provider)

        context = request.data.get("context") if isinstance(request.data.get("context"), dict) else None
        user = request.user
        workspace = Workspace.objects.filter(slug=slug).first()

        # The resume continuation is a model call too, so it is subject to the
        # same daily budget and refused with the same clear error as a new turn.
        try:
            check_token_budget(workspace, user)
        except CopilotBudgetError as e:
            return Response({"error": e.message, "code": e.code}, status=status.HTTP_429_TOO_MANY_REQUESTS)

        disabled_tools = disabled_tools_for(workspace)
        memory = _sanitize_read_memory(request.data.get("read_memory"), provider)
        attachments = session_attachments(user, slug)
        documents = session_documents(user, slug)

        # A resume is stored as its own assistant message, so it carries the visuals
        # the conversation already shows — otherwise approving one Place card would
        # erase the visual the answer above it drew.
        imported_visuals = _sanitize_imported_visuals(request.data.get("imported_visuals"))

        # The continuation reuses the session's running summary (built by a prior
        # propose turn in the background), so the model still recalls the earlier
        # turns even though the resume only re-sends the recent transcript.
        session = active_copilot_session(user, slug)
        summary = session.summary if session is not None else ""

        # Budget the transcript against the model's context window, keeping the
        # largest verbatim tail that fits and folding the older turns into the
        # running summary — never a fixed message cap. When the folded turns are
        # not yet in the summary, summarise them here exactly as the background
        # turn does, so the dropped turns are recalled rather than lost.
        if sanitized:
            from plane.utils.copilot_context import (
                conversation_budget,
                fold_new_messages,
                plan_context,
                summarise_conversation,
                summary_char_budget,
            )

            plan = plan_context(
                sanitized,
                summary=summary,
                summary_count=session.summary_message_count if session is not None else 0,
                budget=conversation_budget(provider),
            )
            if plan.needs_summary and session is not None:
                new_turns = fold_new_messages(
                    sanitized,
                    session.summary_message_count,
                    plan.summary_count,
                )
                if new_turns:
                    from openai import OpenAI

                    session.summary = summarise_conversation(
                        OpenAI(api_key=provider.api_key, base_url=provider.base_url, timeout=180),
                        provider.model,
                        new_turns,
                        existing_summary=session.summary or "",
                        max_chars=summary_char_budget(provider),
                    )
                    session.summary_message_count = plan.summary_count
                    session.save(update_fields=["summary", "summary_message_count", "updated_at"])
                    summary = session.summary or ""
            sanitized = plan.messages

        card_status_events: list[dict] = []
        reconstructed_actions: list[dict] = []

        # A plan decision (a grouped job reviewed as one card) carries a
        # ``plan_id``; its steps run in order through ``decide_plan``, which stops
        # at the first failing step. A plain decision (individual cards) carries
        # only ``outcomes`` and is resolved per proposal below.
        plan_id = decision.get("plan_id") if isinstance(decision, dict) else None
        if plan_id:
            plan_result = decide_plan(user, workspace, str(plan_id), decision, disabled_tools)
            # Rebuild the assistant turn's write calls from the plan's step
            # proposals, so the model continuation sees the tools and arguments
            # that actually ran — never whatever the client re-sent.
            for step in plan_result.get("results") or []:
                if not isinstance(step, dict):
                    continue
                step_id = step.get("id")
                if not step_id:
                    continue
                proposal = CopilotProposal.objects.filter(pk=step_id, user=user, workspace=workspace).first()
                if proposal is None:
                    continue
                reconstructed_actions.append(
                    {
                        "id": str(step_id),
                        "tool": proposal.tool,
                        "arguments": proposal.edited_arguments or proposal.arguments or {},
                    }
                )
                if step.get("status") == "applied":
                    card_status_events.append(
                        _card_status_event(
                            str(step_id),
                            "applied",
                            result=step.get("result"),
                            undoable=proposal.undo_plan.get("undoable") is True
                            if isinstance(proposal.undo_plan, dict)
                            else False,
                        )
                    )
                elif step.get("status") == "failed":
                    card_status_events.append(
                        _card_status_event(
                            str(step_id),
                            "failed",
                            error=step.get("error") or (step.get("result") or {}).get("error"),
                            result=step.get("result"),
                        )
                    )
        else:
            # The server is the authority on every write: the proposal row carries the
            # tool and arguments exactly as proposed, so a decision cannot smuggle a
            # different tool or a non-editable argument past the approval card. Each
            # outcome is resolved under ``select_for_update`` — a double approve
            # replays the stored result instead of running the write twice, and an
            # expired proposal is refused here, not by a client-side timer.
            for outcome in outcomes:
                if not isinstance(outcome, dict):
                    continue
                proposal_id = outcome.get("id")
                if not proposal_id:
                    continue

                decided = decide_proposal(user, workspace, str(proposal_id), outcome, disabled_tools)

                tool = decided.get("tool")
                if tool is not None:
                    # Rebuild the assistant turn's write calls from the server's own
                    # record, so the model continuation sees the tool and arguments
                    # that actually ran (or the proposal, for an un-applied ruling) —
                    # never whatever the client re-sent.
                    reconstructed_actions.append(
                        {"id": str(proposal_id), "tool": tool, "arguments": decided.get("arguments") or {}}
                    )
                    outcome["arguments"] = decided.get("arguments") or {}

                status_value = decided.get("status")
                if status_value == "applied":
                    card_status_events.append(
                        _card_status_event(
                            str(proposal_id),
                            "applied",
                            result=decided.get("result"),
                            undoable=decided.get("undoable") is True,
                        )
                    )
                elif status_value == "failed":
                    card_status_events.append(
                        _card_status_event(
                            str(proposal_id),
                            "failed",
                            error=decided.get("error"),
                            result=decided.get("result"),
                        )
                    )
                # rejected / skipped / expired: no per-card event, mirroring the
                # pre-proposal flow — those cards were already decided in the panel.

        # The continuation is fed the proposal-backed turn (writes) plus the
        # client's captured read results, which are read-only data and safe.
        resume_turn_payload = {
            "id": turn.get("id") if isinstance(turn, dict) else None,
            "content": turn.get("content") if isinstance(turn, dict) else "",
            "actions": reconstructed_actions,
            "tool_results": turn.get("tool_results") if isinstance(turn, dict) else [],
        }

        # This message must keep the visuals the conversation already shows: the
        # client sent them, and a continuation's model round is a separate message
        # that cannot add to them. No event carries visuals in or out here.
        outcome_decision = decision
        merged_visuals = list(imported_visuals)

        # The chat's Place action approves a proposal it minted itself, which
        # belongs to no card of the turn being continued. The write has already
        # run above; there is nothing for the model to finish, so the stream
        # ends after the per-card outcome. Running a continuation anyway would
        # make a free model call — and could propose a write nobody asked for.
        continue_with_model = bool(reconstructed_actions)

        def event_stream():
            usage = None
            try:
                # The real per-card outcome streams before the model speaks, so a
                # failed write is visible on the card, not buried in the prose.
                for event in card_status_events:
                    yield f"data: {json.dumps(event, default=str)}\n\n"
                if not continue_with_model:
                    yield f"data: {json.dumps({'type': 'done', 'proposed': []})}\n\n"
                    return
                for event in resume_turn(
                    provider,
                    user,
                    slug,
                    sanitized,
                    context=context,
                    disabled_tools=disabled_tools,
                    memory=memory,
                    turn=resume_turn_payload,
                    decision=outcome_decision,
                    session_attachments=attachments,
                    session_documents=documents,
                    summary=summary,
                    imported_visuals=merged_visuals,
                ):
                    # The turn loop aggregates usage and emits it on the ``done``
                    # event; record it so a resume's model call counts too.
                    if event.get("type") == "done" and isinstance(event.get("usage"), dict):
                        usage = event.get("usage")
                    yield f"data: {json.dumps(event, default=str)}\n\n"
                record_copilot_usage(workspace, user, usage, calls=(usage or {}).get("calls") or 1)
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

        return sse_response(event_stream(), asgi=is_asgi(request))


class CopilotProposalCreateEndpoint(BaseAPIView):
    """Mint one pending proposal for a write the app itself asks for.

    The chat's Place action is the user's own approved write: they saw the visual
    and chose where it goes, so the app asks for the same ``insert_visual``
    proposal the model would have proposed and approves it at once. Minting it
    here — with the server's own builder, guards and undo — is what keeps a
    placed visual identical to a written one.

    The tool is fixed: this is not a general "propose anything" door. Only a
    write a surface of the app performs on the user's click is accepted, and the
    workspace's disabled tools still apply.
    """

    #: The writes a surface of the app may mint for itself, and why each is safe:
    #: each is a visual the person just approved by placing it.
    APP_PROPOSABLE_TOOLS = frozenset({"insert_visual"})

    MAX_ARGS_BYTES = 600 * 1024

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER], level="WORKSPACE")
    def post(self, request, slug):
        tool = str(request.data.get("tool") or "").strip()
        arguments = request.data.get("arguments")
        if tool not in self.APP_PROPOSABLE_TOOLS:
            return Response({"error": "That write cannot be requested this way."}, status=status.HTTP_400_BAD_REQUEST)
        if not isinstance(arguments, dict):
            return Response({"error": "arguments must be an object"}, status=status.HTTP_400_BAD_REQUEST)
        if len(json.dumps(arguments, default=str).encode("utf-8")) > self.MAX_ARGS_BYTES:
            return Response(
                {"error": "This visual is too large to place from the chat."}, status=status.HTTP_400_BAD_REQUEST
            )

        workspace = Workspace.objects.filter(slug=slug).first()
        if workspace is None:
            return Response({"error": "Workspace not found"}, status=status.HTTP_404_NOT_FOUND)
        if tool in disabled_tools_for(workspace):
            return Response({"error": "This action is turned off in this workspace."}, status=status.HTTP_403_FORBIDDEN)

        # The conversation a minted proposal belongs to is the user's live one:
        # ``create_proposal`` resolves it (and is a no-op without it), so a
        # proposal is never orphaned from the chat that shows its result.
        session = active_copilot_session(request.user, slug)
        if session is None:
            return Response(
                {"error": "There is no copilot conversation to place into."}, status=status.HTTP_400_BAD_REQUEST
            )

        proposal = create_proposal(request.user, slug, tool, arguments)
        if proposal is None:
            return Response({"error": "The proposal could not be created."}, status=status.HTTP_400_BAD_REQUEST)
        return Response(
            {
                "id": str(proposal.id),
                "tool": proposal.tool,
                "arguments": proposal.arguments,
                "proposed_at": proposal.created_at.isoformat(),
                "expires_at": proposal.expires_at.isoformat(),
                "editable_fields": [],
            },
            status=status.HTTP_201_CREATED,
        )


class CopilotProposalReproposeEndpoint(BaseAPIView):
    """Re-present an expired proposal to the user as a fresh, pending one.

    Expiry is a property of the proposal row, not of the card's intent: the
    write itself is still what the model proposed earlier. This endpoint mints a
    brand-new proposal with the same tool and arguments (and a fresh 24h window)
    and returns its new id, so a previously-applied proposal can never be
    re-sent under its old id and double-applied.
    """

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER], level="WORKSPACE")
    def post(self, request, slug, proposal_id):
        from plane.utils.ai_copilot import PROPOSAL_TTL

        workspace = Workspace.objects.filter(slug=slug).first()
        if workspace is None:
            return Response({"error": "Workspace not found"}, status=status.HTTP_404_NOT_FOUND)

        with transaction.atomic():
            previous = (
                CopilotProposal.objects.select_for_update()
                .filter(pk=proposal_id, user=request.user, workspace=workspace)
                .first()
            )
            if previous is None:
                return Response({"error": "Proposal not found"}, status=status.HTTP_404_NOT_FOUND)
            if previous.status in (CopilotProposal.STATUS_APPLIED, CopilotProposal.STATUS_FAILED):
                return Response(
                    {"error": "This proposal was already resolved and cannot be re-proposed."},
                    status=status.HTTP_409_CONFLICT,
                )

            session = previous.session
            from django.utils import timezone

            fresh = CopilotProposal.objects.create(
                session=session,
                user=request.user,
                workspace=workspace,
                tool=previous.tool,
                arguments=previous.arguments or {},
                editable_fields=list(previous.editable_fields or []),
                expires_at=timezone.now() + PROPOSAL_TTL,
            )

        payload = {
            "id": str(fresh.id),
            "proposal_id": str(fresh.id),
            "tool": fresh.tool,
            "arguments": fresh.arguments,
            "editable_fields": list(fresh.editable_fields or []),
            "proposed_at": fresh.created_at.isoformat(),
            "expires_at": fresh.expires_at.isoformat(),
            "description": describe_action(request.user, slug, fresh.tool, fresh.arguments or {}),
        }
        return Response(payload, status=status.HTTP_201_CREATED)


class CopilotProposalUndoEndpoint(BaseAPIView):
    """Undo an applied copilot change, any time, from the change history.

    Applies the proposal's stored inverse as the acting user. The live state is
    diffed against the post-write snapshot first: when it still matches the
    change is undone; when someone edited the touched fields since, the endpoint
    returns ``409`` with ``changed_fields`` and the caller chooses to undo only
    the untouched fields (``mode="untouched"``) or to undo anyway (``mode="force"``).
    """

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER], level="WORKSPACE")
    def post(self, request, slug, proposal_id):
        from plane.utils.ai_copilot import undo_proposal

        workspace = Workspace.objects.filter(slug=slug).first()
        if workspace is None:
            return Response({"error": "Workspace not found"}, status=status.HTTP_404_NOT_FOUND)

        mode = request.data.get("mode") if isinstance(request.data, dict) else None
        if mode not in (None, "", "default", "force", "untouched"):
            return Response({"error": "mode must be 'force' or 'untouched'"}, status=status.HTTP_400_BAD_REQUEST)

        result = undo_proposal(request.user, workspace, str(proposal_id), mode or "default")

        if result.get("status") == "conflict":
            return Response(
                {
                    "error": result.get("error") or "These fields were changed after the copilot's edit.",
                    "code": "conflict",
                    "changed_fields": result.get("changed_fields") or [],
                },
                status=status.HTTP_409_CONFLICT,
            )
        if result.get("status") == "not_undoable":
            return Response({"error": result["error"], "code": "not_undoable"}, status=status.HTTP_409_CONFLICT)
        if result.get("status") == "failed":
            code = "bad_request"
            return Response({"error": result["error"], "code": code}, status=status.HTTP_400_BAD_REQUEST)

        return Response(
            {
                "undone": True,
                "summary": result.get("summary"),
                "applied": result.get("applied"),
                "error": result.get("error"),
            },
            status=status.HTTP_200_OK,
        )


class CopilotProposalRedoEndpoint(BaseAPIView):
    """Re-run an undone copilot change, as the user, so undo remains reversible."""

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER], level="WORKSPACE")
    def post(self, request, slug, proposal_id):
        from plane.utils.ai_copilot import redo_proposal

        workspace = Workspace.objects.filter(slug=slug).first()
        if workspace is None:
            return Response({"error": "Workspace not found"}, status=status.HTTP_404_NOT_FOUND)

        result = redo_proposal(request.user, workspace, str(proposal_id))
        if result.get("status") == "failed":
            return Response({"error": result["error"], "code": "bad_request"}, status=status.HTTP_400_BAD_REQUEST)

        return Response({"redone": True, "result": result.get("result")}, status=status.HTTP_200_OK)


class CopilotPlanUndoEndpoint(BaseAPIView):
    """Undo every applied step of a grouped plan, in reverse order.

    Undo covers the whole plan: each applied step's stored inverse is applied as
    the acting user, newest first, so a plan is undone as one unit. A step that
    was never applied (skipped, rejected, or after a failure) has nothing to undo.
    """

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER], level="WORKSPACE")
    def post(self, request, slug, plan_id):
        from plane.utils.ai_copilot import undo_plan

        workspace = Workspace.objects.filter(slug=slug).first()
        if workspace is None:
            return Response({"error": "Workspace not found"}, status=status.HTTP_404_NOT_FOUND)

        mode = request.data.get("mode") if isinstance(request.data, dict) else None
        if mode not in (None, "", "default", "force", "untouched"):
            return Response({"error": "mode must be 'force' or 'untouched'"}, status=status.HTTP_400_BAD_REQUEST)

        result = undo_plan(request.user, workspace, str(plan_id), mode or "default")
        if result.get("status") == "failed":
            return Response(
                {"error": result.get("error") or "Nothing to undo", "code": "bad_request"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        return Response(
            {"undone": True, "undone_steps": result.get("undone"), "errors": result.get("errors")},
            status=status.HTTP_200_OK,
        )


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
