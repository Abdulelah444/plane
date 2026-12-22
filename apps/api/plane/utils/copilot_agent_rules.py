# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Proactive agents: rules, their permissions, and the approval policy.

A *rule* is a background agent an owner switches on: a plain-English
instruction, a trigger (an event or a schedule) and the write tools it may
propose. This module owns the rules that are not the run loop:

* **Who may do what.** Workspace admins create, edit and delete workspace
  rules; every member (and admin) may create, edit and delete their own
  personal rules, and only ever sees those. A personal rule can only target a
  project its owner can access.
* **What a rule may propose.** ``allowed_tools`` is write-tier only: a
  destructive tool is never accepted, because a background run has no person
  watching it, and read tools are always available (they only inform the
  proposal).
* **Who may approve.** A workspace admin decides whether agent suggestions can
  be approved by "admins only" or by "admins and members" (members still
  limited by their own permissions). The switch lives on
  ``Workspace.ai_settings`` under :data:`APPROVAL_POLICY_KEY`.
* **When a run is allowed.** The fast, side-effect-free checks that decide
  whether a rule can start right now: enabled, not paused, the owner has a
  personal AI provider, the owner's and workspace daily token budgets are not
  spent, and the rule's own hourly and daily caps are not exhausted. Each
  refusal returns a :class:`RunBlock` with a code and a plain sentence for the
  UI, which the caller writes back to the rule's ``paused_reason``.

The background run loop (card 45) and the rules API (this card) both go
through these helpers, so the API can never show a rule as runnable while a
run would refuse it.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from typing import Optional

from django.db.models import Q, Sum
from django.db.models.functions import Coalesce
from django.utils import timezone

from plane.db.models import (
    CopilotAgentRule,
    CopilotAgentRun,
    WorkspaceMember,
)
from plane.utils.ai_provider import has_personal_provider
from plane.utils.copilot import DESTRUCTIVE_TOOLS, MUTATING_TOOLS, READ_TOOLS
from plane.utils.copilot_registry import accessible_projects
from plane.utils.copilot_usage import usage_today, user_token_budget, workspace_token_budget

# Where the approval policy lives on ``Workspace.ai_settings``.
APPROVAL_POLICY_KEY = "agent_approval_policy"

# Who may carry out an agent's suggestions.
APPROVAL_ADMINS_ONLY = "admins_only"
APPROVAL_ADMINS_AND_MEMBERS = "admins_and_members"
APPROVAL_POLICIES = (APPROVAL_ADMINS_ONLY, APPROVAL_ADMINS_AND_MEMBERS)

# A workspace that never chose is the safer default: admins only.
DEFAULT_APPROVAL_POLICY = APPROVAL_ADMINS_ONLY

# The event types an event-triggered rule may listen for. Kept deliberately
# small and stable: a new subscription is a deliberate addition here, and the
# trigger hook (card 45) only publishes these.
EVENT_TYPES = (
    "work_item.created",
    "work_item.updated",
    "work_item.state_changed",
    "work_item.assigned",
    "work_item.comment_added",
    "intake_item.created",
    "cycle.started",
    "cycle.ended",
)

# How many runs a rule may start in a rolling hour, and a hard ceiling on the
# configured value so a client cannot disable the guard.
MAX_RUNS_PER_HOUR_LIMIT = 500

# The write tools an agent may ever be allowed to propose: the mutating tier,
# minus anything destructive. Defensive: no mutating tool is destructive today,
# but a future re-tier must not silently open a destructive tool to agents.
ALLOWED_AGENT_TOOLS: frozenset[str] = frozenset(MUTATING_TOOLS) - frozenset(DESTRUCTIVE_TOOLS)


# ---------------------------------------------------------------------------
# Permissions
# ---------------------------------------------------------------------------


def workspace_role(user, workspace) -> Optional[int]:
    """The user's active workspace role, or ``None`` when not a member."""
    if user is None or workspace is None or not getattr(user, "is_authenticated", False):
        return None
    return (
        WorkspaceMember.objects.filter(workspace=workspace, member=user, is_active=True)
        .values_list("role", flat=True)
        .first()
    )


def is_workspace_admin(user, workspace) -> bool:
    return workspace_role(user, workspace) == 20


def is_workspace_member(user, workspace) -> bool:
    """A member who may use the copilot: admins and members, not guests."""
    return workspace_role(user, workspace) in (20, 15)


def can_manage_kind(user, workspace, kind: str) -> bool:
    """Whether the user may create a rule of ``kind`` in the workspace."""
    if kind == CopilotAgentRule.KIND_WORKSPACE:
        return is_workspace_admin(user, workspace)
    if kind == CopilotAgentRule.KIND_PERSONAL:
        return is_workspace_member(user, workspace)
    return False


def visible_rules(user, workspace):
    """The rules a user may see: admins see every workspace rule and their own
    personal rules; a member sees only their own personal rules."""
    base = CopilotAgentRule.objects.filter(workspace=workspace)
    if is_workspace_admin(user, workspace):
        return base.filter(Q(kind=CopilotAgentRule.KIND_WORKSPACE) | Q(owner=user))
    return base.filter(kind=CopilotAgentRule.KIND_PERSONAL, owner=user)


def can_edit_rule(user, workspace, rule) -> bool:
    """Whether the user may edit or delete ``rule``.

    A workspace rule is edited by any workspace admin, whoever created it, so a
    team keeps control of a shared automation when one admin leaves. A personal
    rule is edited only by its owner, and only while they may still hold it.
    """
    if rule.workspace_id != workspace.id:
        return False
    if rule.kind == CopilotAgentRule.KIND_WORKSPACE:
        return is_workspace_admin(user, workspace)
    return rule.owner_id == user.id and is_workspace_member(user, workspace)


def project_is_allowed(user, workspace, project) -> bool:
    """Whether ``project`` (may be ``None`` = workspace-wide) is a valid target.

    A rule may only ever act on a project its visible members can reach. The
    owner is that member for a personal rule; the workspace is for a workspace
    rule. Kept as the owner's check here because that is who the run acts as:
    a workspace rule whose owner has lost a project must not run in it.
    """
    if project is None:
        return True
    if project.workspace_id != workspace.id:
        return False
    return accessible_projects(user, workspace.slug).filter(pk=project.pk).exists()


# ---------------------------------------------------------------------------
# Tool validation
# ---------------------------------------------------------------------------


def validate_allowed_tools(raw) -> tuple[list[str], str | None]:
    """Validate a rule's ``allowed_tools``.

    Returns ``(tools, error)``. Only write-tier tools are accepted; a
    destructive or read tool, an unknown name, or a non-list payload is an
    error (agents never run destructive tools). An empty list is valid: the
    agent then only proposes / reports and writes nothing.
    """
    if raw is None:
        return [], None
    if not isinstance(raw, list):
        return [], "allowed_tools must be a list of tool names"
    tools: list[str] = []
    for value in raw:
        if not isinstance(value, str):
            return [], "allowed_tools must be a list of tool names"
        name = value.strip()
        if not name:
            continue
        if name in DESTRUCTIVE_TOOLS:
            return [], f"Agents never run destructive tools ({name})."
        if name in READ_TOOLS:
            return [], f"Read tools run on their own and are not listed ({name})."
        if name not in ALLOWED_AGENT_TOOLS:
            return [], f"Unknown or unsupported tool for an agent: {name}"
        if name not in tools:
            tools.append(name)
    return tools, None


def sanitize_allowed_tools(raw) -> list[str]:
    """The validated tools, or an empty list when the payload was rejected."""
    return validate_allowed_tools(raw)[0]


# ---------------------------------------------------------------------------
# Trigger validation
# ---------------------------------------------------------------------------


def validate_trigger(trigger_type: str, config) -> tuple[dict, str | None]:
    """Validate a rule's trigger. Returns ``(config, error)``.

    Event rules need at least one known event; schedule rules need a five-field
    cron expression. Both may carry a ``project_id`` filter (only fire in that
    project). The stored config is normalised: unknown keys are dropped so a
    rule's behaviour is exactly what this function accepted.
    """
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

    config = config if isinstance(config, dict) else {}
    if trigger_type not in (CopilotAgentRule.TRIGGER_EVENT, CopilotAgentRule.TRIGGER_SCHEDULE):
        return {}, "trigger_type must be 'event' or 'schedule'"

    filters = config.get("filters")
    filters = filters if isinstance(filters, dict) else {}

    if trigger_type == CopilotAgentRule.TRIGGER_EVENT:
        events = config.get("events")
        if not isinstance(events, list) or not events:
            return {}, "An event rule needs at least one event type"
        unknown = [event for event in events if event not in EVENT_TYPES]
        if unknown:
            return {}, f"Unknown event type(s): {', '.join(str(event) for event in unknown)}"
        normalised = {"events": sorted({str(event) for event in events})}
        if filters:
            normalised["filters"] = filters
        return normalised, None

    cron = config.get("cron")
    if not isinstance(cron, str) or len(cron.split()) != 5:
        return {}, "A schedule rule needs a five-field cron expression"
    timezone_name = config.get("timezone") or "UTC"
    if not isinstance(timezone_name, str):
        return {}, "timezone must be an IANA name, e.g. Europe/Berlin"
    try:
        ZoneInfo(timezone_name)
    except (ZoneInfoNotFoundError, ValueError):
        return {}, f"Unknown timezone: {timezone_name}"
    normalised = {"cron": " ".join(cron.split()), "timezone": timezone_name}
    if filters:
        normalised["filters"] = filters
    return normalised, None


# ---------------------------------------------------------------------------
# Approval policy
# ---------------------------------------------------------------------------


def approval_policy(workspace) -> str:
    """Who may approve an agent's suggestions in this workspace."""
    value = (getattr(workspace, "ai_settings", None) or {}).get(APPROVAL_POLICY_KEY)
    return value if value in APPROVAL_POLICIES else DEFAULT_APPROVAL_POLICY


def can_approve_agent_suggestions(user, workspace) -> bool:
    """Whether ``user`` may carry out a proactive agent's suggestion.

    Under "admins only" a member cannot approve one; under "admins and members"
    a member can, still limited by their own permissions when the write runs
    (the write executes as that member, exactly like a chat proposal).
    """
    role = workspace_role(user, workspace)
    if role == 20:
        return True
    if role != 15:
        return False
    return approval_policy(workspace) == APPROVAL_ADMINS_AND_MEMBERS


# ---------------------------------------------------------------------------
# Run eligibility
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RunBlock:
    """Why a rule cannot start a run right now.

    ``code`` maps to ``CopilotAgentRule.PAUSE_*``; ``message`` is a plain
    sentence for the UI; ``skipped_budget`` is true when the reason is a spent
    daily token budget (recorded as ``skipped_budget`` rather than ``paused``).
    """

    code: str
    message: str
    skipped_budget: bool = False


def _owner_has_provider(rule) -> bool:
    return has_personal_provider(rule.owner, task="chat")


def rule_tokens_today(rule) -> int:
    """Tokens this rule's runs consumed today (prompt + completion)."""
    today = timezone.localdate()
    counts = CopilotAgentRun.objects.filter(rule=rule, created_at__date=today).aggregate(
        prompt=Coalesce(Sum("prompt_tokens"), 0),
        completion=Coalesce(Sum("completion_tokens"), 0),
    )
    return counts["prompt"] + counts["completion"]


def rule_runs_last_hour(rule) -> int:
    """How many runs this rule started in the last rolling hour."""
    since = timezone.now() - timedelta(hours=1)
    return CopilotAgentRun.objects.filter(rule=rule, created_at__gte=since).count()


def check_rule_can_run(rule) -> Optional[RunBlock]:
    """The reason ``rule`` cannot start right now, or ``None`` when it can."""
    if not rule.enabled:
        return RunBlock(CopilotAgentRule.PAUSE_DISABLED, "This agent is switched off.")

    if not _owner_has_provider(rule):
        return RunBlock(
            CopilotAgentRule.PAUSE_NO_PROVIDER,
            "Connect a personal AI provider to run this agent.",
        )

    max_runs = rule.max_runs_per_hour or 0
    if max_runs > 0 and rule_runs_last_hour(rule) >= max_runs:
        return RunBlock(
            CopilotAgentRule.PAUSE_RATE_LIMIT,
            f"This agent has run {max_runs} time(s) in the last hour; it will run again once the last hour has passed.",
        )

    workspace = rule.workspace
    usage = usage_today(workspace, rule.owner)
    spent_user = usage["user"]["prompt_tokens"] + usage["user"]["completion_tokens"]
    user_budget = user_token_budget(workspace)
    if user_budget is not None and spent_user >= user_budget:
        return RunBlock(
            CopilotAgentRule.PAUSE_BUDGET,
            "The owner's daily token budget is spent; this agent will run again tomorrow.",
            skipped_budget=True,
        )

    workspace_budget = workspace_token_budget(workspace)
    spent_workspace = usage["workspace"]["prompt_tokens"] + usage["workspace"]["completion_tokens"]
    if workspace_budget is not None and spent_workspace >= workspace_budget:
        return RunBlock(
            CopilotAgentRule.PAUSE_BUDGET,
            "The workspace's daily token budget is spent; this agent will run again tomorrow.",
            skipped_budget=True,
        )

    if rule.daily_token_budget is not None and rule_tokens_today(rule) >= rule.daily_token_budget:
        return RunBlock(
            CopilotAgentRule.PAUSE_BUDGET,
            "This agent's own daily token budget is spent; it will run again tomorrow.",
            skipped_budget=True,
        )

    return None


def apply_pause(rule, block: Optional[RunBlock], *, save: bool = True):
    """Record (or clear) a rule's paused reason from a run check.

    A no-provider block pauses the rule so the UI shows the "connect a
    provider" prompt; every other block is transient (checked again on the next
    trigger) and only clears the reason. Clearing an existing pause never
    touches anything else, so this is safe to call before every run.
    """
    code = ""
    message = ""
    if block is not None and block.code == CopilotAgentRule.PAUSE_NO_PROVIDER:
        code = block.code
        message = block.message
    if rule.paused_code == code and rule.paused_reason == message:
        return rule
    rule.paused_code = code
    rule.paused_reason = message
    if save:
        rule.save(update_fields=["paused_code", "paused_reason", "updated_at"])
    return rule


def is_rule_paused(rule) -> bool:
    """Whether the rule is sitting on a recorded pause (e.g. no provider)."""
    return bool(rule.paused_code)
