# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

# Python imports
import logging

# Django imports
from django.db import transaction

# App imports
from celery import shared_task
from plane.db.models import Notification, Page, PageComment
from plane.settings.redis import redis_instance
from plane.utils.exception_logger import log_exception
from plane.utils.page_notifications import (
    build_page_notifications,
    mention_ids,
    page_follower_ids,
    page_project_and_module,
    recipients_with_access,
)

logger = logging.getLogger("plane.worker")


def _thread_comment_ids(page_id, thread_id):
    return list(
        PageComment.objects.filter(page_id=page_id, thread_id=thread_id, deleted_at__isnull=True).values_list(
            "id", flat=True
        )
    )


def _thread_participants(page_id, thread_id, exclude_user_ids):
    """The people who already commented in the thread (excluding ``exclude_user_ids``)."""
    queryset = PageComment.objects.filter(page_id=page_id, thread_id=thread_id, deleted_at__isnull=True)
    excluded = [uid for uid in exclude_user_ids if uid]
    if excluded:
        queryset = queryset.exclude(actor_id__in=excluded)
    return set(queryset.values_list("actor_id", flat=True))


def _thread_quote(page_id, thread_id):
    """The quoted text of a thread's first anchor, for the notification."""
    comment = (
        PageComment.objects.filter(page_id=page_id, thread_id=thread_id, deleted_at__isnull=True)
        .order_by("created_at", "id")
        .first()
    )
    if comment is None:
        return ""
    return comment.quoted_text or ""


def _create_comment_notifications(
    page_id,
    project_id,
    comment_id,
    thread_id,
    actor_id,
    new_comment_mentions,
):
    """Create in-app notifications for a page comment create/edit.

    - New mentions (create: all; edit: only the ones the edit added) send a
      ``page_comment_mention``.
    - Replies in a thread notify the other commenters; a new thread notifies
      the page owner and its followers. Both use ``page_comment``.
    - The comment actor is never notified; users without access to the page are
      skipped by :func:`recipients_with_access`. No email is sent.
    """
    page = Page.objects.select_related("workspace").filter(pk=page_id).first()
    if page is None:
        return

    comments_in_thread = _thread_comment_ids(page.id, thread_id) if thread_id else []
    is_reply = bool(thread_id) and len(comments_in_thread) > 1
    previous_commenters = _thread_participants(page.id, thread_id, {actor_id}) if is_reply and thread_id else set()

    actor = _actor_for(actor_id)

    module_id = page_project_and_module(page)[2]
    quote = _thread_quote(page.id, thread_id) if thread_id else ""

    notifications = []

    # Mentioned users on the comment (new mentions only on edits).
    mentioned = set(new_comment_mentions) - {str(actor_id)} if actor_id else set(new_comment_mentions)
    if mentioned:
        allowed = recipients_with_access(page, project_id, mentioned)
        for user_id in allowed:
            notif, _ = build_page_notifications(
                page,
                project_id,
                module_id,
                actor,
                [user_id],
                "page_comment_mention",
                email_flag=None,
                snippet=quote,
                extra={"thread_id": str(thread_id) if thread_id else None, "comment_id": str(comment_id)},
            )
            notifications.extend(notif)

    # Thread reply / new thread: notify thread participants, or the owner and followers.
    reply_recipients = set()
    if is_reply:
        reply_recipients = {str(uid) for uid in previous_commenters}
        if actor_id:
            reply_recipients.discard(str(actor_id))
    else:
        # New thread: the owner and the page's followers hear about it (unless
        # they are the author).
        reply_recipients = {str(page.owned_by_id)} if page.owned_by_id else set()
        reply_recipients |= page_follower_ids(page)
        if actor_id:
            reply_recipients.discard(str(actor_id))

    reply_recipients -= {str(uid) for uid in mentioned}  # an explicit mention already notified them
    if reply_recipients:
        allowed = recipients_with_access(page, project_id, reply_recipients)
        for user_id in allowed:
            notif, _ = build_page_notifications(
                page,
                project_id,
                module_id,
                actor,
                [user_id],
                "page_comment",
                email_flag=None,
                snippet=quote,
                extra={"thread_id": str(thread_id) if thread_id else None, "comment_id": str(comment_id)},
            )
            notifications.extend(notif)

    with transaction.atomic():
        Notification.objects.bulk_create(notifications, batch_size=100)


def _actor_for(actor_id):
    from plane.db.models import User

    if not actor_id:
        return None
    return User.objects.filter(pk=actor_id).first()


@shared_task
def page_comment_notifications(
    page_id,
    project_id,
    comment_id,
    thread_id,
    actor_id,
    comment_html,
    old_comment_html,
    is_edit=False,
    origin=None,
):
    """Celery entry point for page comment mention and reply notifications."""
    try:
        if origin:
            try:
                redis_instance().set(str(page_id), origin, ex=600)
            except Exception:
                pass
        new_mentions = mention_ids(comment_html)
        old_mentions = mention_ids(old_comment_html) if is_edit else set()
        added_mentions = new_mentions - old_mentions
        _create_comment_notifications(
            page_id=str(page_id),
            project_id=str(project_id) if project_id else None,
            comment_id=str(comment_id),
            thread_id=str(thread_id) if thread_id else None,
            actor_id=str(actor_id) if actor_id else None,
            new_comment_mentions=added_mentions,
        )
    except Exception as e:
        log_exception(e)


@shared_task
def page_comment_resolved_notifications(page_id, project_id, thread_id, actor_id):
    """Notify a thread's participants (except the resolver) that it was resolved."""
    try:
        page = Page.objects.select_related("workspace").filter(pk=page_id).first()
        if page is None:
            return

        actor = _actor_for(actor_id)
        module_id = page_project_and_module(page)[2]
        quote = _thread_quote(page.id, thread_id)

        participants = _thread_participants(page.id, thread_id, {actor_id})
        if not participants:
            return

        allowed = recipients_with_access(page, project_id, {str(uid) for uid in participants})
        notifications = []
        for user_id in allowed:
            notif, _ = build_page_notifications(
                page,
                project_id,
                module_id,
                actor,
                [user_id],
                "page_comment_resolved",
                email_flag=None,
                snippet=quote,
                extra={"thread_id": str(thread_id) if thread_id else None},
            )
            notifications.extend(notif)

        with transaction.atomic():
            Notification.objects.bulk_create(notifications, batch_size=100)
    except Exception as e:
        log_exception(e)
