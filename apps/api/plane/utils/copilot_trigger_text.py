# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Proactive agents: plain-English trigger text for a rule card.

A card says *when* an agent runs in the owner's words — "Every Monday at
09:00" — instead of a cron expression. Only the common shapes are translated
(a daily time, a weekday, a monthly day); anything else falls back to the raw
expression, which is honest and still useful.
"""

from __future__ import annotations

DAY_NAMES = ("Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday")

# What each rule event means, in words a member who has never seen the API
# would use.
EVENT_LABELS = {
    "work_item.created": "a work item is created",
    "work_item.updated": "a work item is updated",
    "work_item.state_changed": "a work item changes state",
    "work_item.assigned": "a work item is assigned",
    "work_item.comment_added": "someone comments on a work item",
    "intake_item.created": "a request arrives in intake",
    "cycle.started": "a cycle starts",
    "cycle.ended": "a cycle ends",
}


def describe_event(event: str) -> str:
    """One event type as a clause, e.g. "a work item is created"."""
    return EVENT_LABELS.get(event, str(event).replace("_", " ").replace(".", " "))


def _time_text(hour: int, minute: int) -> str:
    return f"{hour:02d}:{minute:02d}"


def describe_cron(cron, timezone_name: str = "UTC") -> str:
    """A cron string as a short sentence, or the expression itself.

    Handles "every day at HH:MM" (``M H * * *``), "every <weekday> at HH:MM"
    (``M H * * D``) and "on day N of the month at HH:MM" (``M H N * *``). Any
    other shape is returned unchanged so the card never claims more than it
    knows.
    """
    if not isinstance(cron, str):
        return "No schedule set"
    fields = cron.split()
    tz = f" ({timezone_name})" if timezone_name and timezone_name != "UTC" else " (UTC)"
    if len(fields) != 5:
        return cron

    minute, hour, dom, month, dow = fields
    if not (minute.isdigit() and hour.isdigit()):
        return cron
    if int(minute) > 59 or int(hour) > 23:
        return cron
    at = _time_text(int(hour), int(minute))

    if dom == "*" and month == "*" and dow == "*":
        return f"Every day at {at}{tz}"
    if dom == "*" and month == "*" and dow.isdigit() and int(dow) < 7:
        return f"Every {DAY_NAMES[int(dow)]} at {at}{tz}"
    if dom.isdigit() and month == "*" and dow == "*":
        return f"On day {int(dom)} of the month at {at}{tz}"
    return cron
