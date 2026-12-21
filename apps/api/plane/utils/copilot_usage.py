# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Daily copilot token budgets and the usage that backs them.

The workspace admin can set two daily caps in the workspace's AI settings:
``token_budget`` (the whole workspace, summed across every member) and
``user_token_budget`` (per member). Blank / missing means unlimited. A turn is
refused the moment the running day's total would be exceeded, with a clear
message instead of a silent quota error from the provider.

Recording is best-effort and never blocks a turn: like ``CopilotAuditLog``, the
usage rows are a receipt, not a gate.
"""

from __future__ import annotations

from typing import Optional

from django.utils import timezone

# The keys under ``Workspace.ai_settings`` that hold the two daily budgets.
WORKSPACE_TOKEN_BUDGET_KEY = "token_budget"
USER_TOKEN_BUDGET_KEY = "user_token_budget"


class CopilotBudgetError(Exception):
    """A daily token budget is spent; carries a human-readable message."""

    code = "token_budget_exceeded"

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


def _as_positive_int(value) -> Optional[int]:
    """A positive integer budget, or ``None`` (unlimited) for blank/invalid."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def workspace_token_budget(workspace) -> Optional[int]:
    """The workspace-wide daily cap (tokens), or ``None`` when unset."""
    return _as_positive_int((workspace.ai_settings or {}).get(WORKSPACE_TOKEN_BUDGET_KEY))


def user_token_budget(workspace) -> Optional[int]:
    """The per-member daily cap (tokens), or ``None`` when unset."""
    return _as_positive_int((workspace.ai_settings or {}).get(USER_TOKEN_BUDGET_KEY))


def usage_today(workspace, user) -> dict:
    """Today's token usage for a workspace and a user, summed across rows.

    Two scopes are returned: ``user`` (this member's total) and ``workspace``
    (every member's total) — the two budgets check against different scopes.
    """
    from django.db.models import Sum
    from django.db.models.functions import Coalesce

    from plane.db.models import CopilotUsage

    today = timezone.localdate()
    rows = CopilotUsage.objects.filter(workspace=workspace, date=today)

    def total(queryset) -> dict:
        counts = queryset.aggregate(
            prompt=Coalesce(Sum("prompt_tokens"), 0),
            completion=Coalesce(Sum("completion_tokens"), 0),
            cached=Coalesce(Sum("cached_tokens"), 0),
            calls=Coalesce(Sum("calls"), 0),
        )
        return {
            "prompt_tokens": counts["prompt"],
            "completion_tokens": counts["completion"],
            "cached_tokens": counts["cached"],
            "calls": counts["calls"],
        }

    return {
        "user": total(rows.filter(user=user)),
        "workspace": total(rows),
        "date": today,
    }


def _total_tokens(scope: dict) -> int:
    return scope["prompt_tokens"] + scope["completion_tokens"]


def check_token_budget(workspace, user) -> None:
    """Raise ``CopilotBudgetError`` when today's usage hits a configured budget.

    Checks the per-user budget against the member's own daily total and the
    workspace budget against every member's daily total. Unset budgets are
    unlimited and never raise. Only token counts count toward the budget — the
    cheaper cached tokens still spend their prompt's full weight, matching the
    way providers bill cached and non-cached prompt tokens together.
    """
    budgets = {
        "workspace": workspace_token_budget(workspace),
        "user": user_token_budget(workspace),
    }
    if not any(budgets.values()):
        return

    usage = usage_today(workspace, user)

    user_budget = budgets["user"]
    if user_budget is not None:
        spent = _total_tokens(usage["user"])
        if spent >= user_budget:
            raise CopilotBudgetError(
                f"The daily copilot token budget for your account is spent "
                f"({spent:,} of {user_budget:,} tokens). Try again tomorrow, "
                f"or ask a workspace admin to raise the limit."
            )

    workspace_budget = budgets["workspace"]
    if workspace_budget is not None:
        spent = _total_tokens(usage["workspace"])
        if spent >= workspace_budget:
            raise CopilotBudgetError(
                f"The workspace's daily copilot token budget is spent "
                f"({spent:,} of {workspace_budget:,} tokens). Try again tomorrow, "
                f"or ask a workspace admin to raise the limit."
            )


def record_copilot_usage(workspace, user, usage: Optional[dict], *, calls: int = 1) -> None:
    """Add one turn's token usage to today's ``CopilotUsage`` row, best-effort.

    ``usage`` is the aggregate dict produced by the turn loop
    (``{prompt_tokens, completion_tokens, cached_tokens}``); a ``None`` or an
    all-zero turn is still recorded as a call so the "calls" denominator stays
    accurate even for providers that do not report usage. Any failure is
    swallowed — recording must never block a turn.
    """
    if usage is None:
        usage = {"prompt_tokens": 0, "completion_tokens": 0, "cached_tokens": 0}
    try:
        from django.db.models import F

        from plane.db.models import CopilotUsage

        prompt = int(usage.get("prompt_tokens") or 0)
        completion = int(usage.get("completion_tokens") or 0)
        cached = int(usage.get("cached_tokens") or 0)

        row, _created = CopilotUsage.objects.get_or_create(
            workspace=workspace,
            user=user,
            date=timezone.localdate(),
        )
        CopilotUsage.objects.filter(pk=row.pk).update(
            prompt_tokens=F("prompt_tokens") + prompt,
            completion_tokens=F("completion_tokens") + completion,
            cached_tokens=F("cached_tokens") + cached,
            calls=F("calls") + max(0, calls),
        )
    except Exception:  # noqa: BLE001 - a receipt must never fail a turn
        return
