# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Proactive agents: the dry-run preview shown before a rule is switched on.

When someone describes a rule in words, the Copilot fills in the trigger,
instruction and allowed tools and proposes it. Before anyone approves that
proposal, the card says what the rule *would have done* — "This would have
fired 4 times last week" — so a rule that is far too broad (an event that fires
on every work-item edit) is caught while it is still a proposal.

Two sources, and the preview always says which one it used:

* **A schedule rule** is counted by the schedule itself. The cron expression is
  expanded over the last :data:`LOOKBACK_DAYS` days in the rule's own timezone,
  so "every Monday" counts Mondays and nothing else. No run is needed and no
  model is called.
* **An event rule** is counted from the events that actually happened in the
  recent past, read from the activity tables the events are published from. A
  rule that listens for ``work_item.created`` sees the work items created in the
  window; one that filters to a state or a priority narrows that count the way
  the trigger would.

The count is deliberately a *forecast*, not a promise: it answers "how often
would this have started" and stops there. Nothing here runs the agent, spends
tokens, or touches a project beyond reading it for the actor's own visibility.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Optional

from django.utils import timezone

# How far back the preview looks. A week answers "per week" directly, which is
# the unit people use when they describe a rule; two weeks smooths a quiet
# Monday without making the window so wide that a stale workspace dominates.
LOOKBACK_DAYS = 7

# A rule that would start more often than this in the window is almost
# certainly not what the author meant, so the preview says so in words. A
# schedule can fire at most once per matching day (the cron shapes the editor
# offers carry one time of day), so a daily rule tops out at ``LOOKBACK_DAYS``
# and never trips this. An event rule whose event happened this many times in a
# week is firing on a very busy trigger — exactly the "too broad" case the
# preview exists to catch — so the threshold is set where event noise starts.
BUSY_THRESHOLD = 50


def _zone(name: str):
    """The rule's timezone, falling back to UTC for anything unknown."""
    from zoneinfo import ZoneInfo

    try:
        return ZoneInfo(name or "UTC")
    except Exception:  # noqa: BLE001 - an unknown zone is not a reason to fail a preview
        return ZoneInfo("UTC")


def _cron_weekdays(field: str) -> Optional[set[int]]:
    """Expand a cron day-of-week field to 0–6 (Sunday = 0), or ``None`` if unparseable.

    Supports ``*``, single numbers, names, ranges and comma lists — the shapes
    the editor offers. An unsupported shape returns ``None`` so the caller
    falls back to "every day" rather than guessing wrong.
    """
    names = {"sun": 0, "mon": 1, "tue": 2, "wed": 3, "thu": 4, "fri": 5, "sat": 6}
    field = field.strip().lower()
    if field in ("*", "?"):
        return set(range(7))
    days: set[int] = set()
    for part in field.split(","):
        part = part.strip()
        if not part:
            return None
        step = 1
        if "/" in part:
            part, _, step_text = part.partition("/")
            if not step_text.isdigit():
                return None
            step = int(step_text)
        if "-" in part:
            low, _, high = part.partition("-")
        else:
            low = high = part

        def value(token: str) -> Optional[int]:
            if token.isdigit():
                number = int(token)
                return number % 7 if 0 <= number <= 7 else None
            return names.get(token)

        start, end = value(low), value(high)
        if start is None or end is None:
            return None
        # A cron weekday range may wrap (fri-sun); walk it forward mod 7.
        current = start
        for _ in range(8):
            days.add(current)
            if current == end:
                break
            current = (current + step) % 7
        else:
            return None
    return days or None


def _cron_day_of_month(field: str) -> Optional[set[int]]:
    """Expand a cron day-of-month field to 1–31, or ``None`` if unparseable."""
    field = field.strip()
    if field in ("*", "?"):
        return set(range(1, 32))
    days: set[int] = set()
    for part in field.split(","):
        part = part.strip()
        if not part:
            return None
        step = 1
        if "/" in part:
            part, _, step_text = part.partition("/")
            if not step_text.isdigit():
                return None
            step = int(step_text)
        if "-" in part:
            low, _, high = part.partition("-")
        else:
            low = high = part
        if not (low.isdigit() and high.isdigit()):
            return None
        start, end = int(low), int(high)
        if not (1 <= start <= 31 and 1 <= end <= 31 and start <= end):
            return None
        days.update(range(start, end + 1, step))
    return days or None


def count_cron_fires(cron: str, start: date, end: date, timezone_name: str = "UTC") -> Optional[int]:
    """How many times ``cron`` fires on the days ``start``..``end`` (inclusive).

    Only the date components that decide *whether* a run happens are read — the
    day of week, the day of month and the month. The minute and hour decide
    *when*, and the runner fires a rule at most once per its own time (a schedule
    has a single time of day in the shapes the editor offers), so counting one
    fire per matching day is the number of starts. ``None`` means the expression
    is not one this preview understands.
    """
    fields = (cron or "").split()
    if len(fields) != 5:
        return None
    _, _, dom, month, dow = fields

    weekdays = _cron_weekdays(dow)
    days_of_month = _cron_day_of_month(dom)
    if weekdays is None or days_of_month is None:
        return None
    months = _cron_day_of_month(month) if month not in ("*", "?") else None
    if month not in ("*", "?") and months is None:
        return None
    # Cron's day-of-month/day-of-week rule: when both are restricted a day
    # matches if *either* does; when one is ``*`` only the other decides.
    dom_restricted = dom not in ("*", "?")
    dow_restricted = dow not in ("*", "?")

    fires = 0
    current = start
    while current <= end:
        if months is None or current.month in months:
            in_dom = current.day in days_of_month
            # Python's weekday(): Monday = 0. Cron: Sunday = 0.
            in_dow = (current.weekday() + 1) % 7 in weekdays
            if dom_restricted and dow_restricted:
                matches = in_dom or in_dow
            elif dom_restricted:
                matches = in_dom
            elif dow_restricted:
                matches = in_dow
            else:
                matches = True
            if matches:
                fires += 1
        current += timedelta(days=1)
    return fires


def _window(timezone_name: str = "UTC") -> tuple[datetime, datetime, date, date]:
    """The preview window: the last ``LOOKBACK_DAYS`` days up to now, in the rule's zone."""
    zone = _zone(timezone_name)
    now = timezone.now().astimezone(zone)
    start_day = (now - timedelta(days=LOOKBACK_DAYS - 1)).date()
    end_day = now.date()
    start = datetime.combine(start_day, time.min, tzinfo=zone)
    return start, now, start_day, end_day


def _line(count: int, unit: str, window_label: str, region: str) -> str:
    """The plain-English sentence the card shows for a count.

    ``region`` is a comma-joined clause, so it only reads right when it is set
    off from the trigger by "for" — "scheduledevery project" is what a bare
    concatenation produces, and an event phrase ("a work item is created,
    every project") reads as if the project were part of the condition.
    """
    elsewhere = f" for {region}" if region else ""
    if count == 0:
        return f"This would not have fired {window_label} ({unit}{elsewhere})."
    times = "time" if count == 1 else "times"
    sentence = f"This would have fired {count} {times} {window_label} ({unit}{elsewhere})."
    if count > BUSY_THRESHOLD:
        sentence += " That is very often — consider narrowing the trigger."
    return sentence


def _region(project, filters: Optional[dict]) -> str:
    """Where the rule looks, as a clause appended to the count."""
    parts = []
    if project is not None:
        parts.append(project.name)
    else:
        parts.append("every project")
    filters = filters or {}
    if filters.get("state"):
        parts.append(f"{filters['state']} items")
    if filters.get("priority"):
        parts.append(f"{filters['priority']} priority")
    return ", ".join(parts)


def schedule_dry_run(cron: str, timezone_name: str = "UTC", *, project=None, filters=None) -> dict:
    """The preview for a schedule rule, counted from the cron expression."""
    _, _, start_day, end_day = _window(timezone_name)
    count = count_cron_fires(cron, start_day, end_day, timezone_name)
    if count is None:
        return {
            "source": "schedule",
            "count": 0,
            "known": False,
            "summary": "This schedule is not one the preview can count; check it before switching the agent on.",
        }
    window_label = f"in the last {LOOKBACK_DAYS} days"
    return {
        "source": "schedule",
        "count": count,
        "known": True,
        "window_days": LOOKBACK_DAYS,
        "summary": _line(count, "scheduled", window_label, _region(project, filters)),
    }


def _event_count(event: str, start: datetime, end: datetime, project, filters: dict) -> Optional[int]:
    """How many ``event`` happened in the window, or ``None`` when uncountable.

    Read from the same tables the trigger hook publishes from, so the count and
    the real trigger agree. Each branch mirrors what the event means:

    * ``work_item.created`` — work items created in the window.
    * ``work_item.updated`` / ``work_item.state_changed`` — work items whose
      activity in the window records an update / a state change.
    * ``work_item.assigned`` — assignees recorded in the window.
    * ``work_item.comment_added`` — comments created in the window.
    * ``intake_item.created`` — intake work items created in the window.
    * ``cycle.started`` / ``cycle.ended`` — cycles that started / ended in it.
    """
    from plane.db.models import Cycle, Issue, IssueActivity, IssueAssignee, IssueComment

    issues = Issue.issue_objects.filter(created_at__gte=start, created_at__lte=end)
    if project is not None:
        issues = issues.filter(project=project)
    if filters.get("state"):
        issues = issues.filter(state__name=filters["state"])
    if filters.get("priority"):
        issues = issues.filter(priority=filters["priority"])

    if event == "work_item.created":
        return issues.count()

    if event in ("work_item.updated", "work_item.state_changed"):
        activities = IssueActivity.objects.filter(issue__in=issues, created_at__gte=start, created_at__lte=end)
        if event == "work_item.state_changed":
            activities = activities.filter(field="state")
        return activities.values("issue_id").distinct().count()

    if event == "work_item.assigned":
        return (
            IssueAssignee.objects.filter(issue__in=issues, created_at__gte=start, created_at__lte=end)
            .values("issue_id", "assignee_id")
            .distinct()
            .count()
        )

    if event == "work_item.comment_added":
        return IssueComment.objects.filter(issue__in=issues, created_at__gte=start, created_at__lte=end).count()

    if event == "intake_item.created":
        from plane.db.models import StateGroup

        # An intake item is a work item sitting in a triage state (the intake
        # tool's own definition), so this counts arrivals, not everything made.
        intake = Issue.objects.filter(created_at__gte=start, created_at__lte=end, state__group=StateGroup.TRIAGE.value)
        if project is not None:
            intake = intake.filter(project=project)
        return intake.count()

    if event in ("cycle.started", "cycle.ended"):
        cycles = Cycle.objects.filter(deleted_at__isnull=True)
        if project is not None:
            cycles = cycles.filter(project=project)
        # Cycle dates are timestamps, so the window is filtered as one.
        field = "start_date" if event == "cycle.started" else "end_date"
        return cycles.filter(**{f"{field}__gte": start, f"{field}__lte": end}).count()

    return None


def event_dry_run(events, timezone_name: str = "UTC", *, project=None, filters=None, event_labels=None) -> dict:
    """The preview for an event rule, counted from the events that happened.

    ``events`` is the rule's list; the count is the *sum* over them because the
    trigger fires once per matching event, so three subscribed events on one
    work item is three starts. ``event_labels`` maps an event to its plain words
    (``copilot_trigger_text.EVENT_LABELS``) so the sentence reads naturally.
    """
    from plane.utils.copilot_trigger_text import describe_event

    labels = event_labels or {}
    filters = filters if isinstance(filters, dict) else {}
    start, end, _, _ = _window(timezone_name)
    total = 0
    known = True
    per_event = []
    for event in events or []:
        count = _event_count(event, start, end, project, filters)
        if count is None:
            known = False
            continue
        total += count
        per_event.append({"event": event, "label": labels.get(event, describe_event(event)), "count": count})

    window_label = f"in the last {LOOKBACK_DAYS} days"
    if not known:
        # One unknown event makes the total a floor, not a forecast. Say so.
        summary = (
            f"This would have fired at least {total} times {window_label}; the preview cannot count "
            "every trigger it listens for."
        )
    else:
        when = " and ".join(labels.get(event, describe_event(event)) for event in (events or [])) or "its trigger"
        summary = _line(total, when, window_label, _region(project, filters))
    return {
        "source": "event",
        "count": total,
        "known": known,
        "window_days": LOOKBACK_DAYS,
        "per_event": per_event,
        "summary": summary,
    }


def dry_run(trigger_type: str, trigger_config, *, project=None) -> dict:
    """The dry-run preview for a rule described only by its trigger.

    Takes the *unvalidated* shape the tool receives, so a proposal that has not
    been saved yet can still show "this would have fired 4 times last week". A
    trigger this module cannot read returns ``known: False`` with a sentence
    that asks the reader to check it, never a fabricated zero.
    """
    config = trigger_config if isinstance(trigger_config, dict) else {}
    filters = config.get("filters") if isinstance(config.get("filters"), dict) else {}
    timezone_name = config.get("timezone") or "UTC"
    if trigger_type == "schedule":
        cron = config.get("cron")
        if not isinstance(cron, str):
            return {
                "source": "schedule",
                "count": 0,
                "known": False,
                "summary": "This schedule is missing; check it before switching the agent on.",
            }
        return schedule_dry_run(cron, timezone_name, project=project, filters=filters)
    events = config.get("events")
    if not isinstance(events, list) or not events:
        return {
            "source": "event",
            "count": 0,
            "known": False,
            "summary": "This rule is missing its trigger; check it before switching the agent on.",
        }
    return event_dry_run(events, timezone_name, project=project, filters=filters)
