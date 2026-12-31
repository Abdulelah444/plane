# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Run one copilot turn in the background.

The HTTP stream endpoint no longer holds the model loop open: it creates a
``CopilotTurn`` row, enqueues this task on the dedicated ``copilot`` queue and
returns the ``turn_id``. This task resolves the user's provider, runs the turn
loop, writes every event to the turn's Redis stream, persists the assistant
message itself, and ends the turn ``done`` / ``stopped`` / ``error``. "Stop"
only sets a cancel flag the task checks between chunks and tool calls.
"""

from __future__ import annotations

from typing import Optional

from celery import shared_task
from django.db import close_old_connections
from django.utils import timezone

from plane.db.models import CopilotMessage, CopilotTurn
from plane.utils import ai_copilot
from plane.utils.ai_provider import AIProviderError, require_personal_provider
from plane.utils.copilot_turn_stream import (
    append_event,
    is_cancelled,
    redis_client,
)
from plane.utils.copilot_usage import CopilotBudgetError, check_token_budget, record_copilot_usage
from plane.utils.copilot_context import (
    context_budget_problem,
    conversation_budget,
    fold_new_messages,
    plan_context,
    summarise_conversation,
    summary_char_budget,
)
from plane.utils.exception_logger import log_exception

# Event types that finish a turn's stream. ``done`` is the loop's normal ending;
# ``error`` is a provider/stream failure; ``stopped`` is a user cancel.
TERMINAL_EVENT_TYPES = ("done", "error", "stopped")


@shared_task(name="plane.copilot.turn")
def run_copilot_turn(turn_id):
    """Celery entry point: run one background copilot turn to completion."""
    _run_turn(str(turn_id), manage_connections=True)


def _run_turn(turn_id, *, redis=None, provider=None, cancel_check=None, manage_connections=True):
    """Run a turn, optionally with injected collaborators for tests.

    ``redis`` is the Redis client (the shared one when omitted), ``provider`` a
    pre-resolved provider (re-resolved from the user when omitted), and
    ``cancel_check`` a callable the turn consults between events — the user's
    cancel flag when omitted.
    """
    if manage_connections:
        # A worker process must not carry a connection inherited from a parent.
        close_old_connections()
    try:
        _run_turn_inner(turn_id, redis=redis, provider=provider, cancel_check=cancel_check)
    finally:
        if manage_connections:
            close_old_connections()


def _run_turn_inner(turn_id, *, redis, provider, cancel_check):
    redis = redis or redis_client()
    cancelled = (lambda: bool(cancel_check())) if cancel_check is not None else (lambda: is_cancelled(redis, turn_id))

    turn = CopilotTurn.objects.select_related("user", "workspace").get(pk=turn_id)
    user = turn.user
    workspace = turn.workspace
    slug = workspace.slug
    payload = turn.payload or {}

    # Defence in depth: the HTTP endpoint checks the budget before enqueuing,
    # but the worker re-checks so a turn that was queued while under budget and
    # dequeued after the day's spend crossed it is refused with the same clear
    # message instead of running up an overage.
    try:
        check_token_budget(workspace, user)
    except CopilotBudgetError as exc:
        _fail(turn, redis, exc.message)
        return

    if provider is None:
        try:
            provider = require_personal_provider(user, task="chat")
        except AIProviderError as exc:
            _fail(turn, redis, f"The copilot could not run: {exc}")
            return

    # A model too small for the system prompt and tools is refused plainly,
    # with the numbers, instead of silently starving the conversation.
    problem = context_budget_problem(provider)
    if problem:
        _fail(turn, redis, problem)
        return

    messages = payload.get("messages") or []
    context = payload.get("context")
    memory = payload.get("read_memory") or []
    attachments = payload.get("session_attachments") or []
    disabled_tools = ai_copilot.disabled_tools_for(workspace)

    # Budget the conversation against the provider's context window, folding the
    # older turns into the running summary (generated here, in the background,
    # with the same provider) so the model always sees a coherent, in-budget view.
    # The session holds the running summary; the transcript comes from the client's
    # request, which carries the whole conversation (not just the recent window).
    summary = ""
    try:
        session = _session_for(turn)
    except Exception:  # noqa: BLE001 - a missing session must not block the turn
        session = None
    if session is not None and messages:
        budget = conversation_budget(provider)
        plan = plan_context(
            messages,
            summary=session.summary or "",
            summary_count=session.summary_message_count,
            budget=budget,
        )
        if plan.needs_summary:
            new_turns = fold_new_messages(messages, session.summary_message_count, plan.summary_count)
            session.summary = summarise_conversation(
                ai_copilot.OpenAI(api_key=provider.api_key, base_url=provider.base_url, timeout=180),
                provider.model,
                new_turns,
                existing_summary=session.summary or "",
                max_chars=summary_char_budget(provider),
            )
            session.summary_message_count = plan.summary_count
            session.save(update_fields=["summary", "summary_message_count", "updated_at"])
        messages = plan.messages
        summary = session.summary or ""

    # Only the propose path runs in the background today; the resume continuation
    # is short and stays synchronous on the request thread.
    # The conversation's read-result cache survives turns: load it from the
    # session and hand it in place, so ``_loop`` reuses reads already answered.
    read_cache: dict = {}
    try:
        if session is not None:
            read_cache = dict(session.read_cache or {})
    except Exception:  # noqa: BLE001 - a missing cache column must not block a turn
        read_cache = {}
    generator = ai_copilot.propose_turn(
        provider,
        user,
        slug,
        messages,
        context=context,
        disabled_tools=disabled_tools,
        memory=memory,
        session_attachments=attachments,
        summary=summary,
        read_cache=read_cache,
    )

    text_parts: list[str] = []
    # The turn's thinking-and-steps timeline, in arrival order.
    timeline: list[dict] = []
    # The server's own wall-clock for the turn, so a reload renders the same
    # duration as the live run (the client's ``startedAt`` is its own clock).
    turn_started_at = timezone.now()
    cards: list[dict] = []
    tool_results: list[dict] = []
    error = ""
    trace_id = ""
    saw_terminal = False
    # The turn loop aggregates usage across rounds and emits it on the ``done``
    # event; default to zero so a cancelled or prefix-failed turn still records.
    usage = {"prompt_tokens": 0, "completion_tokens": 0, "cached_tokens": 0, "calls": 0}
    # What the model itself was given this turn. Stored on the message so an
    # exported chat can show why the answer came out the way it did.
    turn_meta = _turn_meta(context, summary)

    try:
        for event in generator:
            # Between events = between model chunks and between tool calls, so a
            # stop request is honoured within one chunk.
            if cancelled():
                append_event(redis, turn_id, {"type": "stopped"})
                append_event(redis, turn_id, {"type": "done", "proposed": cards, "stopped": True})
                _persist(
                    turn,
                    "".join(text_parts),
                    cards,
                    tool_results,
                    usage=usage,
                    turn_meta=turn_meta,
                    thinking=timeline,
                    started_at=turn_started_at,
                )
                _set_status(turn, CopilotTurn.STATUS_STOPPED)
                record_copilot_usage(workspace, user, usage, calls=usage.get("calls") or 1)
                _save_read_cache(session, read_cache)
                return

            seq = append_event(redis, turn_id, event)
            if event.get("type") == "text_delta":
                text_parts.append(event.get("text") or "")
            elif event.get("type") == "reasoning_delta":
                # Thinking and steps are one timeline, in the order they were
                # said, so a reload shows thought, steps, thought, steps, answer.
                _append_thinking(timeline, "thought", event.get("text") or "", seq=seq)
            elif event.get("type") == "reasoning_done":
                _close_thought(timeline, event.get("seconds"))
            elif event.get("type") == "step":
                # A plumbing step (loading tools) still reaches the store, but the
                # visible timeline omits it; the admin debug view reads it from
                # here. It is kept in order with its sequence number.
                _append_thinking(
                    timeline,
                    "step",
                    event.get("text") or "",
                    call_id=event.get("call_id"),
                    seq=seq,
                    internal=event.get("internal"),
                )
            elif event.get("type") == "tool_call_proposed":
                action = event.get("action")
                if isinstance(action, dict):
                    cards.append(action)
            elif event.get("type") == "tool_result":
                tool_results.append(
                    {
                        "id": event.get("id"),
                        "tool": event.get("tool"),
                        "arguments": event.get("arguments") or {},
                        "result": event.get("result") or {},
                    }
                )
                # File the result onto the step that names this call, so a
                # reloaded chat shows each step with what it actually returned.
                _attach_result(
                    timeline, event.get("id"), event.get("tool"), event.get("arguments"), event.get("result")
                )
            elif event.get("type") == "error":
                error = event.get("message") or "The copilot stopped unexpectedly."
            elif event.get("type") in TERMINAL_EVENT_TYPES:
                saw_terminal = True
                event_usage = event.get("usage")
                if isinstance(event_usage, dict):
                    usage = event_usage
                event_trace_id = event.get("trace_id")
                if event_trace_id:
                    trace_id = str(event_trace_id)

        _persist(
            turn,
            "".join(text_parts),
            cards,
            tool_results,
            error=error,
            usage=usage,
            trace_id=trace_id,
            turn_meta=turn_meta,
            thinking=timeline,
        )
        _set_status(
            turn,
            CopilotTurn.STATUS_ERROR if error and not saw_terminal else CopilotTurn.STATUS_DONE,
        )
        record_copilot_usage(workspace, user, usage, calls=usage.get("calls") or 1)
        _save_read_cache(session, read_cache)
    except Exception as exc:  # noqa: BLE001 - a failing turn must still record itself
        log_exception(exc)
        detail = str(exc)[:200] or exc.__class__.__name__
        try:
            append_event(
                redis,
                turn_id,
                {"type": "error", "message": f"The copilot stopped unexpectedly ({exc.__class__.__name__}: {detail})."},
            )
            turn = CopilotTurn.objects.filter(pk=turn.pk).first()
            if turn is not None:
                _persist(
                    turn,
                    "".join(text_parts),
                    cards,
                    tool_results,
                    error=f"The copilot stopped unexpectedly ({detail})",
                    usage=usage,
                    turn_meta=turn_meta,
                    thinking=timeline,
                    started_at=turn_started_at,
                )
                _set_status(turn, CopilotTurn.STATUS_ERROR)
        except Exception:  # noqa: BLE001 - never mask the original failure
            pass


def _attach_result(timeline: list[dict], call_id, tool, arguments, result) -> None:
    """Give the step naming ``call_id`` its tool, arguments and result."""
    if not call_id:
        return
    for entry in reversed(timeline):
        if entry.get("kind") == "step" and entry.get("call_id") == call_id:
            entry["tool"] = tool
            entry["arguments"] = arguments or {}
            entry["result"] = result or {}
            return


def _append_thinking(timeline: list[dict], kind: str, text: str, call_id=None, seq=None, internal=False) -> None:
    """Add text to the timeline, in the order it was said.

    A thought streams in pieces, so consecutive thought pieces grow one entry —
    that is what makes the panel read "thought, steps, thought, steps". A step
    is always its own entry: two reads are two lines, and each keeps the tool
    call it names so its result can be filed onto the same entry.

    ``seq`` is the Redis stream entry id this entry was written under — the
    turn's sequence number, stored so a reload renders the same order. An
    ``internal`` step is plumbing (loading tools); the client omits it from the
    visible timeline but a debug view can still read it here.
    """
    if not text:
        return
    if kind == "thought" and timeline and timeline[-1]["kind"] == kind:
        timeline[-1]["text"] += text
        return
    entry = {"kind": kind, "text": text}
    if call_id:
        entry["call_id"] = call_id
    if seq:
        entry["seq"] = seq
    if internal:
        entry["internal"] = True
    timeline.append(entry)


def _close_thought(timeline: list[dict], seconds) -> None:
    """Record how long the latest thought ran, for "Thought for 12s"."""
    if not isinstance(seconds, int):
        return
    for entry in reversed(timeline):
        if entry["kind"] == "thought":
            entry["seconds"] = seconds
            return


def _fail(turn, redis, message: str) -> None:
    append_event(redis, turn.pk, {"type": "error", "message": message})
    _set_status(turn, CopilotTurn.STATUS_ERROR, error=message)


def _session_for(turn):
    """The turn's session, resolved (and created) once its user/workspace known."""
    if turn.session_id is not None:
        return turn.session
    return ai_copilot.active_copilot_session(turn.user, turn.workspace.slug)


def _save_read_cache(session, read_cache: dict) -> None:
    """Persist the conversation's read-result cache onto the session, best-effort."""
    if session is None or not read_cache:
        return
    try:
        session.read_cache = read_cache
        session.save(update_fields=["read_cache", "updated_at"])
    except Exception:  # noqa: BLE001 - a cache save must never fail a turn
        pass


def _persist(
    turn,
    content: str,
    cards: list[dict],
    tool_results: list[dict],
    *,
    error: str = "",
    usage: Optional[dict] = None,
    trace_id: str = "",
    turn_meta: Optional[dict] = None,
    thinking: Optional[list[dict]] = None,
    started_at=None,
) -> None:
    """Persist the assistant message this turn produced, once per turn.

    Appending is idempotent per turn (the worker runs once), and the client's
    full-transcript snapshot remains the fallback that reconciles two tabs; a
    reload after a dropped connection reads these rows back from the session.
    ``usage`` is the turn loop's summed token usage, written onto the message so
    the transcript itself answers "what did this answer cost". ``trace_id`` is
    the turn's W3C trace id (empty when tracing is off), kept on both the
    message and the turn so the transcript links back to Langfuse. ``turn_meta``
    is what the model was given (the conversation summary and the screen
    context), kept only for the chat export.
    """
    session = _session_for(turn)
    if session is None:
        return
    usage = usage or {}
    finished_at = timezone.now()
    duration = int((finished_at - started_at).total_seconds()) if started_at is not None else 0
    sequence = CopilotMessage.objects.filter(session=session).count()
    message = CopilotMessage.objects.create(
        session=session,
        role=CopilotMessage.ROLE_ASSISTANT,
        content=content,
        sequence=sequence,
        cards=cards,
        tool_results=tool_results,
        error=error,
        prompt_tokens=int(usage.get("prompt_tokens") or 0),
        completion_tokens=int(usage.get("completion_tokens") or 0),
        cached_tokens=int(usage.get("cached_tokens") or 0),
        trace_id=trace_id or "",
        turn_meta=turn_meta or {},
        thinking=thinking or [],
        started_at=started_at,
        finished_at=finished_at if started_at is not None else None,
        duration_seconds=int(duration) if duration > 0 else 0,
    )
    # Keep only the latest message reference on the turn row, and track the
    # session so a later cancel/reload can find the conversation.
    CopilotTurn.objects.filter(pk=turn.pk).update(
        session=session,
        message=message,
        prompt_tokens=int(usage.get("prompt_tokens") or 0),
        completion_tokens=int(usage.get("completion_tokens") or 0),
        cached_tokens=int(usage.get("cached_tokens") or 0),
        trace_id=trace_id or "",
    )


def _turn_meta(context, summary: str) -> dict:
    """What the model was given for this turn: its running summary and the screen.

    Bounded so a huge screen payload cannot bloat the message row; the export
    truncates again anyway, this only caps what is stored.
    """
    meta: dict = {}
    if summary:
        meta["summary"] = summary[:8000]
    if isinstance(context, dict) and context.get("screen"):
        meta["screen"] = context["screen"]
    return meta


def _set_status(turn, status: str, *, error: str = "") -> None:
    """Advance a turn row to a terminal status."""
    update_fields = {"status": status}
    if error:
        update_fields["error"] = error[:500]
    CopilotTurn.objects.filter(pk=turn.pk).update(**update_fields)
