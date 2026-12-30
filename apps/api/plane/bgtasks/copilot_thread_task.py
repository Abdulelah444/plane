# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Answer an ``@copilot`` mention inside a comment thread.

One background job per mention comment:

1. Claim the mention with a ``CopilotThreadRun`` row (unique on the trigger
   comment, so a retried or raced delivery never posts a second reply).
2. Post the bot's reply row straight away, authored by the workspace's Copilot
   bot user, with an empty body — that row is the server-stamped thinking
   state the reader sees while the run works.
3. Give the model the thread context (quote or spot, the section around it,
   the whole thread, the document outline) and run the normal turn loop on the
   mentioning user's own provider. Reads run; writes are only proposed, as
   ``CopilotProposal`` rows linked to the run and shown as approval cards
   inside the thread.
4. Fill the reply body with the answer (Markdown rendered to editor HTML), or
   with the error when the run could not finish, and mark the run done/error.
"""

from __future__ import annotations

import logging
from html import escape

from celery import shared_task
from crum import set_current_user
from django.db import IntegrityError, transaction
from django.utils import timezone

from plane.db.models import (
    CopilotProposal,
    CopilotThreadRun,
    Issue,
    Page,
    PageComment,
    Project,
)
from plane.utils import ai_copilot
from plane.utils.ai_provider import AIProviderError, require_personal_provider
from plane.utils.copilot._helpers import _issue_identifier
from plane.utils.content_validator import validate_html_content
from plane.utils.copilot_thread import (
    EMPTY_REPLY,
    THREAD_REPLY_INSTRUCTION,
    copilot_bot_user,
    mention_text,
    mentions_copilot,
    thread_comments,
    thread_screen_context,
    thread_trigger_message,
)
from plane.utils.copilot_usage import CopilotBudgetError, check_token_budget, record_copilot_usage
from plane.utils.exception_logger import log_exception
from plane.utils.markdown_free_text import markdown_to_editor_html

logger = logging.getLogger("plane.worker")


@shared_task(name="plane.copilot.thread_reply")
def copilot_thread_reply(trigger_comment_id, target_kind, target_id, project_id, thread_id, actor_id):
    """Celery entry point: one Copilot reply inside the thread that mentioned it."""
    try:
        run_copilot_thread_reply(
            trigger_comment_id,
            target_kind,
            target_id,
            project_id,
            thread_id,
            actor_id,
        )
    except Exception as exc:  # noqa: BLE001 - a failed reply must never kill the worker
        log_exception(exc)


def run_copilot_thread_reply(
    trigger_comment_id,
    target_kind,
    target_id,
    project_id,
    thread_id,
    actor_id,
    *,
    provider=None,
):
    """Run one thread reply (also callable directly from tests).

    ``provider`` is resolved from the mentioning user when omitted.
    """
    trigger = PageComment.objects.select_related("actor").filter(pk=trigger_comment_id, deleted_at__isnull=True).first()
    if trigger is None:
        return None
    actor = trigger.actor
    if getattr(actor, "is_bot", False):
        return None
    if not mentions_copilot(mention_text(trigger)):
        return None
    if not thread_id:
        # Never start a thread unasked: a mention with no thread to answer in is ignored.
        return None

    project = Project.objects.select_related("workspace").filter(pk=project_id).first()
    if project is None:
        return None
    workspace = project.workspace

    if target_kind == "issue":
        target = Issue.objects.filter(pk=target_id, project_id=project.id).first()
    else:
        target = Page.objects.filter(pk=target_id, workspace=workspace).first()
    if target is None:
        return None

    target_filter = {"page_id": target.id} if target_kind == "page" else {"issue_id": target.id}

    run, created = _claim_run(workspace, project, target, target_kind, thread_id, trigger, actor)
    if not created:
        return run

    bot = copilot_bot_user(workspace)
    reply = _post_thinking_reply(target_kind, target, thread_id, bot, trigger)
    if reply is None:
        CopilotThreadRun.objects.filter(pk=run.pk).update(status=CopilotThreadRun.STATUS_ERROR, error="Thread not found")
        return run
    CopilotThreadRun.objects.filter(pk=run.pk).update(reply_comment=reply)

    comments = [c for c in thread_comments(target_kind, target.id, thread_id) if c.id != reply.id]
    title = target.name if target_kind == "page" else f"{_issue_identifier(target)} {target.name}"
    context = thread_screen_context(
        target_kind="page" if target_kind == "page" else "work_item",
        target_id=target.id,
        title=title,
        body_html=target.description_html or "",
        thread_id=thread_id,
        comments=comments,
    )

    text, error, usage = _run_model(
        run=run,
        workspace=workspace,
        user=actor,
        project=project,
        context=context,
        provider=provider,
    )
    html = _reply_html(text, error)
    _finish(reply, html)
    run.status = CopilotThreadRun.STATUS_ERROR if (error and not text.strip()) else CopilotThreadRun.STATUS_DONE
    run.error = error[:500]
    run.reply_comment = reply
    CopilotThreadRun.objects.filter(pk=run.pk).update(
        status=run.status,
        error=run.error,
        updated_at=timezone.now(),
    )
    if usage:
        try:
            record_copilot_usage(workspace, actor, usage, calls=usage.get("calls") or 1)
        except Exception as exc:  # noqa: BLE001 - usage is a receipt, never a gate
            log_exception(exc)
    if target_kind == "page":
        _notify_page_reply(target, project, reply, thread_id, bot)
    return run


def _claim_run(workspace, project, target, target_kind, thread_id, trigger, actor):
    """Create the run for this trigger comment once; a duplicate delivery returns it."""
    defaults = {
        "workspace": workspace,
        "project": project,
        "thread_id": str(thread_id),
        "user": actor,
        "status": CopilotThreadRun.STATUS_THINKING,
    }
    if target_kind == "issue":
        defaults["issue"] = target
    else:
        defaults["page"] = target
    try:
        with transaction.atomic():
            return CopilotThreadRun.objects.get_or_create(trigger_comment=trigger, defaults=defaults)
    except IntegrityError:
        return CopilotThreadRun.objects.filter(trigger_comment=trigger).first(), False


def _post_thinking_reply(target_kind, target, thread_id, bot, trigger):
    """The bot's reply row with an empty body: the thinking state, server-stamped."""
    root = (
        PageComment.objects.filter(
            thread_id=thread_id,
            deleted_at__isnull=True,
            **({"page_id": target.id} if target_kind == "page" else {"issue_id": target.id}),
        )
        .order_by("created_at", "id")
        .first()
    )
    if root is None:
        return None
    resolved_sibling = (
        PageComment.objects.filter(
            thread_id=thread_id,
            resolved_at__isnull=False,
            deleted_at__isnull=True,
            **({"page_id": target.id} if target_kind == "page" else {"issue_id": target.id}),
        )
        .order_by("resolved_at")
        .first()
    )
    set_current_user(bot)
    try:
        reply = PageComment.objects.create(
            **({"page_id": target.id} if target_kind == "page" else {"issue_id": target.id}),
            actor=bot,
            created_by=bot,
            updated_by=bot,
            comment_html="",
            thread_id=thread_id,
            anchor_kind=root.anchor_kind
            if root.anchor_kind in ("range", "spot")
            else ("range" if root.quoted_text else "spot"),
            quoted_text=root.quoted_text or "",
            anchor_prefix=root.anchor_prefix or "",
            anchor_suffix=root.anchor_suffix or "",
        )
        if resolved_sibling is not None:
            reply.resolved_at = resolved_sibling.resolved_at
            reply.resolved_by = resolved_sibling.resolved_by
            reply.save(update_fields=["resolved_at", "resolved_by", "updated_at"])
    finally:
        set_current_user(None)
    return reply


def _run_model(*, run, workspace, user, project, context, provider=None):
    """Run the normal turn loop for one reply; returns ``(text, error, usage)``."""
    if provider is None:
        try:
            provider = require_personal_provider(user, task="chat")
        except AIProviderError as exc:
            return "", str(exc), {}
    try:
        check_token_budget(workspace, user)
    except CopilotBudgetError as exc:
        return "", exc.message, {}

    disabled_tools = ai_copilot.disabled_tools_for(workspace)
    slug = workspace.slug
    parts: list[str] = []
    error = ""
    usage: dict = {}
    for event in ai_copilot.propose_turn(
        provider,
        user,
        slug,
        [thread_trigger_message()],
        context=context,
        disabled_tools=disabled_tools,
        extra_system=THREAD_REPLY_INSTRUCTION,
    ):
        kind = event.get("type")
        if kind == "text_delta":
            parts.append(event.get("text") or "")
        elif kind == "tool_call_proposed":
            action = event.get("action")
            if isinstance(action, dict) and action.get("id"):
                _link_proposal(action["id"], run, user)
        elif kind == "error":
            error = event.get("message") or "The copilot stopped unexpectedly."
        elif kind == "budget_exhausted":
            error = event.get("message") or error
        elif kind == "done":
            if isinstance(event.get("usage"), dict):
                usage = event["usage"]
    return "".join(parts), error, usage


def _link_proposal(action_id, run, user):
    """Attach the proposal the model just made to this thread run."""
    try:
        CopilotProposal.objects.filter(pk=action_id, user=user).update(thread_run=run, source="thread")
    except Exception as exc:  # noqa: BLE001 - a stub id in tests is not a proposal
        logger.debug("Could not link proposal %s to thread run: %s", action_id, exc)


def _reply_html(text: str, error: str) -> str:
    """The bot reply body: rendered Markdown, or the error message when it failed."""
    body = (text or "").strip()
    if body:
        html = markdown_to_editor_html(body)
    else:
        message = (error or "").strip() or EMPTY_REPLY
        html = f"<p>{escape(message)}</p>"
    is_valid, _, clean = validate_html_content(html)
    if is_valid and (clean or "").strip():
        return clean
    return f"<p>{escape((text or error or EMPTY_REPLY).strip())}</p>"


def _finish(reply, html):
    set_current_user(reply.actor)
    try:
        reply.comment_html = html
        reply.save()
    finally:
        set_current_user(None)


def _notify_page_reply(page, project, reply, thread_id, bot):
    """Tell the thread's participants (in-app) that the Copilot replied."""
    try:
        from plane.bgtasks.page_notification_task import page_comment_notifications

        page_comment_notifications.delay(
            page_id=str(page.id),
            project_id=str(project.id),
            comment_id=str(reply.id),
            thread_id=str(thread_id) if thread_id else None,
            actor_id=str(bot.id),
            comment_html=reply.comment_html or "",
            old_comment_html=None,
            is_edit=False,
        )
    except Exception as exc:  # noqa: BLE001 - a missing broker must not undo the reply
        logger.debug("Could not queue the thread reply notification: %s", exc)
