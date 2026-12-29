# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Shared mention helpers for Copilot tools.

A user mention in the editor is a ``<mention-component>`` node (the mention
extension's ``renderHTML`` calls ``["mention-component", ...]`` with the three
attributes ``id``, ``entity_identifier`` and ``entity_name``). ``id`` is a
per-mention transaction id, ``entity_identifier`` the user's uuid and
``entity_name`` the fixed ``"user_mention"``. The same markup is what the
sanitiser keeps (``content_validator.CUSTOM_TAGS``/``ATTRIBUTES``) and what
the notification tasks parse, so Copilot tools emit exactly this string and
never a hand-rolled approximation.

People are resolved against the project's ACTIVE members only: by user id, or
by display name or email. A name that matches nobody, or more than one
member, is a validation error that lists the candidates.
"""

from __future__ import annotations

from html import escape
from uuid import UUID, uuid4

MENTION_ENTITY_NAME = "user_mention"

# The two accepted mention fields, shared by every tool that can tag people.
MENTION_PROPERTIES = {
    "mention_user_ids": {
        "type": "array",
        "items": {"type": "string"},
        "description": "Optional: user ids of active project members to tag (@mention)",
    },
    "mentions": {
        "type": "array",
        "items": {"type": "string"},
        "description": ("Optional: people to tag, by user id, display name or email, among active project members"),
    },
}


def mention_html(user_id: str, transaction_id: str | None = None) -> str:
    """The exact ``<mention-component>`` the editor emits for one user mention."""
    tx = str(transaction_id or uuid4())
    return (
        f'<mention-component id="{escape(tx, quote=True)}" '
        f'entity_identifier="{escape(str(user_id), quote=True)}" '
        f'entity_name="{MENTION_ENTITY_NAME}"></mention-component>'
    )


def append_mentions(html: str | None, user_ids) -> str:
    """Append mention chips for ``user_ids`` as a paragraph at the end of ``html``."""
    ids = [str(user_id) for user_id in (user_ids or []) if user_id]
    if not ids:
        return html or ""
    base = html or ""
    chips = " ".join(mention_html(user_id) for user_id in ids)
    return f"{base}<p>{chips}</p>"


def _as_list(value) -> list[str]:
    if value in (None, ""):
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, (list, tuple)):
        return [str(item) for item in value if item not in (None, "")]
    return []


def requested_mentions(args: dict) -> list[str]:
    """The mention tokens a tool call asked for, from both accepted fields."""
    args = args if isinstance(args, dict) else {}
    return _as_list(args.get("mention_user_ids")) + _as_list(args.get("mentions"))


def _member_candidates(members) -> str:
    """A readable candidate list for a validation error."""
    parts = []
    for member in members:
        user = member.member
        name = (user.display_name or "").strip() or user.email or str(user.id)
        parts.append(f"{name} <{user.email}>" if user.email else name)
    return ", ".join(parts) if parts else "none"


def active_members(slug: str, project_id):
    """The project's active memberships, ordered for a stable candidate list."""
    from plane.db.models import ProjectMember

    if not project_id or not slug:
        return []
    return list(
        ProjectMember.objects.filter(
            project_id=project_id,
            workspace__slug=slug,
            is_active=True,
            member__is_active=True,
        )
        .select_related("member")
        .order_by("member__display_name", "member__email")
    )


def resolve_mentions(slug: str, project_id, args: dict) -> tuple[list[str], str | None]:
    """``(user_ids, error)`` for the mentions a call names.

    Tokens come from ``mention_user_ids`` (ids) and ``mentions`` (id, display
    name or email). Only active project members resolve. An unknown or
    ambiguous token returns an error string naming the candidates.
    """
    tokens = requested_mentions(args)
    if not tokens:
        return [], None
    members = active_members(slug, project_id)
    by_id = {str(member.member_id): member for member in members}
    by_email = {}
    by_name = {}
    for member in members:
        user = member.member
        if user.email:
            by_email.setdefault(user.email.strip().lower(), []).append(member)
        name = (user.display_name or "").strip().lower()
        if name:
            by_name.setdefault(name, []).append(member)

    resolved: list[str] = []
    seen: set[str] = set()
    for token in tokens:
        raw = str(token).strip()
        if not raw:
            continue
        member_id = None
        try:
            member_id = str(UUID(raw))
        except (TypeError, ValueError):
            member_id = None
        if member_id is not None:
            if member_id in by_id:
                if member_id not in seen:
                    seen.add(member_id)
                    resolved.append(member_id)
                continue
            return [], (
                f'User "{raw}" is not an active member of this project. '
                f"Active project members: {_member_candidates(members)}."
            )

        lowered = raw.lower()
        matches = by_email.get(lowered, []) + by_name.get(lowered, [])
        unique = {str(member.member_id): member for member in matches}
        if len(unique) == 1:
            only_id = next(iter(unique))
            if only_id not in seen:
                seen.add(only_id)
                resolved.append(only_id)
            continue
        if len(unique) > 1:
            candidates = _member_candidates([unique[key] for key in sorted(unique)])
            return [], (
                f'"{raw}" is ambiguous: it matches more than one project member ({candidates}). Use a user id or email.'
            )
        return [], (
            f'"{raw}" does not match any active project member. Active project members: {_member_candidates(members)}.'
        )
    return resolved, None


def mention_names(slug: str, project_id, user_ids) -> list[str]:
    """Display names for resolved user ids, best effort, never raises."""
    try:
        from plane.db.models import User

        ids = [str(uid) for uid in (user_ids or []) if uid]
        if not ids:
            return []
        users = {str(user.id): user for user in User.objects.filter(pk__in=ids)}
        names = []
        for uid in ids:
            user = users.get(uid)
            if user is None:
                continue
            names.append((user.display_name or "").strip() or user.email or uid)
        return names
    except Exception:  # noqa: BLE001 - a label must never raise
        return []


def mentions_clause(user, slug: str, args: dict) -> str:
    """``" — notifying Alice, Bob"`` for a describe() line; empty when no mentions.

    Exactly the names of the people who will be notified: resolved members by
    display name, or the raw tokens when they cannot be resolved (the validate
    step refuses those before a card is shown). Never raises.
    """
    try:
        args = args if isinstance(args, dict) else {}
        tokens = requested_mentions(args)
        if not tokens:
            return ""
        project_id = args.get("project_id")
        project = None
        if isinstance(project_id, str) and project_id.strip():
            try:
                UUID(project_id.strip())
                from plane.utils.copilot._helpers import _resolve_project

                project = _resolve_project(user, slug, project_id)
            except (TypeError, ValueError):
                project = None
        if project is not None:
            resolved, error = resolve_mentions(slug, project.id, args)
            if error is None:
                names = mention_names(slug, project.id, resolved)
                if names:
                    return f" — notifying {', '.join(names)}"
        words = [str(token).strip() for token in tokens if str(token).strip()]
        return f" — notifying {', '.join(words)}" if words else ""
    except Exception:  # noqa: BLE001 - a label must never raise
        return ""


def validate_mentions(user, slug: str, args: dict) -> str | None:
    """Proposal-time check: the tool's ``validate`` hook for mention fields."""
    try:
        args = args if isinstance(args, dict) else {}
        if not requested_mentions(args):
            return None
        project_id = args.get("project_id")
        if not isinstance(project_id, str) or not project_id.strip():
            return None
        try:
            UUID(project_id.strip())
        except (TypeError, ValueError):
            return None
        from plane.utils.copilot._helpers import _resolve_project

        project = _resolve_project(user, slug, project_id)
        if project is None:
            return None
        _, error = resolve_mentions(slug, project.id, args)
        return error
    except Exception:  # noqa: BLE001 - validate must never raise
        return None
