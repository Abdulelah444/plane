# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Proactive agents: the tasks that fire a rule, and that run it.

Three entry points, all on the ``copilot`` queue the background turn worker
uses:

* ``dispatch_agent_event`` — called once after a batch of person-authored
  ``IssueActivity`` rows is written. It turns the rows into ``RuleEvent``
  values, drops anything the agent caused itself, and enqueues an immediate
  ``run_agent_rule`` for each rule they match. One call per batch — not per
  row — is what keeps a bulk edit to one task; the per-rule debounce inside
  ``matching_rules`` keeps it to one run.
* ``run_agent_rule`` — runs one rule once (an event, or a schedule's due
  minute) and records its ``CopilotAgentRun``. A failure is logged and the run
  row says so; it never propagates back into the writer that saved the
  activity, which must not fail because an automation did.
* ``agents_schedule_tick`` — the every-minute beat task. It asks for the
  schedule rules whose stored ``next_run_at`` has arrived, moves each one's due
  time forward *before* queueing the run (so a crashed or delayed run cannot
  re-fire the same minute), and enqueues ``run_agent_rule`` with a schedule
  trigger payload.

Since card 51 every background trigger gets its ``CopilotAgentRun`` **queued**
row at queue time, not when the worker picks it up. That is what lets an admin's
kill switch find and stop runs that are still waiting in the queue, and what
makes a run a crashed worker lost visible as ``queued`` instead of missing.
``sweep_stale_runs`` (on the same every-minute tick) closes rows no worker ever
picked up, and a rule that keeps failing pauses itself with a notification.

These tasks do not call ``close_old_connections``: they are short and do not
hold a connection across a stream (the turn worker does). Cleaning up at the end
would also break an in-process caller such as the test runner, which shares its
connection with the task.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Optional

from celery import shared_task
from django.utils import timezone

from plane.utils.exception_logger import log_exception

# The queue the copilot's background work runs on (the turn worker's queue).
COPILOT_QUEUE = "copilot"

# A schedule run may be seconds late (a queue backlog) without the next minute's
# tick queueing it a second time; one older than this is stale and skipped.
SCHEDULE_GRACE_SECONDS = 300

# A queued run no worker started within this window is closed as failed
# ("never started"): a backlog that big is an outage, not a slow queue.
STALE_QUEUED_RUN_MINUTES = 30


def _queue_rule_run(rule, *, events=None, trigger_payload=None, trigger_summary="") -> Optional[object]:
    """Create the queued run for one trigger and enqueue its worker task.

    The row is created first, so the kill switch (and the stale sweep) can see a
    run that has not started yet. Returns the row, or ``None`` when the rule
    went away between reading it and queueing.
    """
    from plane.db.models import CopilotAgentRun
    from plane.utils.copilot_agent_runner import MAX_EVENTS_PER_RUN

    if trigger_summary == "" and events:
        trigger_summary = events[0].summary
    payload = dict(trigger_payload or {})
    payload.setdefault("trigger", "event" if events else "schedule")
    payload["events"] = [event.to_payload() for event in events or []][:MAX_EVENTS_PER_RUN]

    run = CopilotAgentRun.objects.create(
        rule=rule,
        trigger_summary=(trigger_summary or "")[:512],
        trigger_payload=payload,
        status=CopilotAgentRun.STATUS_QUEUED,
    )
    try:
        run_agent_rule.apply_async(
            args=[str(rule.pk)],
            kwargs={
                "events": [event.to_payload() for event in events or []],
                "trigger_payload": payload,
                "run_id": str(run.pk),
            },
            queue=COPILOT_QUEUE,
        )
    except Exception:  # noqa: BLE001 - an unqueueable run must not sit queued forever
        CopilotAgentRun.objects.filter(pk=run.pk).update(
            status=CopilotAgentRun.STATUS_FAILED,
            error="The run could not be queued.",
            finished_at=timezone.now(),
        )
        raise
    return run


@shared_task(name="plane.copilot.agent_event")
def dispatch_agent_event(event_payloads):
    """Fire the event rules that match a batch of activity.

    ``event_payloads`` is the JSON-safe list ``RuleEvent.to_payload()`` produces,
    actor included. A run acts as its owner, so a rule is skipped when the
    event's actor *is that rule's owner*: that is a run's own applied write
    coming back as activity, and firing from it would loop. Another person's rule
    still fires on the same event.
    """
    from plane.utils.copilot_agent_runner import matching_rules, rule_events_from_payloads
    from plane.utils.copilot_agent_safety import refuse_self_event

    try:
        for event in rule_events_from_payloads(event_payloads):
            for rule in matching_rules(event):
                if refuse_self_event(rule, event) is not None:
                    continue
                _queue_rule_run(rule, events=[event])
    except Exception as exc:  # noqa: BLE001 - an automation must never fail the write
        log_exception(exc)


@shared_task(name="plane.copilot.agent_run")
def run_agent_rule(rule_id, events=None, trigger_payload=None, run_id=None):
    """Run one rule once, on the run row the trigger already queued."""
    from plane.db.models import CopilotAgentRun, CopilotAgentRule
    from plane.utils.copilot_agent_runner import rule_events_from_payloads, run_agent
    from plane.utils.copilot_agent_safety import run_cancelled

    try:
        rule = CopilotAgentRule.objects.select_related("owner", "workspace", "project").filter(pk=rule_id).first()
        if rule is None:
            if run_id:
                CopilotAgentRun.objects.filter(pk=run_id, status=CopilotAgentRun.STATUS_QUEUED).update(
                    status=CopilotAgentRun.STATUS_FAILED,
                    error="The agent was deleted before this run started.",
                    finished_at=timezone.now(),
                )
            return
        run = None
        if run_id:
            run = CopilotAgentRun.objects.filter(pk=run_id, rule=rule).first()
            if run is not None:
                # A run an admin stopped while it was queued never starts.
                if run_cancelled(run.pk):
                    return
                if run.status != CopilotAgentRun.STATUS_QUEUED:
                    # Already picked up by another worker (a redelivered task):
                    # a trigger runs once.
                    return
        run_agent(rule, events=rule_events_from_payloads(events), trigger_payload=trigger_payload, run=run)
    except Exception as exc:  # noqa: BLE001
        log_exception(exc)
        if run_id:
            CopilotAgentRun.objects.filter(pk=run_id, status=CopilotAgentRun.STATUS_QUEUED).update(
                status=CopilotAgentRun.STATUS_FAILED,
                error=(str(exc)[:300] or exc.__class__.__name__),
                finished_at=timezone.now(),
            )
            # A worker that crashed before starting still counts toward the
            # rule's failure streak, so a poison rule pauses itself.
            try:
                from plane.db.models import CopilotAgentRule
                from plane.utils.copilot_agent_safety import notify_rule_paused, record_failure

                rule = CopilotAgentRule.objects.filter(pk=rule_id).first()
                if rule is not None:
                    result = record_failure(rule)
                    if result.paused:
                        notify_rule_paused(rule, rule.paused_reason)
            except Exception as inner:  # noqa: BLE001
                log_exception(inner)


@shared_task(name="plane.copilot.agents_tick")
def agents_schedule_tick():
    """Every-minute beat: queue the rules that are due, and close stale runs.

    Two kinds of due rule: schedule rules whose ``next_run_at`` has arrived, and
    cycle-report rules whose watched cycle ended since their last run (a cycle
    ends because a date passed, not because anyone wrote an activity row). Then
    the stale queued runs an outage left behind are closed, so the kill switch
    and the run history never show a run that can no longer start.
    """
    from plane.utils.copilot_agent_runner import (
        advance_schedule,
        due_cycle_report_rules,
        due_schedule_rules,
        schedule_due_at,
    )
    from plane.utils.copilot_agent_safety import sane_to_enqueue

    try:
        now = timezone.now()
        for rule in due_cycle_report_rules(now=now):
            try:
                _queue_rule_run(
                    rule,
                    trigger_payload={"trigger": "schedule", "due_at": now.isoformat()},
                    trigger_summary="A cycle ended",
                )
            except Exception as exc:  # noqa: BLE001 - one rule must not stop the tick
                log_exception(exc)
        for rule in due_schedule_rules(now=now):
            config = rule.trigger_config if isinstance(rule.trigger_config, dict) else {}
            # Read before the schedule advances: the minute that made it due.
            due_at = schedule_due_at(rule)
            # Advance first, queue second: the next tick reads the advanced
            # time, so a slow worker or a crashed run never re-fires this minute.
            advance_schedule(rule, now=now)
            if due_at is not None and (now - due_at) > timedelta(seconds=SCHEDULE_GRACE_SECONDS):
                # A tick after a long outage: the missed minute is stale, not a
                # reason to run now. The next due time is already stored.
                continue
            # A rule that is switched off, paused, or out of budget opens the
            # minute but never spends a token on it (one cheap read for the
            # refusal is cheaper than a queued model call).
            if not sane_to_enqueue(rule):
                continue
            _queue_rule_run(
                rule,
                trigger_payload={
                    "trigger": "schedule",
                    "cron": config.get("cron"),
                    "timezone": config.get("timezone") or "UTC",
                    "due_at": due_at.isoformat() if due_at else now.isoformat(),
                },
                trigger_summary=f"Schedule {config.get('cron') or ''}".strip(),
            )
    except Exception as exc:  # noqa: BLE001
        log_exception(exc)

    try:
        sweep_stale_runs()
    except Exception as exc:  # noqa: BLE001 - the sweep is housekeeping
        log_exception(exc)


def sweep_stale_runs(*, now=None, limit: int = 200) -> int:
    """Close queued runs no worker started in ``STALE_QUEUED_RUN_MINUTES``.

    The scheduler now creates a run row for every trigger, so an outage (no
    workers, a lost broker) would otherwise leave rows stuck ``queued`` forever
    and a kill switch that reports stopping runs nobody will run. One is closed
    per the normal failure path, so a rule whose runs never start still
    eventually pauses itself instead of queueing for ever.
    """
    from plane.db.models import CopilotAgentRun
    from plane.utils.copilot_agent_safety import notify_rule_paused, record_failure

    now = now or timezone.now()
    cutoff = now - timedelta(minutes=STALE_QUEUED_RUN_MINUTES)
    stale = list(
        CopilotAgentRun.objects.filter(status=CopilotAgentRun.STATUS_QUEUED, created_at__lte=cutoff)
        .select_related("rule")
        .order_by("created_at")[:limit]
    )
    closed = 0
    seen_rules = set()
    for run in stale:
        if CopilotAgentRun.objects.filter(pk=run.pk, status=CopilotAgentRun.STATUS_QUEUED).update(
            status=CopilotAgentRun.STATUS_FAILED,
            error="This run never started (no worker picked it up in time).",
            finished_at=now,
        ):
            closed += 1
            if run.rule is not None and run.rule_id not in seen_rules:
                seen_rules.add(run.rule_id)
                result = record_failure(run.rule)
                if result.paused:
                    notify_rule_paused(run.rule, run.rule.paused_reason)
    return closed
