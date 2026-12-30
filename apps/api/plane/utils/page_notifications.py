# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Helpers for page notification tasks.

Pages have no subscriber table; notifications are derived from the user set a
page action names and from the people already in a comment thread. This module
keeps the shared rules in one place so the page-transaction task (body
mentions) and the page-comment task (comment mentions and replies) apply the
same access and preference checks:

* only active project members are notified;
* a private page only notifies its owner;
* a guest on a project with guest_view_all_features off only reaches pages
  they own;
* the actor never notifies themself;
* UserNotificationPreference.mention / .comment decide the email log.
"""

from __future__ import annotations

from bs4 import BeautifulSoup

from plane.db.models import Page, ProjectMember, UserNotificationPreference

# A mention in the editor is a ``<mention-component>`` carrying the user id in
# ``entity_identifier`` and ``entity_name="user_mention"``. The copilot's
# built-in agents also emit the shorter ``entity_name="user"`` shape, so accept
# both names; anything else (a page or module mention) is not a user.
USER_MENTION_ENTITY_NAMES = {"user_mention", "user"}

SNIPPET_RADIUS = 80


def parse_user_mentions(html: str | None) -> list[dict]:
    """Every user mention in an HTML fragment, in document order.

    Returns ``{"id", "entity_identifier", "snippet"}`` dicts, where ``id`` is the
    mention component's transaction id (may be ``None``) and ``snippet`` is a
    short slice of the visible text around that mention. Invalid or non-user
    mentions are skipped; duplicates by transaction id are collapsed later by
    the caller.
    """
    if not html:
        return []

    try:
        soup = BeautifulSoup(html, "html.parser")
    except Exception:
        return []

    tags = list(soup.find_all("mention-component"))
    if not tags:
        return []

    mentions = []
    for tag in tags:
        entity_name = (tag.get("entity_name") or "").strip()
        if entity_name not in USER_MENTION_ENTITY_NAMES:
            continue
        identifier = (tag.get("entity_identifier") or "").strip()
        if not identifier:
            continue
        mentions.append(
            {
                "id": (tag.get("id") or "").strip() or None,
                "entity_identifier": identifier,
                "snippet": text_snippet_around(tag),
            }
        )
    return mentions


def mention_ids(html: str | None) -> set[str]:
    """The user ids mentioned in an HTML fragment."""
    return {mention["entity_identifier"] for mention in parse_user_mentions(html)}


def text_snippet_around(tag, radius: int = SNIPPET_RADIUS) -> str:
    """A short slice of the document text around one mention component.

    ``tag`` is the BeautifulSoup node for the mention. Uses the root's visible
    text and the position of the mention's own text (or the root start when the
    component has no text), so a snippet never includes HTML tags.
    """
    try:
        root = tag.parent
        while root is not None and getattr(root, "parent", None) is not None:
            root = root.parent
        if root is None:
            return ""
        full_text = root.get_text(" ", strip=True)
        if not full_text:
            return ""
        own_text = tag.get_text(" ", strip=True)
        position = full_text.find(own_text) if own_text else -1
        if position < 0:
            position = full_text.find(tag.get("entity_identifier") or "")
        if position < 0:
            return full_text[: radius * 2].strip()

        start = max(0, position - radius)
        end = min(len(full_text), position + max(len(own_text), 1) + radius)
        snippet = full_text[start:end].strip()
        if start > 0:
            snippet = "…" + snippet
        if end < len(full_text):
            snippet = snippet + "…"
        return snippet
    except Exception:
        return ""


def page_project_and_module(page: Page):
    """The page's project (the first project link) and module id, when any.

    A page can be linked to several projects via ProjectPage. The module is
    the Module whose workspace page is this page, when one exists.
    """
    from plane.db.models import Module, ProjectPage

    project_ids = list(
        ProjectPage.objects.filter(page_id=page.id, deleted_at__isnull=True)
        .order_by("created_at")
        .values_list("project_id", flat=True)
    )
    project_id = project_ids[0] if project_ids else None
    module = Module.objects.filter(page_id=page.id).order_by("created_at").first()
    return project_id, project_ids, (module.id if module is not None else None)


def recipients_with_access(page: Page, project_id, user_ids) -> list:
    """The subset of ``user_ids`` allowed to be notified about ``page`` in ``project_id``.

    Every recipient must be an active project member on the project the page is
    in, the page must be visible to them (owner for a private page; guests only
    on their own pages unless the project allows guests to view everything),
    and the user must exist and be active. The actor exclusion is the caller's
    job because only the caller knows who acted.
    """
    from plane.db.models import Project, User

    if page is None or project_id is None:
        return []

    candidate_ids = [str(uid) for uid in user_ids if uid]
    if not candidate_ids:
        return []

    project = Project.objects.filter(pk=project_id).first()
    if project is None:
        return []

    guest_allowed = project.guest_view_all_features
    access_rows = ProjectMember.objects.filter(
        workspace_id=page.workspace_id,
        project_id=project_id,
        member_id__in=candidate_ids,
        is_active=True,
    ).values_list("member_id", "role")

    allowed = set()
    for member_id, role in access_rows:
        if member_id is None:
            continue
        if not recipient_can_see_page(page, member_id, role, guest_allowed):
            continue
        allowed.add(member_id)

    if not allowed:
        return []
    # Return ids as strings: callers compare them with mention/user ids parsed
    # from HTML, which are always strings.
    return [str(uid) for uid in User.objects.filter(pk__in=allowed, is_active=True).values_list("id", flat=True)]


def recipient_can_see_page(page: Page, user_id, role: int, guest_allowed: bool) -> bool:
    """Whether a project member with ``role`` may be told about ``page``."""
    if page.access == Page.PRIVATE_ACCESS and page.owned_by_id != user_id:
        return False
    # Guests only reach pages they own unless the project allows guest viewing.
    if role == 5 and not guest_allowed and page.owned_by_id != user_id:
        return False
    return True


def preference_allows(user_id, flag: str) -> bool:
    """Whether ``user_id``'s notification preferences allow the given email flag.

    ``flag`` is ``"mention"`` or ``"comment"``. A user without a preference row
    falls back to the model default (all on).
    """
    preference = UserNotificationPreference.objects.filter(user_id=user_id).first()
    if preference is None:
        return True
    return bool(getattr(preference, flag, True))


def page_notification_data(page: Page, project_id, module_id, kind: str, snippet: str = "", **extra) -> dict:
    """The ``data`` payload shared by page notifications."""
    data = {
        "id": str(page.id),
        "page_id": str(page.id),
        "name": page.name,
        "project_id": str(project_id) if project_id else None,
        "module_id": str(module_id) if module_id else None,
        "type": kind,
        "snippet": snippet or "",
    }
    data.update(extra)
    return data


def page_email_log_data(page: Page, project_id, module_id, kind: str, snippet: str = "", **extra) -> dict:
    """The ``data`` payload for a page EmailNotificationLog row.

    Mirrors the issue email payload shape (``issue_activity``) so the existing
    email sender (:func:`plane.bgtasks.email_notification_task.send_email_notification`)
    renders it without a separate codepath; the page's own fields ride along at
    the top level for the page-aware template.
    """
    data = page_notification_data(page, project_id, module_id, kind, snippet, **extra)
    data["page"] = {
        "id": str(page.id),
        "name": page.name,
        "project_id": str(project_id) if project_id else None,
        "workspace_slug": str(page.workspace.slug),
        "module_id": str(module_id) if module_id else None,
        "url": f"/{page.workspace.slug}/projects/{project_id}/pages/{page.id}/" if project_id else None,
    }
    return data


def page_notification_message(page: Page, actor, kind: str, snippet: str = "") -> str:
    """The in-app message line shown in the inbox for a page notification."""
    actor_name = getattr(actor, "display_name", "") or getattr(actor, "first_name", "") or "Someone"
    if kind == "page_mention":
        return f"{actor_name} mentioned you in the page {page.name}"
    if kind == "page_comment_mention":
        return f"{actor_name} mentioned you in a comment on {page.name}"
    if kind == "page_comment_resolved":
        return f"{actor_name} resolved a thread on {page.name}"
    return f"{actor_name} commented on the page {page.name}"


def page_follower_ids(page: Page) -> set[str]:
    """The users who follow the page (favorited it), as string ids.

    A follower is a ``UserFavorite`` with ``entity_type="page"``. The owner is
    not included here — callers add the owner separately when they want it.
    """
    from plane.db.models import UserFavorite

    return {
        str(user_id)
        for user_id in UserFavorite.objects.filter(
            entity_type="page", entity_identifier=page.id, deleted_at__isnull=True
        ).values_list("user_id", flat=True)
    }


def build_page_notifications(
    page: Page,
    project_id,
    module_id,
    actor,
    recipients,
    kind: str,
    *,
    email_flag: str,
    snippet: str = "",
    extra: dict | None = None,
):
    """Build the in-app Notification and EmailNotificationLog rows for one page event.

    ``kind`` is one of ``"page_mention"``, ``"page_comment_mention"``,
    ``"page_comment"`` or ``"page_comment_resolved"``. ``email_flag`` is the
    UserNotificationPreference field that gates the email log (``"mention"`` or
    ``"comment"``), or ``None`` to send no email at all (comment notifications
    are in-app only). Returns ``(notifications, email_logs)``; the caller
    bulk-creates them.
    """
    from plane.db.models import EmailNotificationLog, Notification

    extra = extra or {}
    data = page_notification_data(page, project_id, module_id, kind, snippet, **extra)
    email_data = page_email_log_data(page, project_id, module_id, kind, snippet, **extra)
    # The shared email sender groups rows by entity_identifier and reads
    # ``issue_activity`` / ``page`` out of the payload; a minimal synthetic
    # activity row carries the actor and time without inventing an IssueActivity.
    email_data["issue_activity"] = {
        "id": str(page.id),
        "verb": "created",
        "field": "mention" if email_flag == "mention" else "comment",
        "actor": str(actor.id) if actor else None,
        "new_value": snippet or "",
        "old_value": None,
        "activity_time": None,
    }

    sender = "in_app:page_activities:mentioned" if email_flag == "mention" else "in_app:page_activities:commented"
    message = page_notification_message(page, actor, kind, snippet)

    notifications = []
    email_logs = []
    for receiver_id in recipients:
        notifications.append(
            Notification(
                workspace_id=page.workspace_id,
                project_id=project_id,
                sender=sender,
                triggered_by=actor,
                receiver_id=receiver_id,
                entity_identifier=page.id,
                entity_name="page",
                title=message,
                message=message,
                data=data,
            )
        )
        if email_flag is not None and preference_allows(receiver_id, email_flag):
            email_logs.append(
                EmailNotificationLog(
                    triggered_by=actor,
                    receiver_id=receiver_id,
                    entity_identifier=page.id,
                    entity_name="page",
                    entity="page",
                    data=email_data,
                )
            )
    return notifications, email_logs
