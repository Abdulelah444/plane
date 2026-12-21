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

from celery import shared_task
from django.db import close_old_connections

from plane.db.models import CopilotMessage, CopilotTurn
from plane.utils import ai_copilot
from plane.utils.ai_provider import AIProviderError, require_personal_provider
from plane.utils.copilot_turn_stream import (
    append_event,
    is_cancelled,
    redis_client,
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

    if provider is None:
        try:
            provider = require_personal_provider(user, task="chat")
        except AIProviderError as exc:
            _fail(turn, redis, f"The copilot could not run: {exc}")
            return

    messages = payload.get("messages") or []
    context = payload.get("context")
    memory = payload.get("read_memory") or []
    attachments = payload.get("session_attachments") or []
    disabled_tools = ai_copilot.disabled_tools_for(workspace)

    # Only the propose path runs in the background today; the resume continuation
    # is short and stays synchronous on the request thread.
    generator = ai_copilot.propose_turn(
        provider,
        user,
        slug,
        messages,
        context=context,
        disabled_tools=disabled_tools,
        memory=memory,
        session_attachments=attachments,
    )

    text_parts: list[str] = []
    cards: list[dict] = []
    tool_results: list[dict] = []
    error = ""
    saw_terminal = False

    try:
        for event in generator:
            # Between events = between model chunks and between tool calls, so a
            # stop request is honoured within one chunk.
            if cancelled():
                append_event(redis, turn_id, {"type": "stopped"})
                append_event(redis, turn_id, {"type": "done", "proposed": cards, "stopped": True})
                _persist(turn, "".join(text_parts), cards, tool_results)
                _set_status(turn, CopilotTurn.STATUS_STOPPED)
                return

            append_event(redis, turn_id, event)
            if event.get("type") == "text_delta":
                text_parts.append(event.get("text") or "")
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
            elif event.get("type") == "error":
                error = event.get("message") or "The copilot stopped unexpectedly."
            elif event.get("type") in TERMINAL_EVENT_TYPES:
                saw_terminal = True

        _persist(turn, "".join(text_parts), cards, tool_results, error=error)
        _set_status(turn, CopilotTurn.STATUS_ERROR if error and not saw_terminal else CopilotTurn.STATUS_DONE)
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
                )
                _set_status(turn, CopilotTurn.STATUS_ERROR)
        except Exception:  # noqa: BLE001 - never mask the original failure
            pass


def _fail(turn, redis, message: str) -> None:
    append_event(redis, turn.pk, {"type": "error", "message": message})
    _set_status(turn, CopilotTurn.STATUS_ERROR, error=message)


def _session_for(turn):
    """The turn's session, resolved (and created) once its user/workspace known."""
    if turn.session_id is not None:
        return turn.session
    return ai_copilot.active_copilot_session(turn.user, turn.workspace.slug)


def _persist(turn, content: str, cards: list[dict], tool_results: list[dict], *, error: str = "") -> None:
    """Persist the assistant message this turn produced, once per turn.

    Appending is idempotent per turn (the worker runs once), and the client's
    full-transcript snapshot remains the fallback that reconciles two tabs; a
    reload after a dropped connection reads these rows back from the session.
    """
    session = _session_for(turn)
    if session is None:
        return
    sequence = CopilotMessage.objects.filter(session=session).count()
    message = CopilotMessage.objects.create(
        session=session,
        role=CopilotMessage.ROLE_ASSISTANT,
        content=content,
        sequence=sequence,
        cards=cards,
        tool_results=tool_results,
        error=error,
    )
    # Keep only the latest message reference on the turn row, and track the
    # session so a later cancel/reload can find the conversation.
    CopilotTurn.objects.filter(pk=turn.pk).update(session=session, message=message)


def _set_status(turn, status: str, *, error: str = "") -> None:
    """Advance a turn row to a terminal status."""
    update_fields = {"status": status}
    if error:
        update_fields["error"] = error[:500]
    CopilotTurn.objects.filter(pk=turn.pk).update(**update_fields)