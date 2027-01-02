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
from plane.utils.ai_provider import AGENTS_TASK_KEY, has_personal_provider
from plane.utils.copilot import DESTRUCTIVE_TOOLS, MUTATING_TOOLS, READ_TOOLS
from plane.utils.copilot_builtin_agents import (
    BUILTIN_AGENTS,
    disabled_builtins,
    project_agents_enabled,
    project_disabled_builtins,
)
from plane.utils.copilot_registry import accessible_projects
from plane.utils.copilot_embedding import search_by_meaning_enabled
from plane.utils.copilot_plan import max_items_per_change, plan_threshold_cards, plan_threshold_items
from plane.utils.copilot_project_settings import project_copilot_enabled, project_indexed
from plane.utils.copilot_surfaces import effective_surfaces
from plane.utils.copilot_usage import usage_today, user_token_budget, workspace_token_budget

# Where the approval policy lives on ``Workspace.ai_settings``.
APPROVAL_POLICY_KEY = "agent_approval_policy"

# Who may carry out an agent's suggestions.
APPROVAL_ADMINS_ONLY = "admins_only"
APPROVAL_ADMINS_AND_MEMBERS = "admins_and_members"
APPROVAL_POLICIES = (APPROVAL_ADMINS_ONLY, APPROVAL_ADMINS_AND_MEMBERS)

# A workspace that never chose is the safer default: admins only.
DEFAULT_APPROVAL_POLICY = APPROVAL_ADMINS_ONLY

# Whether members (not only admins) may create personal rules. Absent = yes: a
# workspace that never chose keeps the permissive default card 44 shipped with.
MEMBERS_RULES_KEY = "agent_members_can_create_rules"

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


def members_may_create_personal_rules(workspace) -> bool:
    """Whether members may create personal rules (an admin's switch).

    Admins decide this because personal rules still spend the workspace's token
    budget and write to shared projects. Admins themselves are never blocked: a
    block that also stopped admins would lock the setting behind itself.
    """
    return (getattr(workspace, "ai_settings", None) or {}).get(MEMBERS_RULES_KEY) is not False


def can_create_personal_rules(user, workspace) -> bool:
    """Whether ``user`` may create a personal rule right now."""
    if not is_workspace_member(user, workspace):
        return False
    if is_workspace_admin(user, workspace):
        return True
    from plane.utils.copilot_agent_runner import agents_enabled

    return agents_enabled(workspace) and members_may_create_personal_rules(workspace)


def can_manage_kind(user, workspace, kind: str) -> bool:
    """Whether the user may create a rule of ``kind`` in the workspace."""
    if kind == CopilotAgentRule.KIND_WORKSPACE:
        return is_workspace_admin(user, workspace)
    if kind == CopilotAgentRule.KIND_PERSONAL:
        return can_create_personal_rules(user, workspace)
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
    # ``config`` blocks persist until an admin fixes the setting (no provider,
    # agents switched off, a built-in unlisted); ``manual`` is a person's Pause;
    # the rest are transient and re-checked on the next trigger.
    kind: str = "transient"


def owner_name(rule) -> str:
    """A short, safe name for the rule's owner (the person who must fix a pause)."""
    owner = getattr(rule, "owner", None)
    if owner is None:
        return "its owner"
    return (owner.display_name or owner.email or "its owner")[:120]


def _owner_has_provider(rule) -> bool:
    return has_personal_provider(rule.owner, task=AGENTS_TASK_KEY)


def owner_provider(rule):
    """The AI provider a background run of ``rule`` will use, or ``None``.

    Background runs always use the *rule owner's* personal provider: the run acts
    as its owner on shared data, so it must draw on the owner's key and their
    budget, never on a shared instance key.

    The provider is resolved for the ``agents`` task, so an owner who pinned a
    cheaper model to background work gets it here while their copilot chat keeps
    the one pinned to ``chat``. With nothing pinned to ``agents`` the resolver
    falls back to their default provider — the same row a run used before the
    ``agents`` key existed, so no existing rule changes model.
    """
    if rule.owner is None:
        return None
    from plane.utils.ai_provider import require_personal_provider

    try:
        return require_personal_provider(rule.owner, task=AGENTS_TASK_KEY)
    except Exception:  # noqa: BLE001 - a missing provider is not an error here, it is a pause
        return None


def provider_label(rule) -> str:
    """``"OpenAI · gpt-4o-mini"`` for the provider a run would use, or ``""``.

    The rule card's "Uses" row shows this so its owner can see which account and
    model a background run will actually spend — not just which provider they
    selected on some settings screen.
    """
    provider = owner_provider(rule)
    if provider is None:
        return ""
    label = str(getattr(provider, "label", "") or "AI provider")[:120]
    model = str(getattr(provider, "model", "") or "").strip()[:120]
    if not model or model == label:
        return label
    return f"{label} · {model}"[:255]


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


def check_builtin_available(rule) -> Optional[RunBlock]:
    """Whether the workspace and project still allow this rule's built-in.

    A plain rule always passes. A built-in an admin has switched off (or one
    whose project switched agents off) pauses with a sentence naming the level,
    because that is the setting a person has to change.
    """
    if not rule.builtin_key or rule.builtin_key not in BUILTIN_AGENTS:
        return None
    if rule.builtin_key in disabled_builtins(rule.workspace):
        return RunBlock(
            CopilotAgentRule.PAUSE_SETTING,
            "A workspace admin switched this agent off for the whole workspace.",
            kind="config",
        )
    project = rule.project
    if project is not None:
        if not project_agents_enabled(project):
            return RunBlock(
                CopilotAgentRule.PAUSE_SETTING,
                "A project admin switched agents off for this project.",
                kind="config",
            )
        if rule.builtin_key in project_disabled_builtins(project):
            return RunBlock(
                CopilotAgentRule.PAUSE_SETTING,
                "A project admin switched this agent off for this project.",
                kind="config",
            )
    return None


def check_rule_can_run(rule, *, user=None) -> Optional[RunBlock]:
    """The reason ``rule`` cannot start right now, or ``None`` when it can.

    ``user`` is who the run would act as. A **background** run (no ``user``)
    always acts as the rule's owner, and its provider and budget are the
    owner's: it draws on the owner's key and spend, never on a shared instance
    key. "Run now" from the rule card passes the caller, so testing a rule
    previews with the caller's provider and budget instead of spending the
    owner's tokens for them.
    """
    actor = user if user is not None else (rule.owner if rule.owner_id else None)
    from plane.utils.copilot_agent_runner import agents_enabled

    if not agents_enabled(rule.workspace):
        return RunBlock(
            CopilotAgentRule.PAUSE_SETTING,
            "Proactive agents are switched off for this workspace.",
            kind="config",
        )
    if not rule.enabled:
        return RunBlock(CopilotAgentRule.PAUSE_DISABLED, "This agent is switched off.", kind="manual")
    # The person's own switch ("Turn on my agents"). A workspace rule runs for
    # everyone, so its owner's personal switch does not stop it.
    if rule.kind == CopilotAgentRule.KIND_PERSONAL and not user_agents_enabled(rule.owner):
        return RunBlock(
            CopilotAgentRule.PAUSE_SETTING,
            "Your agents are switched off. Turn them on in your profile to run this agent.",
            kind="config",
        )

    # The project admin's switch: it applies to every rule aimed at a project,
    # not only to a built-in, so it is checked before the narrower agent checks.
    if rule.project is not None and not project_copilot_enabled(rule.project):
        return RunBlock(
            CopilotAgentRule.PAUSE_SETTING,
            "A project admin switched the copilot off for this project.",
            kind="config",
        )

    blocked = check_builtin_available(rule)
    if blocked is not None:
        return blocked

    if actor is None or not has_personal_provider(actor, task=AGENTS_TASK_KEY):
        # The sentence names the account to fix: a workspace agent runs as (and
        # pays from) its owner, so "connect a provider" alone leaves an admin
        # wondering whose.
        if user is None and rule.owner_id and rule.kind == CopilotAgentRule.KIND_WORKSPACE:
            message = f"Connect a personal AI provider for {owner_name(rule)}, this agent's owner, to run this agent."
        else:
            message = "Connect a personal AI provider to run this agent."
        return RunBlock(CopilotAgentRule.PAUSE_NO_PROVIDER, message, kind="config")

    max_runs = rule.max_runs_per_hour or 0
    if max_runs > 0 and rule_runs_last_hour(rule) >= max_runs:
        return RunBlock(
            CopilotAgentRule.PAUSE_RATE_LIMIT,
            f"This agent has run {max_runs} time(s) in the last hour; it will run again once the last hour has passed.",
        )

    workspace = rule.workspace
    usage = usage_today(workspace, actor)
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

    Only a *persistent* block is written back: a missing provider, agents
    switched off, or a built-in the workspace no longer lists. Those are the
    conditions the UI must keep showing until an admin fixes them. Transient
    blocks (a spent budget, the hourly cap) clear the reason, because they are
    re-checked on the next trigger on their own.

    A rule a person switched off keeps its Pause until somebody switches it on:
    an empty or transient check never overwrites it (that would drop the "paused
    by hand" note), and only a config block or an explicit Resume replaces it.
    """
    if block is not None and (block.kind == "config" or block.code == CopilotAgentRule.PAUSE_NO_PROVIDER):
        # A missing provider is a setting to fix wherever it is reported from,
        # so it always persists (card 44's contract for ``check_rule_can_run``).
        code = block.code
        message = block.message
    elif not rule.enabled and not block:
        code = rule.paused_code or CopilotAgentRule.PAUSE_DISABLED
        message = rule.paused_reason or "Switched off."
    elif not rule.enabled and rule.paused_code == CopilotAgentRule.PAUSE_DISABLED:
        code = rule.paused_code
        message = rule.paused_reason
    else:
        code = ""
        message = ""
    if rule.paused_code == code and rule.paused_reason == message:
        return rule
    rule.paused_code = code
    rule.paused_reason = message
    if save:
        rule.save(update_fields=["paused_code", "paused_reason", "updated_at"])
    return rule


def is_rule_paused(rule) -> bool:
    """Whether the rule is sitting on a recorded pause (a provider, a setting,
    or a person's Pause)."""
    return bool(rule.paused_code)


def pause_rule(rule, reason: str = "", *, save: bool = True):
    """Switch a rule off by hand and record that a person did it."""
    rule.enabled = False
    rule.paused_code = CopilotAgentRule.PAUSE_DISABLED
    rule.paused_reason = reason or "Paused by hand."
    if save:
        rule.save(update_fields=["enabled", "paused_code", "paused_reason", "next_run_at", "updated_at"])
    return rule


def resume_rule(rule, user=None):
    """Switch a rule back on and clear the pause it carried.

    A rule switched on again is checked immediately, so the card comes back with
    the live reason (for example "connect a provider") instead of a stale one.
    Returns the block, if any, that still stops the rule.
    """
    from plane.utils.copilot_agent_runner import advance_schedule

    was_off = not rule.enabled or rule.paused_code == CopilotAgentRule.PAUSE_DISABLED
    if was_off:
        rule.enabled = True
        rule.paused_code = ""
        rule.paused_reason = ""
        rule.save(update_fields=["enabled", "paused_code", "paused_reason", "next_run_at", "updated_at"])
        if rule.trigger_type == CopilotAgentRule.TRIGGER_SCHEDULE:
            try:
                advance_schedule(rule)
            except Exception:  # noqa: BLE001 - a broken cron leaves the rule unscheduled, not broken
                pass
    block = check_rule_can_run(rule, user=user or rule.owner)
    apply_pause(rule, block)
    return block


# ---------------------------------------------------------------------------
# Effective settings (workspace -> project -> person)
# ---------------------------------------------------------------------------


def workspace_fresh_ai_settings(workspace) -> dict:
    """The workspace's stored ``ai_settings``, read fresh from the database.

    ``getattr(obj, "ai_settings")`` can be a stale copy (a field loaded before
    another request wrote it, or restored by ``refresh_from_db``), and settings
    are exactly the kind of data that changes underneath a long-lived object.
    """
    if workspace is None or not getattr(workspace, "pk", None):
        return {}
    from plane.db.models import Workspace

    value = Workspace.objects.filter(pk=workspace.pk).values_list("ai_settings", flat=True).first()
    return value if isinstance(value, dict) else {}


def project_fresh_ai_settings(project) -> dict:
    """The project's stored ``ai_settings``, read fresh (see above)."""
    if project is None or not getattr(project, "pk", None):
        return {}
    from plane.db.models import Project

    value = Project.objects.filter(pk=project.pk).values_list("ai_settings", flat=True).first()
    return value if isinstance(value, dict) else {}


def effective_copilot_settings(user, workspace, project=None, *, can_manage_project_agents=False) -> dict:
    """What is actually true for ``user`` in ``workspace`` (and ``project``).

    One resolver for the three levels, so a screen never has to guess the
    precedence:

    * **workspace** — an admin's switches. They decide what everybody gets.
    * **project** — a project admin can only narrow: switching agents off for a
      project (or an agent off in it) takes effect even though the workspace
      allows it, and switching them on in a project cannot open what the
      workspace closed.
    * **personal** — a person's own switches. They too only narrow: a person can
      turn suggest-only agents down for themselves, never up past the workspace.

    The narrowest level wins, and no level can exceed the one above it.
    ``can_manage_project_agents`` is passed by the caller, which is the only
    place that knows project membership.
    """
    from plane.utils.copilot_agent_runner import agents_enabled
    from plane.utils.copilot_usage import USER_TOKEN_BUDGET_KEY

    # Read the stored switches, never a possibly stale in-memory copy: settings
    # are written by one admin's request and read by another's, and a workspace
    # fetched before the write (a cached field, a deferred one) would otherwise
    # report the old answer. This is the one function every screen trusts for
    # "what is actually true", so it pays for the (indexed, primary-key) read.
    if workspace is None:
        # Only reachable from a route with an unknown slug; answer conservatively
        # rather than crashing, so the screen shows "nothing is on here".
        return {
            "workspace": {
                "agents_enabled": False,
                "surfaces": {},
                "safety": {},
                "search_by_meaning": {"enabled": False},
                "budgets": {"workspace_token_budget": None, "user_token_budget": None},
            },
            "project": {
                "project_id": None,
                "agents_enabled": False,
                "copilot_enabled": False,
                "indexed": False,
            },
            "personal": {
                "suggest_only_agents": False,
                "user_token_budget": None,
                "surfaces": {},
                "always_show_diffs": True,
                "memory_enabled": False,
                "usage_today": {},
            },
            "agents": [],
            "permissions": {
                "can_approve": False,
                "can_create_workspace": False,
                "can_create_personal": False,
                "can_manage_workspace_agents": False,
                "can_manage_project_agents": False,
            },
        }

    settings_ = workspace_fresh_ai_settings(workspace)
    project_settings = project_fresh_ai_settings(project)
    # The flags below read the model's own ``ai_settings``; point each object at
    # the value just read, so one resolver call decides every level from the
    # same, current snapshot.
    if workspace is not None and getattr(workspace, "pk", None):
        workspace.ai_settings = settings_
    if project is not None and getattr(project, "pk", None):
        project.ai_settings = project_settings
    is_admin = is_workspace_admin(user, workspace)
    is_member = is_workspace_member(user, workspace)
    workspace_agents = agents_enabled(workspace)
    project_agents = project_agents_enabled(project) if project is not None else True
    personal_agents = user_agents_enabled(user)

    disabled_workspace = disabled_builtins(workspace)
    disabled_project = project_disabled_builtins(project) if project is not None else []

    # The inline surfaces: one row per surface, the workspace allow and the
    # person's own switch, with the reason whenever one of them is off.
    personal_row = user_copilot_settings(user)
    surfaces = effective_surfaces(personal_row, workspace)
    personal_surfaces = {surface: bool(payload["personal_enabled"]) for surface, payload in surfaces.items()}

    # The workspace's safety rails for big changes; an admin sets them once and
    # every turn honours them.
    safety = {
        "plan_threshold_cards": plan_threshold_cards(workspace),
        "plan_threshold_items": plan_threshold_items(workspace),
        "max_items_per_change": max_items_per_change(workspace),
    }

    budgets = {
        "workspace_token_budget": workspace_token_budget(workspace),
        "user_token_budget": user_token_budget(workspace),
    }
    today = usage_today(workspace, user) if user is not None and getattr(user, "pk", None) else None
    personal = personal_copilot_settings(user)

    agents = []
    for key, entry in BUILTIN_AGENTS.items():
        listed = key not in disabled_workspace
        project_ok = key not in disabled_project and project_agents
        agents.append(
            {
                "key": key,
                "label": entry.label,
                "description": entry.description,
                # The switch at each level. ``project_enabled`` deliberately
                # ignores the workspace: it says "this project does not block
                # it", which is what a project admin toggles. ``enabled`` is the
                # one answer that matters, and it needs every level to allow it.
                "workspace_enabled": listed,
                "project_enabled": project_ok,
                "enabled": bool(workspace_agents and listed and project_ok and personal_agents),
                "preferences": list(entry.preferences),
            }
        )

    return {
        "workspace": {
            "agents_enabled": workspace_agents,
            "approval_policy": approval_policy(workspace),
            "members_can_approve": approval_policy(workspace) == APPROVAL_ADMINS_AND_MEMBERS,
            "members_can_create_rules": members_may_create_personal_rules(workspace),
            "is_admin": is_admin,
            "is_member": is_member,
            # Every inline surface the workspace allows, with a plain sentence
            # for the settings screen.
            "surfaces": surfaces,
            "safety": safety,
            "search_by_meaning": {"enabled": search_by_meaning_enabled(workspace)},
            "budgets": budgets,
        },
        "project": {
            "project_id": str(project.id) if project is not None else None,
            "agents_enabled": project_agents,
            # A project admin's own two switches. Both only ever narrow.
            "copilot_enabled": project_copilot_enabled(project),
            "indexed": project_indexed(project),
        },
        "personal": {
            "suggest_only_agents": personal_agents,
            "user_token_budget": settings_.get(USER_TOKEN_BUDGET_KEY),
            # The person's own switches, each defaulting ON for a new user.
            "surfaces": personal_surfaces,
            "always_show_diffs": personal.get("always_show_diffs", True),
            "memory_enabled": personal.get("memory_enabled", True),
            "usage_today": personal_usage(today, budgets),
        },
        # The built-ins and whether each would run for this caller here.
        "agents": agents,
        "permissions": {
            "can_approve": can_approve_agent_suggestions(user, workspace),
            "can_create_workspace": can_manage_kind(user, workspace, CopilotAgentRule.KIND_WORKSPACE),
            "can_create_personal": can_create_personal_rules(user, workspace),
            "can_manage_workspace_agents": is_admin,
            "can_manage_project_agents": bool(project is not None and can_manage_project_agents),
        },
    }


def is_project_admin(user, workspace, project) -> bool:
    """Whether ``user`` administers ``project`` (or the whole workspace).

    A project admin can switch agents off for their project only; a workspace
    admin can do it for every project, because they already control the
    workspace-level switches above them.
    """
    from plane.db.models import ProjectMember

    if project is None or user is None or not getattr(user, "is_authenticated", False):
        return False
    if is_workspace_admin(user, workspace):
        return True
    return ProjectMember.objects.filter(
        project=project,
        member=user,
        workspace=workspace,
        role=20,
        is_active=True,
    ).exists()


def user_copilot_settings(user):
    """The user's Copilot settings row, or ``None`` before they set anything."""
    from plane.db.models import UserCopilotSettings

    if user is None or not getattr(user, "pk", None):
        return None
    return UserCopilotSettings.objects.filter(user=user).first()


def user_agents_enabled(user) -> bool:
    """Whether suggest-only agents are on for ``user`` (default on)."""
    row = user_copilot_settings(user)
    return bool(getattr(row, "agents_enabled", True))


def personal_copilot_settings(user) -> dict:
    """The person's own switches that apply across the copilot (not agent-only).

    ``always_show_diffs`` and ``memory_enabled`` live on ``UserCopilotSettings``
    and default ON for someone who has never saved anything, matching the
    model's defaults: a new user gets the fuller experience and can turn it
    down.
    """
    row = user_copilot_settings(user)
    return {
        "always_show_diffs": bool(getattr(row, "always_show_diffs", True)),
        "memory_enabled": bool(getattr(row, "memory_enabled", True)),
    }


def personal_usage(today: Optional[dict], budgets: dict) -> dict:
    """The caller's own spend today, as the "my usage today" row shows it.

    ``today`` is :func:`plane.utils.copilot_usage.usage_today`; ``None`` means
    there is no caller, so nothing has been spent. ``budget`` is the workspace's
    per-member daily cap (``None`` when the admin set none), so the screen can
    show "spent of allowed" without a second request.
    """
    if not today:
        return {"spent": 0, "prompt_tokens": 0, "completion_tokens": 0, "calls": 0, "budget": None}
    scope = today.get("user") or {}
    spent = int(scope.get("prompt_tokens") or 0) + int(scope.get("completion_tokens") or 0)
    caps = [cap for cap in (budgets.get("user_token_budget"),) if isinstance(cap, int) and cap > 0]
    return {
        "spent": spent,
        "prompt_tokens": int(scope.get("prompt_tokens") or 0),
        "completion_tokens": int(scope.get("completion_tokens") or 0),
        "cached_tokens": int(scope.get("cached_tokens") or 0),
        "calls": int(scope.get("calls") or 0),
        "budget": min(caps) if caps else None,
    }


def user_agents_settings(user) -> dict:
    """The personal "My agents" switches: on/off, digest time and channel.

    All three are per person, stored on ``UserCopilotSettings`` so they follow
    the user between devices. A missing row means "never set": agents on, no
    digest time chosen, delivery to the inbox.
    """
    row = user_copilot_settings(user)
    return {
        "suggest_only_agents": bool(getattr(row, "agents_enabled", True)),
        "digest_time": getattr(row, "digest_time", "") or "",
        "digest_delivery": getattr(row, "digest_delivery", "") or "inbox",
    }
