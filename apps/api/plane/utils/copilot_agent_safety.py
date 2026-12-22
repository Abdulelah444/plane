# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Proactive agents: the rails that stop them running away, and their monitoring.

Cards 44–50 gave agents rules, runs, an inbox and shipped agents. This module is
what makes leaving them switched on safe (card 51). It owns five things:

* **Hard rules.** Structural invariants a run can never cross: agents never use
  a destructive tool (:func:`enforce_tool_policy`, :func:`destructive_disabled`),
  an event an agent's own write caused is ignored (:func:`refuse_self_event`),
  an event is fenced data (the runner renders it), and a run acts as its owner
  only (:func:`owner_still_eligible`).
* **Why a run must stop** (:func:`safety_block`). The background kill switch, a
  workspace admin's agent budget, the owner leaving the workspace or losing
  their provider, and the "it keeps failing" circuit break: after N
  consecutive failures the rule pauses itself.
* **Failing safely** (:func:`record_failure`): a failed run counts, and the one
  after the limit pauses the rule with a plain sentence.
* **Auto-pause with a notification** (:func:`notify_workspace_admins`): a rule
  that pauses itself (budget, repeated failures) tells the people who own the
  workspace why, once, so nobody has to guess why their agent went quiet.
* **Monitoring** (:func:`agent_monitor`): per-rule runs, successes, failures,
  tokens, and the suggestion acceptance rate (accepted / rejected), with the
  noisiest rejected rules first — so a rule that spams the inbox can be tuned.

The monitoring numbers are a read over ``CopilotAgentRun`` and the rule-sourced
``CopilotProposal`` rows a run created. Nothing here records spend: the runner's
``record_copilot_usage`` is still the one ledger a budget reads.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from typing import Optional

from django.utils import timezone

from plane.db.models import CopilotAgentRule, CopilotAgentRun, CopilotProposal, Notification, WorkspaceMember
from plane.utils.ai_provider import AGENTS_TASK_KEY, has_personal_provider
from plane.utils.copilot_agent_rules import (
    RunBlock,
    check_rule_can_run,
    is_workspace_admin,
    owner_name,
    visible_rules,
    workspace_role,
)

# A workspace admin's daily ceiling on what *agents* may spend, in tokens,
# stored on ``Workspace.ai_settings``. Absent means no separate ceiling (the
# workspace's own copilot token budget still applies to every run).
AGENT_WORKSPACE_BUDGET_KEY = "agent_workspace_daily_tokens"

# How many failed runs in a row pause a rule. Stored on
# ``Workspace.ai_settings[AGENT_MAX_CONSECUTIVE_FAILURES_KEY]``; each rule may
# override it in ``trigger_config["max_consecutive_failures"]``. The default is
# conservative: three failures in a row is a broken rule, not bad luck.
DEFAULT_MAX_CONSECUTIVE_FAILURES = 3
AGENT_MAX_CONSECUTIVE_FAILURES_KEY = "agent_max_consecutive_failures"

# How far back monitoring looks by default (days).
DEFAULT_MONITOR_DAYS = 7
MAX_MONITOR_DAYS = 90

# The notification ``sender``/``data.kind`` an auto-pause raises, so the UI (and
# a future notification routing switch) can recognise it.
PAUSE_NOTIFICATION_SENDER = "in_app:copilot:agent_paused"
PAUSE_NOTIFICATION_KIND = "copilot_agent_paused"

# Run statuses that are a refusal, never an execution: they neither count toward
# the failure streak nor occupy a debounce window.
NON_EXECUTION_STATUSES = frozenset(
    {
        CopilotAgentRun.STATUS_PAUSED,
        CopilotAgentRun.STATUS_SKIPPED_BUDGET,
        CopilotAgentRun.STATUS_QUEUED,
        CopilotAgentRun.STATUS_RUNNING,
    }
)


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------


def _fresh_ai_settings(workspace) -> dict:
    """``Workspace.ai_settings`` read fresh (the kill switch changes underneath)."""
    from plane.utils.copilot_agent_rules import workspace_fresh_ai_settings

    return workspace_fresh_ai_settings(workspace)


def agent_budget(workspace) -> Optional[int]:
    """The workspace's daily agent token ceiling, or ``None`` when unset."""
    raw = _fresh_ai_settings(workspace).get(AGENT_WORKSPACE_BUDGET_KEY)
    if isinstance(raw, bool):
        return None
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def max_consecutive_failures(rule) -> int:
    """How many failed runs in a row pause ``rule``.

    A rule may carry its own limit in ``trigger_config``; otherwise the
    workspace setting; otherwise :data:`DEFAULT_MAX_CONSECUTIVE_FAILURES`. Zero
    (or a non-positive value) disables the circuit break for that rule.
    """
    config = rule.trigger_config if isinstance(rule.trigger_config, dict) else {}
    raw = config.get("max_consecutive_failures")
    if raw is None:
        raw = _fresh_ai_settings(rule.workspace).get(AGENT_MAX_CONSECUTIVE_FAILURES_KEY)
    if raw is None:
        return DEFAULT_MAX_CONSECUTIVE_FAILURES
    if isinstance(raw, bool):
        return DEFAULT_MAX_CONSECUTIVE_FAILURES
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_MAX_CONSECUTIVE_FAILURES
    # A negative value is nonsense; zero is the explicit "never pause for this".
    return max(0, value)


def agent_tokens_today(workspace) -> int:
    """Tokens every agent run in ``workspace`` spent today (prompt + completion)."""
    today = timezone.localdate()
    from django.db.models import Sum
    from django.db.models.functions import Coalesce

    counts = CopilotAgentRun.objects.filter(rule__workspace=workspace, created_at__date=today).aggregate(
        prompt=Coalesce(Sum("prompt_tokens"), 0),
        completion=Coalesce(Sum("completion_tokens"), 0),
    )
    return int(counts["prompt"]) + int(counts["completion"])


# ---------------------------------------------------------------------------
# Hard rules
# ---------------------------------------------------------------------------


def enforce_tool_policy(rule) -> list[str]:
    """The write tools ``rule`` may propose, with anything outside the policy
    removed.

    The API and the runner already refuse a destructive or unknown tool, but a
    row written directly (a migration, a fixture, a hand edit) could still carry
    one. Every run reads its allowance through here, so a destructive tool in
    ``allowed_tools`` is inert no matter how it got there.
    """
    from plane.utils.copilot_agent_rules import ALLOWED_AGENT_TOOLS

    tools = rule.allowed_tools if isinstance(rule.allowed_tools, list) else []
    if not tools:
        return []
    # Read the tier sets from ``ai_copilot`` so a future re-tier narrows this
    # list automatically, without touching this function.
    from plane.utils import ai_copilot

    forbidden = ai_copilot.DESTRUCTIVE_TOOLS | (ai_copilot.ALL_TOOLS - ai_copilot.MUTATING_TOOLS)
    keep: list[str] = []
    for tool in tools:
        if not isinstance(tool, str) or tool in forbidden or tool not in ALLOWED_AGENT_TOOLS:
            continue
        if tool not in keep:
            keep.append(tool)
    return keep


def destructive_disabled(rule, disabled: set[str]) -> set[str]:
    """``disabled`` plus every destructive tool (and every write the rule did
    not list). The one set a background run hands to the turn loop."""
    from plane.utils import ai_copilot

    allowed = set(enforce_tool_policy(rule))
    writes = ai_copilot.MUTATING_TOOLS | ai_copilot.DESTRUCTIVE_TOOLS
    return set(disabled) | ai_copilot.DESTRUCTIVE_TOOLS | {tool for tool in writes if tool not in allowed}


def refuse_self_event(rule, event) -> Optional[str]:
    """Why ``rule`` must ignore ``event``, or ``None`` when it is new information.

    A run acts as its owner, so a proposal it got approved writes activity rows
    whose actor is that owner. Firing from those would loop: "the agent edits a
    work item → the edit is an event → the agent edits it again". The explicit
    ``produced_by`` marker is refused too, alongside the actor check, so a future
    write path that records a different actor still cannot re-trigger the run
    that made it.
    """
    from plane.utils.copilot_agent_runner import caused_by_agent

    if getattr(event, "produced_by", "") and str(event.produced_by) == str(rule.id):
        return "This event was produced by the agent itself."
    if rule.owner_id and caused_by_agent(event, owner_id=rule.owner_id):
        # A write that ran as the owner is how an approved proposal comes back
        # as activity; refusing it is what stops "the agent edits → the edit is
        # an event → the agent edits again".
        return "This event was caused by the agent's own owner, so the agent made it."
    return None


def owner_still_eligible(rule, *, has_provider=None) -> Optional[RunBlock]:
    """Why the rule's owner can no longer run it, or ``None``.

    Background runs act as (and are paid for by) the rule's owner. If they left
    the workspace, or lost their personal provider, every run would fail on a
    permission or an authentication error — so the rule pauses with the sentence
    that names the fix.
    """
    owner = getattr(rule, "owner", None)
    if owner is None or not getattr(owner, "is_active", True):
        return RunBlock(
            CopilotAgentRule.PAUSE_SETTING,
            "This agent's owner is no longer an active member, so it cannot run. A workspace admin can "
            "delete it or create it again under a new owner.",
            kind="config",
        )
    if workspace_role(owner, rule.workspace) not in (20, 15):
        return RunBlock(
            CopilotAgentRule.PAUSE_SETTING,
            "This agent's owner has left the workspace, so it cannot run. A workspace admin can delete it "
            "or create it again under a new owner.",
            kind="config",
        )
    # The provider sentence names the account to fix for a shared agent; a
    # personal one is the owner's own, so a shorter sentence is enough.
    provider_check = has_provider or has_personal_provider
    if not provider_check(owner, task=AGENTS_TASK_KEY):
        if rule.kind == CopilotAgentRule.KIND_WORKSPACE:
            message = f"Connect a personal AI provider for {owner_name(rule)}, this agent's owner, to run this agent."
        else:
            message = "Connect a personal AI provider to run this agent."
        return RunBlock(CopilotAgentRule.PAUSE_NO_PROVIDER, message, kind="config")
    return None


# ---------------------------------------------------------------------------
# Why a run must stop
# ---------------------------------------------------------------------------


def safety_block(rule) -> Optional[RunBlock]:
    """The safety rail that stops a background run right now, or ``None``.

    Layered before (and cheap next to) :func:`check_rule_can_run`: the workspace
    kill switch, the owner's eligibility, the workspace agent budget, then the
    per-rule and per-owner checks the rules module already owns.
    """
    from plane.utils.copilot_agent_runner import agents_enabled

    if not agents_enabled(rule.workspace):
        return RunBlock(
            CopilotAgentRule.PAUSE_SETTING,
            "Proactive agents are switched off for this workspace.",
            kind="config",
        )

    ineligible = owner_still_eligible(rule)
    if ineligible is not None:
        return ineligible

    budget = agent_budget(rule.workspace)
    if budget is not None and agent_tokens_today(rule.workspace) >= budget:
        return RunBlock(
            CopilotAgentRule.PAUSE_BUDGET,
            "The workspace's daily agent budget is spent; agents will run again tomorrow. "
            "A workspace admin can raise it in the agent settings.",
            skipped_budget=True,
        )

    return check_rule_can_run(rule)


def sane_to_enqueue(rule) -> bool:
    """Whether a background trigger worth a model call should even be queued.

    The scheduler asks this before creating a run row for a due minute: a rule
    that is switched off, paused by a person, or whose owner cannot run it would
    otherwise spend a queued row (and monitoring noise) per minute until somebody
    noticed. It is the same decision :func:`safety_block` makes, asked early.
    The worker asks again — this is an optimisation, never the gate.
    """
    return safety_block(rule) is None


# ---------------------------------------------------------------------------
# Failure streak and auto-pause
# ---------------------------------------------------------------------------


def consecutive_failures(rule) -> int:
    """How many of ``rule``'s most recent executions failed, in a row.

    Refusals (paused, skipped for budget) are not executions and stop the walk:
    a rule that could not run is not broken, and a test run in between must not
    inherit a streak from before it.
    """
    streak = 0
    rows = CopilotAgentRun.objects.filter(rule=rule).order_by("-created_at").values_list("status", flat=True)[:50]
    for status in rows:
        if status in NON_EXECUTION_STATUSES:
            break
        if status == CopilotAgentRun.STATUS_FAILED:
            streak += 1
            continue
        break
    return streak


def failures_before_pause(rule) -> int:
    """How many more failures in a row ``rule`` may take before it pauses."""
    limit = max_consecutive_failures(rule)
    if limit <= 0:
        return -1  # disabled
    return max(0, limit - consecutive_failures(rule))


@dataclass(frozen=True)
class FailureResult:
    """What :func:`record_failure` decided: the streak and whether it paused."""

    streak: int
    paused: bool


def record_failure(rule) -> FailureResult:
    """Count the just-recorded failed run; pause the rule when the limit is hit.

    Called after a run row is written ``failed``. The pause is the same
    ``paused_code`` a person's Pause uses, with a sentence that says *why* (a
    repeated failure) and what to do (fix the provider or the instruction, then
    Resume) — so the rule card never says "paused" without a reason.
    """
    streak = consecutive_failures(rule)
    limit = max_consecutive_failures(rule)
    if limit <= 0 or streak < limit:
        return FailureResult(streak=streak, paused=False)

    rule.enabled = False
    rule.paused_code = CopilotAgentRule.PAUSE_DISABLED
    rule.paused_reason = (
        f"Paused after failing {streak} runs in a row. Check that this agent's provider is working "
        "and its instruction still makes sense, then switch it on again."
    )
    rule.save(update_fields=["enabled", "paused_code", "paused_reason", "updated_at"])
    return FailureResult(streak=streak, paused=True)


def notify_rule_paused(rule, reason: str, *, by=None, project=None) -> None:
    """Tell the workspace admins (and the rule's owner) that a rule paused.

    Best-effort: a notification problem never fails the run that caused it. The
    requesters are deduplicated per user *and* per rule per day, so a rule that
    pauses once does not notify the same admin twice.
    """
    try:
        notify_workspace_admins(
            rule.workspace,
            data={
                "kind": PAUSE_NOTIFICATION_KIND,
                "rule_id": str(rule.id),
                "rule_name": rule.name,
                "reason": str(reason or "")[:1000],
                "owner_name": (rule.owner.display_name or rule.owner.email) if rule.owner_id else "",
                "url": agents_settings_path(rule.workspace),
            },
            title=f"{rule.name} paused",
            message={"title": rule.name, "message": str(reason or "")[:500]},
            project=project if project is not None else rule.project,
            entity_identifier=rule.id,
            triggered_by=by if by is not None else (rule.owner if rule.owner_id else None),
            include_user_id=rule.owner_id,
            dedupe_key=str(rule.id),
        )
    except Exception as exc:  # noqa: BLE001 - a notification must never fail a run
        from plane.utils.exception_logger import log_exception

        log_exception(exc)


def agents_settings_path(workspace) -> str:
    """The settings route a paused-agent notification links to."""
    from django.conf import settings

    base = (getattr(settings, "WEB_URL", None) or "").rstrip("/")
    path = f"/{workspace.slug}/settings/workspace/ai/"
    return f"{base}{path}" if base else path


def notify_workspace_admins(
    workspace,
    *,
    data: dict,
    title: str,
    message: dict,
    project=None,
    entity_identifier=None,
    triggered_by=None,
    include_user_id=None,
    dedupe_key: str = "",
) -> int:
    """Raise one in-app notification per workspace admin (plus ``include_user_id``).

    ``dedupe_key`` suppresses a repeat for the same user and rule within a day,
    so a rule stuck in a failure loop cannot spam the inbox with one notice per
    run. Returns how many notifications were created.
    """
    recipients = set(
        WorkspaceMember.objects.filter(workspace=workspace, is_active=True, role=20).values_list("member_id", flat=True)
    )
    if include_user_id:
        recipients.add(include_user_id)
    if not recipients:
        return 0

    if dedupe_key:
        since = timezone.now() - timedelta(days=1)
        already_told = set(
            Notification.objects.filter(
                workspace=workspace,
                entity_name="copilot_agent_paused",
                entity_identifier=entity_identifier,
                created_at__gte=since,
            ).values_list("receiver_id", flat=True)
        )
        recipients -= already_told
    if not recipients:
        return 0

    rows = [
        Notification(
            workspace=workspace,
            project=project,
            data=data,
            entity_identifier=entity_identifier,
            entity_name=PAUSE_NOTIFICATION_KIND,
            title=title[:255],
            message=message,
            message_html="<p></p>",
            sender=PAUSE_NOTIFICATION_SENDER,
            triggered_by=triggered_by,
            receiver_id=receiver_id,
        )
        for receiver_id in recipients
    ]
    Notification.objects.bulk_create(rows, batch_size=100)
    return len(rows)


# ---------------------------------------------------------------------------
# Kill switch: stop queued and running runs
# ---------------------------------------------------------------------------


def stop_rule_runs(rule) -> int:
    """Mark every queued or running run of ``rule`` as paused (the kill switch).

    A run that already reached the model loop sees :func:`run_cancelled` and
    stops between events; this closes the ones that were queued behind it, so a
    backlog cannot keep spending after an admin switched agents off. Returns how
    many rows were closed.
    """
    now = timezone.now()
    updated = CopilotAgentRun.objects.filter(
        rule=rule,
        status__in=(CopilotAgentRun.STATUS_QUEUED, CopilotAgentRun.STATUS_RUNNING),
    ).update(
        status=CopilotAgentRun.STATUS_PAUSED,
        error="Stopped: proactive agents were switched off for this workspace.",
        finished_at=now,
    )
    try:
        rule.next_run_at = None
        rule.save(update_fields=["next_run_at", "updated_at"])
    except Exception:  # noqa: BLE001 - the runs are already stopped
        pass
    return updated


def run_cancelled(run_id) -> bool:
    """Whether a run was stopped after it started (checked between events)."""
    if not run_id:
        return False
    status = CopilotAgentRun.objects.filter(pk=run_id).values_list("status", flat=True).first()
    return status == CopilotAgentRun.STATUS_PAUSED


# ---------------------------------------------------------------------------
# Monitoring
# ---------------------------------------------------------------------------


def _ratio(numerator: int, denominator: int) -> Optional[float]:
    return round(numerator / denominator, 4) if denominator else None


def monitor_since(days: Optional[int]) -> "timezone.datetime":
    try:
        window = int(days) if days is not None else DEFAULT_MONITOR_DAYS
    except (TypeError, ValueError):
        window = DEFAULT_MONITOR_DAYS
    window = max(1, min(window, MAX_MONITOR_DAYS))
    return timezone.now() - timedelta(days=window)


def agent_monitor(user, workspace, *, days: Optional[int] = None) -> dict:
    """What this caller's agents did over the last ``days``, rule by rule.

    Every number is a read over the runs and the suggestions the runs produced:
    runs, successes, failures, refusals, tokens, suggestions, accepted,
    rejected, expired. ``acceptance_rate`` is accepted / (accepted + rejected):
    a snoozed or still-pending suggestion is not an answer, and an expired one
    is separately counted (the agent asked and nobody answered). ``rejected``
    rules are listed noisiest-first so the screen can say "this rule keeps
    asking for things people do not want — tune or pause it".

    A member sees their own rules and the workspace rules they may see; an admin
    sees every workspace rule in the workspace (an admin is who tunes them).
    """
    since = monitor_since(days)
    rules = list(
        visible_rules(user, workspace)
        .filter(deleted_at__isnull=True)
        .select_related("owner", "project")
        .order_by("name")
    )
    if not rules:
        # The same shape a populated answer has, so the screen never has to
        # special-case "no agents yet".
        return {
            "days": (timezone.now() - since).days,
            "since": since.isoformat(),
            "rules": [],
            "totals": _empty_totals(),
            "top_rejected": [],
            "paused": [],
            "budget": {"daily_tokens": agent_budget(workspace), "tokens_today": agent_tokens_today(workspace)},
            "viewer": {"is_admin": is_workspace_admin(user, workspace)},
        }

    rule_ids = [rule.id for rule in rules]

    runs: dict[str, dict] = {
        str(rule.id): {
            "runs": 0,
            "succeeded": 0,
            "failed": 0,
            "paused": 0,
            "skipped_budget": 0,
            "tokens": 0,
            "last_run_at": None,
        }
        for rule in rules
    }
    for rule_id, status, prompt, completion, created_at in CopilotAgentRun.objects.filter(
        rule_id__in=rule_ids, created_at__gte=since
    ).values_list("rule_id", "status", "prompt_tokens", "completion_tokens", "created_at"):
        row = runs[str(rule_id)]
        row["runs"] += 1
        row["tokens"] += int(prompt or 0) + int(completion or 0)
        if row["last_run_at"] is None or created_at > row["last_run_at"]:
            row["last_run_at"] = created_at
        if status == CopilotAgentRun.STATUS_DONE:
            row["succeeded"] += 1
        elif status == CopilotAgentRun.STATUS_FAILED:
            row["failed"] += 1
        elif status == CopilotAgentRun.STATUS_PAUSED:
            row["paused"] += 1
        elif status == CopilotAgentRun.STATUS_SKIPPED_BUDGET:
            row["skipped_budget"] += 1

    suggestions: dict[str, dict] = {
        str(rule.id): {"suggestions": 0, "accepted": 0, "rejected": 0, "expired": 0, "pending": 0} for rule in rules
    }
    for rule_id, status in CopilotProposal.objects.filter(
        rule_id__in=rule_ids, source="rule", created_at__gte=since
    ).values_list("rule_id", "status"):
        row = suggestions.get(str(rule_id))
        if row is None:
            continue
        row["suggestions"] += 1
        if status in (CopilotProposal.STATUS_APPLIED, CopilotProposal.STATUS_APPROVED):
            row["accepted"] += 1
        elif status == CopilotProposal.STATUS_REJECTED:
            row["rejected"] += 1
        elif status == CopilotProposal.STATUS_EXPIRED:
            row["expired"] += 1
        elif status == CopilotProposal.STATUS_PENDING:
            row["pending"] += 1

    totals = _empty_totals()
    rows = []
    for rule in rules:
        run_row = runs[str(rule.id)]
        suggestion_row = suggestions[str(rule.id)]
        accepted, rejected = suggestion_row["accepted"], suggestion_row["rejected"]
        answered = accepted + rejected
        item = {
            "rule_id": str(rule.id),
            "name": rule.name,
            "kind": rule.kind,
            "builtin_key": rule.builtin_key,
            "owner": {
                "id": str(rule.owner_id) if rule.owner_id else None,
                "name": (rule.owner.display_name or rule.owner.email)
                if getattr(rule, "owner", None) is not None
                else "",
            },
            "project_id": str(rule.project_id) if rule.project_id else None,
            "enabled": rule.enabled,
            "paused_code": rule.paused_code,
            "paused_reason": rule.paused_reason,
            **run_row,
            "last_run_at": run_row["last_run_at"].isoformat() if run_row["last_run_at"] else None,
            "tokens_today": _rule_tokens_today(rule),
            **suggestion_row,
            "answered": answered,
            "acceptance_rate": _ratio(accepted, answered),
            "consecutive_failures": consecutive_failures(rule),
        }
        rows.append(item)
        totals["rules"] += 1
        for key in ("runs", "succeeded", "failed", "paused", "skipped_budget", "tokens"):
            totals[key] += item[key]
        for key in ("suggestions", "accepted", "rejected", "expired", "pending"):
            totals[key] += item[key]
        if rule.paused_code:
            totals["paused_rules"] += 1

    totals["acceptance_rate"] = _ratio(totals["accepted"], totals["accepted"] + totals["rejected"])

    rows.sort(key=lambda item: item["runs"], reverse=True)
    top_rejected = sorted(
        (item for item in rows if item["rejected"] > 0),
        key=lambda item: (item["rejected"], -item["accepted"]),
        reverse=True,
    )[:5]
    paused = [item for item in rows if item["paused_code"]]

    return {
        "days": (timezone.now() - since).days,
        "since": since.isoformat(),
        "rules": rows,
        "totals": totals,
        "top_rejected": [
            {
                "rule_id": item["rule_id"],
                "name": item["name"],
                "rejected": item["rejected"],
                "accepted": item["accepted"],
                "suggestions": item["suggestions"],
                "acceptance_rate": item["acceptance_rate"],
            }
            for item in top_rejected
        ],
        "paused": [
            {
                "rule_id": item["rule_id"],
                "name": item["name"],
                "paused_code": item["paused_code"],
                "paused_reason": item["paused_reason"],
            }
            for item in paused
        ],
        "budget": {
            "daily_tokens": agent_budget(workspace),
            "tokens_today": agent_tokens_today(workspace),
        },
        "viewer": {"is_admin": is_workspace_admin(user, workspace)},
    }


def _rule_tokens_today(rule) -> int:
    from plane.utils.copilot_agent_rules import rule_tokens_today

    return rule_tokens_today(rule)


def _empty_totals() -> dict:
    return {
        "rules": 0,
        "paused_rules": 0,
        "runs": 0,
        "succeeded": 0,
        "failed": 0,
        "paused": 0,
        "skipped_budget": 0,
        "tokens": 0,
        "suggestions": 0,
        "accepted": 0,
        "rejected": 0,
        "expired": 0,
        "pending": 0,
        "acceptance_rate": None,
    }
