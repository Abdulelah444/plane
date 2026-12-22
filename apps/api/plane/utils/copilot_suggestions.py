# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The suggestion inbox: where a proactive agent's proposals land, and who acts.

A rule run never executes a write (card 45). Every write it proposed is a
``CopilotProposal`` marked ``source="rule"`` with the rule, the run and the rule
owner as its reviewer. This module is the *inbox* over those proposals:

* **Who sees a suggestion.** An admin sees every agent suggestion in the
  workspace (a shared automation is the team's business). A member with the
  "admins and members" approval policy sees every suggestion too — they may
  carry it out. A member under "admins only" still sees the suggestions
  assigned to them, read-only, so they know their agent proposed something and
  is waiting on an admin; the row says "waiting for an admin" rather than
  silently disappearing.
* **Who may decide one.** ``decide_suggestion`` is the permission gate in front
  of the resume path (card 14). Approving executes the write *as the approver*
  — their own permissions still apply, exactly like a chat proposal — so
  ``can_approve_agent_suggestions`` plus ``visible_suggestions`` is the whole
  rule. A rejecting decision needs the same right as an approving one.
* **Snooze.** A card can be put away for a while without deciding it. The snooze
  lives on the proposal's ``assignee`` user (a ``CopilotSuggestionState`` row
  per person per proposal), so two reviewers do not hide a card from each other.
* **Delivery.** A finished run with proposals tells the people who can act,
  honouring the rule's delivery option: the inbox is always written (the
  proposals themselves); ``notification`` also raises an in-app notification;
  ``email`` additionally emails the reviewer. The notification/email hops are
  queued after the run has committed, never inside it.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Optional

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from plane.db.models import (
    CopilotProposal,
    CopilotSuggestionState,
    WorkspaceMember,
)
from plane.utils.copilot_agent_rules import (
    APPROVAL_POLICY_KEY,
    DEFAULT_APPROVAL_POLICY,
    can_approve_agent_suggestions,
    is_workspace_admin,
)

# What the inbox shows. ``open`` is a live, undecided suggestion; ``done`` is one
# a person (or the clock) resolved — applied, rejected or expired.
SUGGESTION_OPEN_STATUSES = (CopilotProposal.STATUS_PENDING,)
SUGGESTION_DONE_STATUSES = (
    CopilotProposal.STATUS_APPLIED,
    CopilotProposal.STATUS_REJECTED,
    CopilotProposal.STATUS_FAILED,
    CopilotProposal.STATUS_EXPIRED,
    CopilotProposal.STATUS_SKIPPED,
)

# How long a "snooze" puts a card away when the client sends no duration.
DEFAULT_SNOOZE_MINUTES = 60
MAX_SNOOZE_MINUTES = 60 * 24 * 30

# How many suggestions one delivery notification mentions (it is a nudge, not
# the inbox itself).
MAX_DELIVERY_ITEMS = 5

# The notification's ``data.kind``, so the notifications screen can route a click
# to the suggestion inbox rather than a work item.
NOTIFICATION_KIND = "copilot_suggestion"


def inbox_path(workspace) -> str:
    """The web route of the suggestion inbox (what a notification links to)."""
    from django.conf import settings

    base = (getattr(settings, "WEB_URL", None) or "").rstrip("/")
    return f"{base}/{workspace.slug}/copilot/suggestions" if base else f"/{workspace.slug}/copilot/suggestions"


# ---------------------------------------------------------------------------
# Proposals that came from an agent, not a chat
# ---------------------------------------------------------------------------


def suggestion_queryset(workspace):
    """Every agent suggestion in a workspace (rule proposals only)."""
    return CopilotProposal.objects.filter(workspace=workspace, source="rule", rule__isnull=False)


def visible_suggestions(user, workspace):
    """The agent suggestions ``user`` may see in the inbox.

    Admins see all of them; a member under "admins and members" sees all of them
    (they may approve); a member under "admins only" sees only the ones assigned
    to them — visible, but read-only, so they know something is waiting on an
    admin rather than wondering why their agent went quiet.
    """
    queryset = suggestion_queryset(workspace)
    if is_workspace_admin(user, workspace) or can_approve_agent_suggestions(user, workspace):
        return queryset
    return queryset.filter(Q(assignee=user) | Q(user=user))


def can_decide_suggestion(user, workspace, proposal) -> bool:
    """Whether ``user`` may approve or reject ``proposal`` right now.

    Approving carries the write out, so it is gated on the workspace's
    ``agent_approval_policy`` (admins always; members only under "admins and
    members"). The write itself then runs as that user, so their own project
    permissions still apply. An already-decided, expired or foreign proposal is
    never decidable.
    """
    if proposal is None or proposal.workspace_id != workspace.id:
        return False
    if proposal.status != CopilotProposal.STATUS_PENDING or proposal.expires_at <= timezone.now():
        return False
    return can_approve_agent_suggestions(user, workspace)


def pending_suggestion_counts(user, workspace) -> dict:
    """How many open suggestions there are for the inbox badge.

    There is no single "unread" flag to advance when the panel opens: a badge is
    useful only while something is actually waiting, so the count is open,
    undecided, unexpired suggestions the caller can see, minus anything they
    snoozed into the future. ``actionable`` is how many of those the caller may
    approve (the rest say "waiting for an admin").
    """
    now = timezone.now()
    visible = visible_suggestions(user, workspace).filter(status__in=SUGGESTION_OPEN_STATUSES, expires_at__gt=now)
    snoozed = CopilotSuggestionState.objects.filter(proposal__in=visible, user=user, snoozed_until__gt=now).values_list(
        "proposal_id", flat=True
    )
    open_items = list(visible.exclude(pk__in=snoozed).values_list("id", flat=True))
    can_approve = can_approve_agent_suggestions(user, workspace)
    return {
        "total": len(open_items),
        "actionable": len(open_items) if can_approve else 0,
        "can_approve": can_approve,
    }


def inbox_permissions(user, workspace) -> dict:
    """What the inbox may offer this caller (the UI never shows a dead button)."""
    can_approve = can_approve_agent_suggestions(user, workspace)
    return {
        "can_approve": can_approve,
        # Who an un-actionable member is waiting on, for the row's label.
        "approval_policy": (getattr(workspace, "ai_settings", None) or {}).get(APPROVAL_POLICY_KEY)
        or DEFAULT_APPROVAL_POLICY,
        "is_admin": is_workspace_admin(user, workspace),
    }


# ---------------------------------------------------------------------------
# Snooze
# ---------------------------------------------------------------------------


def snooze_suggestion(user, proposal, minutes: Optional[int] = None) -> CopilotSuggestionState:
    """Put ``proposal`` away for ``user`` for a while (default one hour).

    The snooze is per person and per proposal, so two reviewers never hide a
    card from each other. Re-snoozing extends it. It is not a decision: the
    proposal stays ``pending`` and still counts for anyone else.
    """
    minutes = DEFAULT_SNOOZE_MINUTES if minutes is None else minutes
    minutes = max(1, min(int(minutes), MAX_SNOOZE_MINUTES))
    until = timezone.now() + timedelta(minutes=minutes)
    state, _ = CopilotSuggestionState.objects.update_or_create(
        proposal=proposal, user=user, defaults={"snoozed_until": until}
    )
    return state


def unsnooze_suggestion(user, proposal) -> None:
    CopilotSuggestionState.objects.filter(proposal=proposal, user=user).delete()


def snoozed_map(user, proposals) -> dict[str, str]:
    """``{proposal id: snoozed_until ISO}`` for the rows the user snoozed."""
    now = timezone.now()
    rows = CopilotSuggestionState.objects.filter(user=user, proposal__in=proposals, snoozed_until__gt=now).values_list(
        "proposal_id", "snoozed_until"
    )
    return {str(proposal_id): until.isoformat() for proposal_id, until in rows}


# ---------------------------------------------------------------------------
# Delivery
# ---------------------------------------------------------------------------


def suggestion_recipients(workspace, owner_id) -> set[int]:
    """The people a new agent suggestion should tell.

    Under "admins and members" every admin and member may approve, so all of them
    are told. Under "admins only" only the admins are. The rule's owner is
    always included: they are the one who switched the agent on.
    """
    policy = (getattr(workspace, "ai_settings", None) or {}).get(APPROVAL_POLICY_KEY) or DEFAULT_APPROVAL_POLICY
    roles = (20,) if policy == DEFAULT_APPROVAL_POLICY else (20, 15)
    members = set(
        WorkspaceMember.objects.filter(workspace=workspace, is_active=True, role__in=roles).values_list(
            "member_id", flat=True
        )
    )
    if owner_id:
        members.add(owner_id)
    return members


def queue_delivery(run_id: str) -> None:
    """Queue the delivery for a finished run (never call inside the run's txn).

    Best-effort: a queue failure is logged, never raised, because the proposals
    themselves are already saved and the inbox is the source of truth.
    """
    if not run_id:
        return
    from plane.bgtasks.copilot_suggestion_task import deliver_suggestions

    try:
        transaction.on_commit(lambda: deliver_suggestions.delay(str(run_id)))
    except Exception:  # noqa: BLE001 - never fail a run over a notification
        from plane.utils.exception_logger import log_exception

        log_exception(Exception(f"copilot suggestion delivery could not be queued for run {run_id}"))
