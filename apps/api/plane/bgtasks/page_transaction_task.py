# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

# Python imports
import logging

# Django imports
from django.utils import timezone

# Third-party imports
from bs4 import BeautifulSoup

# App imports
from celery import shared_task
from plane.db.models import EmailNotificationLog, Notification, Page, PageLog, User
from plane.settings.redis import redis_instance
from plane.utils.exception_logger import log_exception
from plane.utils.page_notifications import (
    build_page_notifications,
    page_project_and_module,
    parse_user_mentions,
    recipients_with_access,
)

logger = logging.getLogger("plane.worker")

COMPONENT_MAP = {
    "mention-component": {
        "attributes": ["id", "entity_identifier", "entity_name", "entity_type"],
        "extract": lambda m: {
            "entity_name": m.get("entity_name"),
            "entity_type": None,
            "entity_identifier": m.get("entity_identifier"),
        },
    },
    "image-component": {
        "attributes": ["id", "src"],
        "extract": lambda m: {
            "entity_name": "image",
            "entity_type": None,
            "entity_identifier": m.get("src"),
        },
    },
}

component_map = {
    **COMPONENT_MAP,
}


def extract_all_components(description_html):
    """
    Extracts all component types from the HTML value in a single pass.
    Returns a dict mapping component_type -> list of extracted entities.
    """
    try:
        if not description_html:
            return {component: [] for component in component_map.keys()}

        soup = BeautifulSoup(description_html, "html.parser")
        results = {}

        for component, config in component_map.items():
            attributes = config.get("attributes", ["id"])
            component_tags = soup.find_all(component)

            entities = []
            for tag in component_tags:
                entity = {attr: tag.get(attr) for attr in attributes}
                entities.append(entity)

            results[component] = entities

        return results

    except Exception:
        return {component: [] for component in component_map.keys()}


def get_entity_details(component: str, mention: dict):
    """
    Normalizes mention attributes into entity_name, entity_type, entity_identifier.
    """
    config = component_map.get(component)
    if not config:
        return {"entity_name": None, "entity_type": None, "entity_identifier": None}
    return config["extract"](mention)


def _body_mentions(html):
    """User mentions in a page body as ``(transaction_id, user_id, snippet)``.

    ``transaction_id`` is the component's own ``id`` attribute — the uuid the
    editor stamps on each mention — and is what deduplicates notifications
    across saves via the PageLog rows. Mentions without an id (hand-written or
    pasted HTML) fall back to ``None`` and are keyed by user id instead.
    """
    return [(mention["id"], mention["entity_identifier"], mention["snippet"]) for mention in parse_user_mentions(html)]


def _latest_mention_snippets(mentions):
    """Map a user id to the snippet of its last mention in the body."""
    snippets = {}
    for _, user_id, snippet in mentions:
        if snippet:
            snippets[user_id] = snippet
    return snippets


def _notify_body_mentions(page, actor_id, new_mention_rows):
    """Create notifications for the new body mentions that are not already logged.

    ``new_mention_rows`` are the PageLog-matching ``(transaction, user_id, snippet)``
    rows about to be inserted, so the same transaction id is never notified
    twice when the page is saved again. One in-app notification per mentioned
    user per save, plus an email log when the user's mention preference allows.
    """
    if not new_mention_rows:
        return

    project_id, _, module_id = page_project_and_module(page)
    if project_id is None:
        return

    actor = User.objects.filter(pk=actor_id).first() if actor_id else None
    snippets = _latest_mention_snippets(new_mention_rows)

    mentioned_user_ids = [user_id for _, user_id, _ in new_mention_rows]
    allowed = set(recipients_with_access(page, project_id, mentioned_user_ids))

    notifications = []
    email_logs = []
    notified_user_ids = set()
    for _, user_id, snippet in new_mention_rows:
        if user_id not in allowed or user_id in notified_user_ids:
            continue
        if actor_id and str(user_id) == str(actor_id):
            continue
        notified_user_ids.add(user_id)
        notif, logs = build_page_notifications(
            page,
            project_id,
            module_id,
            actor,
            [user_id],
            "page_mention",
            email_flag="mention",
            snippet=snippets.get(user_id) or snippet,
        )
        notifications.extend(notif)
        email_logs.extend(logs)

    if notifications:
        Notification.objects.bulk_create(notifications, batch_size=100)
    if email_logs:
        EmailNotificationLog.objects.bulk_create(email_logs, batch_size=100, ignore_conflicts=True)


def _remember_origin(page_id, origin):
    """Store the request origin for page email links (same key idea issue_activity uses)."""
    if not origin:
        return
    try:
        redis_instance().set(str(page_id), origin, ex=600)
    except Exception:
        pass


@shared_task
def page_transaction(new_description_html, old_description_html, page_id, actor_id=None, origin=None):
    """
    Tracks changes in page content (mentions, embeds, etc.)
    and logs them in PageLog for audit and reference.

    Newly added user mentions in the body also notify the mentioned users
    (referenced by the transaction id so a resave never notifies twice).
    """
    try:
        page = Page.objects.select_related("workspace").get(pk=page_id)
        _remember_origin(page_id, origin)

        has_existing_logs = PageLog.objects.filter(page_id=page_id).exists()

        # Extract all components in a single pass (optimized)
        old_components = extract_all_components(old_description_html)
        new_components = extract_all_components(new_description_html)

        new_transactions = []
        deleted_transaction_ids = set()

        for component in component_map.keys():
            old_entities = old_components[component]
            new_entities = new_components[component]

            old_ids = {m.get("id") for m in old_entities if m.get("id")}
            new_ids = {m.get("id") for m in new_entities if m.get("id")}
            deleted_transaction_ids.update(old_ids - new_ids)

            for mention in new_entities:
                mention_id = mention.get("id")
                if not mention_id or (mention_id in old_ids and has_existing_logs):
                    continue

                details = get_entity_details(component, mention)
                current_time = timezone.now()

                new_transactions.append(
                    PageLog(
                        transaction=mention_id,
                        page_id=page_id,
                        entity_identifier=details["entity_identifier"],
                        entity_name=details["entity_name"],
                        entity_type=details["entity_type"],
                        workspace_id=page.workspace_id,
                        created_at=current_time,
                        updated_at=current_time,
                    )
                )

        # Which mentions are genuinely new: every new mention whose transaction
        # id was not logged for this page before (or, for a mention without an
        # id, whose user was not mentioned in the old body). This is the source
        # of truth for both the transaction rows and the notification, so a
        # second save with the same body notifies nobody.
        new_mentions = _body_mentions(new_description_html)
        old_mentions = _body_mentions(old_description_html)
        old_mention_transactions = {tx for tx, _, _ in old_mentions if tx}
        old_mention_users = {user_id for _, user_id, _ in old_mentions}
        existing_transactions = set(PageLog.objects.filter(page_id=page_id).values_list("transaction", flat=True))

        fresh_mentions = []
        seen_transactions = set()
        for transaction_id, user_id, snippet in new_mentions:
            if transaction_id:
                if transaction_id in old_mention_transactions or transaction_id in existing_transactions:
                    continue
                if transaction_id in seen_transactions:
                    continue
                seen_transactions.add(transaction_id)
            elif user_id in old_mention_users:
                continue
            fresh_mentions.append((transaction_id, user_id, snippet))

        # Bulk insert and cleanup
        if new_transactions:
            PageLog.objects.bulk_create(new_transactions, batch_size=50, ignore_conflicts=True)

        if deleted_transaction_ids:
            PageLog.objects.filter(transaction__in=deleted_transaction_ids).delete()

        _notify_body_mentions(page, actor_id, fresh_mentions)

    except Page.DoesNotExist:
        return
    except Exception as e:
        log_exception(e)
        return
