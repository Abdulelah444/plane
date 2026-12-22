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

These tasks do not call ``close_old_connections``: they are short and do not
hold a connection across a stream (the turn worker does). Cleaning up at the end
would also break an in-process caller such as the test runner, which shares its
connection with the task.
"""

from __future__ import annotations

from datetime import timedelta

from celery import shared_task
from django.utils import timezone

from plane.utils.exception_logger import log_exception

# The queue the copilot's background work runs on (the turn worker's queue).
COPILOT_QUEUE = "copilot"

# A schedule run may be seconds late (a queue backlog) without the next minute's
# tick queueing it a second time; one older than this is stale and skipped.
SCHEDULE_GRACE_SECONDS = 300


@shared_task(name="plane.copilot.agent_event")
def dispatch_agent_event(event_payloads):
    """Fire the event rules that match a batch of activity.

    ``event_payloads`` is the JSON-safe list ``RuleEvent.to_payload()`` produces,
    actor included. A run acts as its owner, so a rule is skipped when the
    event's actor *is that rule's owner*: that is a run's own applied write
    coming back as activity, and firing from it would loop. Another person's rule
    still fires on the same event.
    """
    from plane.utils.copilot_agent_runner import caused_by_agent, matching_rules, rule_events_from_payloads

    try:
        for event in rule_events_from_payloads(event_payloads):
            for rule in matching_rules(event):
                if caused_by_agent(event, owner_id=rule.owner_id):
                    continue
                run_agent_rule.apply_async(
                    args=[str(rule.pk)],
                    kwargs={"events": [event.to_payload()]},
                    queue=COPILOT_QUEUE,
                )
    except Exception as exc:  # noqa: BLE001 - an automation must never fail the write
        log_exception(exc)


@shared_task(name="plane.copilot.agent_run")
def run_agent_rule(rule_id, events=None, trigger_payload=None):
    """Run one rule once and record its run."""
    from plane.db.models import CopilotAgentRule
    from plane.utils.copilot_agent_runner import rule_events_from_payloads, run_agent

    try:
        rule = CopilotAgentRule.objects.select_related("owner", "workspace", "project").filter(pk=rule_id).first()
        if rule is None:
            return
        run_agent(rule, events=rule_events_from_payloads(events), trigger_payload=trigger_payload)
    except Exception as exc:  # noqa: BLE001
        log_exception(exc)


@shared_task(name="plane.copilot.agents_tick")
def agents_schedule_tick():
    """Every-minute beat: queue the rules that are due.

    Two kinds: schedule rules whose ``next_run_at`` has arrived, and cycle-report
    rules whose watched cycle ended since their last run (a cycle ends because a
    date passed, not because anyone wrote an activity row).
    """
    from plane.utils.copilot_agent_runner import advance_schedule, due_cycle_report_rules, due_schedule_rules

    try:
        now = timezone.now()
        for rule in due_cycle_report_rules(now=now):
            try:
                run_agent_rule.apply_async(
                    args=[str(rule.pk)],
                    kwargs={"trigger_payload": {"trigger": "schedule", "due_at": now.isoformat()}},
                    queue=COPILOT_QUEUE,
                )
            except Exception as exc:  # noqa: BLE001 - one rule must not stop the tick
                log_exception(exc)
        for rule in due_schedule_rules(now=now):
            config = rule.trigger_config if isinstance(rule.trigger_config, dict) else {}
            due_at = rule.next_run_at
            # Advance first, queue second: the next tick reads the advanced
            # time, so a slow worker or a crashed run never re-fires this minute.
            advance_schedule(rule, now=now)
            if due_at is not None and (now - due_at) > timedelta(seconds=SCHEDULE_GRACE_SECONDS):
                # A tick after a long outage: the missed minute is stale, not a
                # reason to run now. The next due time is already stored.
                continue
            run_agent_rule.apply_async(
                args=[str(rule.pk)],
                kwargs={
                    "trigger_payload": {
                        "trigger": "schedule",
                        "cron": config.get("cron"),
                        "timezone": config.get("timezone") or "UTC",
                        "due_at": due_at.isoformat() if due_at else now.isoformat(),
                    }
                },
                queue=COPILOT_QUEUE,
            )
    except Exception as exc:  # noqa: BLE001
        log_exception(exc)
