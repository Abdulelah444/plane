# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Proactive agents: what the shipped agents actually do when they run (card 49).

The catalogue (``copilot_builtin_agents``) says *which* built-ins exist and how
they are seeded into a rule. This module is what each one does when its run
fires. A run is suggest-only: nothing here ever writes a tip or a report. Each
built-in either

* **replaces what the model is shown** with a deterministic selection ("these 3
  items have not moved in 8 days"), so the model reasons over a short, exact
  list rather than paging through the workspace, and
* **adds deterministic pills to the suggestion inbox** — one per stale item,
  blocked item or cycle closing — so a digest, a nudge or a closing report is
  useful even when no model is reachable.

The *selection queries* are the deterministic part, and they are what the tests
prove with seeded data. They live on their own (:func:`select_stale_items`,
:func:`select_blocked_items`, :func:`select_cycle_closings`, :func:`select_overdue`,
:func:`collect_digest_data`) and never touch the model.

Which built-ins are *built in yet*:
:data:`IMPLEMENTED_KEYS` — digest, stale work, blocked items, cycle report, and
(card 50) intake triage and the duplicate guard. Those two live in
:mod:`plane.utils.copilot_agent_triage`; this module only routes to them, so the
similarity scoring has one home.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, time, timedelta
from typing import Iterable, Optional
from zoneinfo import ZoneInfo

from django.db.models import Max
from django.utils import timezone

from plane.db.models import IssueActivity, IssueRelation
from plane.utils.ai_summary import SYSTEM_PROMPT as DIGEST_SYSTEM_PROMPT
from plane.utils.ai_summary import call_model_text
from plane.utils.copilot_builtin_agents import (
    DEFAULT_STALE_DAYS,
    DIGEST_DELIVERY_KEY,
    DIGEST_TIME_KEY,
    MAX_STALE_DAYS,
    MIN_STALE_DAYS,
)
from plane.utils.exception_logger import log_exception

# The built-ins whose run behaviour this module owns. A key absent here is
# seeded by the catalogue but behaves like a plain rule (the model reads with its
# read tools and reports).
IMPLEMENTED_KEYS = frozenset(
    {"weekly_digest", "stale_work", "blocked_items", "cycle_report", "intake_triage", "duplicate_guard"}
)

# "Started" work that has not moved for ``DEFAULT_STALE_DAYS`` days is stale. A
# project may set its own (``Project.ai_settings["agents"]["stale_days"]``, via
# the project agent settings API); the default and its range live in
# :mod:`plane.utils.copilot_builtin_agents`, beside the rule's own preference,
# so the project setting and an individual rule read the same numbers.

# How many rows any one selection returns. A digest or a report is a skim, not
# an export: the model is told the total and the list is cut, never pasted at
# hundreds of rows.
MAX_SELECTED_ITEMS = 25

# How far a "closed" cycle's end may lie behind ``now`` before it is too old to
# report on (a first run must not email a pile of historical cycles).
CYCLE_REPORT_LOOKBACK_DAYS = 30

# The state groups a stale or blocked item must be in to be worth a nudge:
# work someone has picked up but not finished. Backlog/triage items are not
# "stale", they are simply not started.
ACTIVE_STATE_GROUPS = ("started",)

# The groups of an item that is still open. An item in another group is done
# (or abandoned) and never nagged about.
OPEN_STATE_GROUPS_EXCLUDE = ("completed", "cancelled")

# Upcoming-work horizon for the digest's "what needs you / what's overdue".
DIGEST_NEEDS_YOU_DAYS = 3

# Blocker state: a blocker that is itself blocked is "stuck" at any age; one
# that is merely old is stuck past this many days.
STUCK_BLOCKER_DAYS = 14


# ---------------------------------------------------------------------------
# Where a built-in's own settings live
# ---------------------------------------------------------------------------


def project_agents_settings(project) -> dict:
    """The project's agent settings (``Project.ai_settings["agents"]``)."""
    raw = (getattr(project, "ai_settings", None) or {}).get("agents")
    return raw if isinstance(raw, dict) else {}


def stale_days(project=None) -> int:
    """How many quiet days make an item stale here (project setting, default 7).

    A project may set its own threshold; anything missing or malformed falls
    back to :data:`DEFAULT_STALE_DAYS`, so a bad value never makes every item
    stale (a ``0``) or nothing ever stale.
    """
    raw = project_agents_settings(project).get("stale_days") if project is not None else None
    try:
        days = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_STALE_DAYS
    return days if MIN_STALE_DAYS <= days <= MAX_STALE_DAYS else DEFAULT_STALE_DAYS


def _rule_stale_days(rule) -> int:
    """The stale threshold a rule uses: its project's, or the default."""
    return stale_days(getattr(rule, "project", None))


# ---------------------------------------------------------------------------
# Selection: the deterministic part
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SelectedItem:
    """One work item a built-in points at, with the reason it was chosen."""

    id: str
    identifier: str
    title: str
    project_id: str
    project_identifier: str
    state: str
    state_group: str
    assignee: str
    target_date: str
    days_quiet: Optional[int] = None
    reason: str = ""
    # The first live assignee's id, so a pill can mention them. Blank when the
    # item has no owner (and a pill is then not proposed at all).
    assignee_id: str = ""

    def to_payload(self) -> dict:
        return {
            "id": self.id,
            "identifier": self.identifier,
            "title": self.title,
            "project_id": self.project_id,
            "project_identifier": self.project_identifier,
            "state": self.state,
            "state_group": self.state_group,
            "assignee": self.assignee,
            "assignee_id": self.assignee_id,
            "target_date": self.target_date,
            "days_quiet": self.days_quiet,
            "reason": self.reason,
        }


def _identifier(project_identifier: str, sequence_id) -> str:
    return f"{project_identifier}-{sequence_id}" if sequence_id is not None else ""


def _assignee_name(issue) -> str:
    """The first live assignee's display name, or empty (a selection needs one name).

    Reads the ``issue_assignee`` through rows so a removed assignee never names
    someone who no longer owns the work.
    """
    row = _first_assignee(issue)
    return (row.assignee.display_name or row.assignee.email or "") if row is not None else ""


def _assignee_id(issue) -> str:
    """The first live assignee's id, or empty (the same row ``_assignee_name`` reads)."""
    row = _first_assignee(issue)
    return str(row.assignee_id) if row is not None else ""


def _first_assignee(issue):
    """The first live ``IssueAssignee`` row, or ``None`` when nobody owns it."""
    for row in issue.issue_assignee.all():
        if getattr(row, "deleted_at", None) is not None or row.assignee is None:
            continue
        return row
    return None


def _days_quiet(moment, now: datetime) -> Optional[int]:
    if moment is None:
        return None
    return max(0, (now - moment).days)


def select_stale_items(
    issues, *, days: int = DEFAULT_STALE_DAYS, now: Optional[datetime] = None, limit: int = MAX_SELECTED_ITEMS
) -> tuple[list[SelectedItem], int]:
    """Started work that has not moved in ``days`` days.

    "Moved" is the item's last update *or* the last time anyone said anything on
    it (a comment or an activity row), whichever is later: an item someone is
    actively talking about is not rotting quietly. The returned total is the
    full count before ``limit`` cuts the list, so a caller can say "showing 25
    of 61".
    """
    now = now or timezone.now()
    cutoff = now - timedelta(days=days)
    # Materialise first: ``values("id")`` on the same queryset would replace its
    # result cache with id rows and every ``issue.state`` below would be ``None``.
    rows = list(issues)
    latest_activity = (
        IssueActivity.objects.filter(issue_id__in=[issue.id for issue in rows])
        .values("issue_id")
        .annotate(latest=Max("created_at"))
    )
    activity_map = {row["issue_id"]: row["latest"] for row in latest_activity}

    candidates = []
    for issue in rows:
        activity_at = activity_map.get(issue.id)
        moved_at = max(
            [moment for moment in (issue.updated_at, issue.completed_at, activity_at) if moment is not None],
            default=None,
        )
        if moved_at is None or moved_at > cutoff:
            continue
        quiet = _days_quiet(moved_at, now)
        owner = _first_assignee(issue)
        candidates.append(
            SelectedItem(
                id=str(issue.id),
                identifier=_identifier(issue.project.identifier, issue.sequence_id),
                title=issue.name,
                project_id=str(issue.project_id),
                project_identifier=issue.project.identifier,
                state=issue.state.name if issue.state_id else "",
                state_group=issue.state.group if issue.state_id else "",
                assignee=_assignee_name(issue),
                assignee_id=str(owner.assignee_id) if owner is not None else "",
                target_date=issue.target_date.isoformat() if issue.target_date else "",
                days_quiet=quiet,
                reason=f"In started work with no update or comment for {quiet} days (threshold {days}).",
            )
        )
    candidates.sort(key=lambda item: (-(item.days_quiet or 0), item.identifier))
    return candidates[:limit], len(candidates)


def select_overdue(
    issues, *, now: Optional[datetime] = None, limit: int = MAX_SELECTED_ITEMS
) -> tuple[list[SelectedItem], int]:
    """Open work whose target date has already passed."""
    now = now or timezone.now()
    today = now.date()
    overdue = [issue for issue in issues if issue.target_date and issue.target_date < today]
    overdue.sort(key=lambda issue: issue.target_date)
    items = [
        SelectedItem(
            id=str(issue.id),
            identifier=_identifier(issue.project.identifier, issue.sequence_id),
            title=issue.name,
            project_id=str(issue.project_id),
            project_identifier=issue.project.identifier,
            state=issue.state.name if issue.state_id else "",
            state_group=issue.state.group if issue.state_id else "",
            assignee=_assignee_name(issue),
            target_date=issue.target_date.isoformat(),
            days_quiet=(today - issue.target_date).days,
            reason=f"Overdue by {(today - issue.target_date).days} day(s).",
        )
        for issue in overdue
    ]
    return items[:limit], len(items)


def select_blocked_items(
    issues,
    *,
    now: Optional[datetime] = None,
    stuck_after_days: int = STUCK_BLOCKER_DAYS,
    limit: int = MAX_SELECTED_ITEMS,
) -> tuple[list[SelectedItem], int]:
    """Work blocked by an item that is itself overdue or stuck.

    An item is *blocked by* ``blocked_by`` relations (``IssueRelation`` with
    ``relation_type="blocked_by"`` request). A blocker is reported when it is

    * **overdue** — its own target date has passed, or
    * **stuck** — it is still open but has not moved in ``stuck_after_days``, or
      is itself blocked by another open item.

    The blocked item (the one to act on) is what the list names; the blocker
    and the reason travel with it, because "X is late, so Y cannot start" is
    the sentence a reader needs.
    """
    now = now or timezone.now()
    today = now.date()
    stuck_cutoff = now - timedelta(days=stuck_after_days)

    # Materialise the candidates first: a ``values_list`` on the same queryset
    # would overwrite its result cache with id rows, and every ``issue.state``
    # below would then be ``None`` (which reads as "finished" and hides it).
    candidates = list(issues)
    blocked_ids = [issue.id for issue in candidates]
    relations = (
        IssueRelation.objects.filter(issue_id__in=blocked_ids, relation_type="blocked_by", deleted_at__isnull=True)
        .exclude(related_issue__isnull=True)
        .values_list("issue_id", "related_issue_id")
    )
    blockers_by_issue: dict[str, list[str]] = {}
    for issue_id, blocker_id in relations:
        blockers_by_issue.setdefault(str(issue_id), []).append(str(blocker_id))
    if not blockers_by_issue:
        return [], 0

    blocker_ids = {blocker for blocker in blockers_by_issue.values() for blocker in blocker}
    # "Itself blocked" means blocked by something still *open*: a blocker whose
    # own blocker is finished (or a removed relation) is not stuck, it is on.
    # Strings, not UUIDs: ``blockers_by_issue`` keys and the ``blocker_id`` the
    # loop compares are strings, and a UUID never equals the string form of it.
    blocked_by_open = {
        str(issue_id)
        for issue_id in IssueRelation.objects.filter(
            issue_id__in=blocker_ids,
            relation_type="blocked_by",
            deleted_at__isnull=True,
            related_issue__deleted_at__isnull=True,
        )
        .exclude(related_issue__state__group__in=OPEN_STATE_GROUPS_EXCLUDE)
        .values_list("issue_id", flat=True)
    }
    blockers = {
        str(issue.id): issue
        for issue in issues.model.objects.filter(id__in=blocker_ids)
        .select_related("project", "state")
        .prefetch_related("issue_assignee__assignee")
    }

    rows: list[SelectedItem] = []
    for issue in candidates:
        blocking = blockers_by_issue.get(str(issue.id))
        if not blocking:
            continue
        reasons: list[str] = []
        for blocker_id in sorted(blocking):
            blocker = blockers.get(blocker_id)
            if blocker is None:
                continue
            # A blocker in a done group (or archived) does not hold anything back.
            if blocker.archived_at is not None or (
                blocker.state_id and blocker.state.group in OPEN_STATE_GROUPS_EXCLUDE
            ):
                continue
            label = _identifier(blocker.project.identifier, blocker.sequence_id)
            if blocker.target_date and blocker.target_date < today:
                reasons.append(f"blocked by {label}, which is {(today - blocker.target_date).days} day(s) overdue")
            elif blocker_id in blocked_by_open:
                reasons.append(f"blocked by {label}, which is itself blocked")
            elif blocker.updated_at is not None and blocker.updated_at < stuck_cutoff:
                reasons.append(
                    f"blocked by {label}, which has not moved in {_days_quiet(blocker.updated_at, now)} days"
                )
        if not reasons:
            continue
        rows.append(
            SelectedItem(
                id=str(issue.id),
                identifier=_identifier(issue.project.identifier, issue.sequence_id),
                title=issue.name,
                project_id=str(issue.project_id),
                project_identifier=issue.project.identifier,
                state=issue.state.name if issue.state_id else "",
                state_group=issue.state.group if issue.state_id else "",
                assignee=_assignee_name(issue),
                assignee_id=_assignee_id(issue),
                target_date=issue.target_date.isoformat() if issue.target_date else "",
                days_quiet=_days_quiet(issue.updated_at, now),
                reason="; ".join(reasons),
            )
        )
    rows.sort(key=lambda item: (item.target_date == "", item.target_date, item.identifier))
    return rows[:limit], len(rows)


# ---------------------------------------------------------------------------
# Cycles
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CycleClosing:
    """One cycle that has just ended, with its summary and transfer suggestion."""

    cycle_id: str
    project_id: str
    project_identifier: str
    name: str
    start_date: str
    end_date: str
    total: int
    done: int
    carried_over: int
    completed: list[str] = field(default_factory=list)
    unfinished: list[str] = field(default_factory=list)
    blockers: list[str] = field(default_factory=list)
    next_cycle_id: str = ""

    def to_payload(self) -> dict:
        return {
            "cycle_id": self.cycle_id,
            "project_id": self.project_id,
            "project_identifier": self.project_identifier,
            "name": self.name,
            "start_date": self.start_date,
            "end_date": self.end_date,
            "total": self.total,
            "done": self.done,
            "carried_over": self.carried_over,
            "completed": self.completed,
            "unfinished": self.unfinished,
            "blockers": self.blockers,
            "next_cycle_id": self.next_cycle_id,
        }

    @property
    def completion_percent(self) -> int:
        return round(100 * self.done / self.total) if self.total else 0

    @property
    def title(self) -> str:
        return f"{self.project_identifier} {self.name}"


def _cycle_issue_identifiers(cycle, *, only_unfinished: bool) -> tuple[list[str], int]:
    """``(labels, total)`` of the cycle's live work items (open ones if asked)."""

    queryset = _cycle_issues(cycle)
    if only_unfinished:
        queryset = queryset.exclude(state__group__in=OPEN_STATE_GROUPS_EXCLUDE).exclude(archived_at__isnull=False)
    total = queryset.count()
    labels = [_identifier(issue.project.identifier, issue.sequence_id) for issue in queryset.order_by("sequence_id")]
    return labels[:MAX_SELECTED_ITEMS], total


def _cycle_issues(cycle):
    """The live work items attached to ``cycle`` (never a removed membership)."""
    from plane.db.models import Issue

    return Issue.issue_objects.filter(
        issue_cycle__cycle_id=cycle.id, issue_cycle__deleted_at__isnull=True
    ).select_related("project", "state")


def _next_cycle_for(cycle):
    """The project's cycle that starts after ``cycle`` ends, if there is one."""
    from plane.db.models import Cycle

    return (
        Cycle.objects.filter(project=cycle.project, workspace=cycle.workspace, deleted_at__isnull=True)
        .filter(start_date__gte=cycle.end_date)
        .order_by("start_date")
        .first()
        if cycle.end_date
        else None
    )


def cycle_closing(cycle) -> CycleClosing:
    """The closing summary of one ended cycle (counts and identifiers)."""
    base = _cycle_issues(cycle)
    total = base.count()
    done = base.filter(state__group="completed").count()
    # "Done" lists what shipped; "unfinished" what carries over. They partition
    # the cycle, so a raw identifier never appears under both.
    completed = [
        _identifier(issue.project.identifier, issue.sequence_id)
        for issue in base.filter(state__group="completed").order_by("sequence_id")[:MAX_SELECTED_ITEMS]
    ]
    unfinished, unfinished_total = _cycle_issue_identifiers(cycle, only_unfinished=True)
    # Carrying over is "open work", whether or not the first ``limit`` labels show it.
    carried_over = unfinished_total
    blocker_qs = base.filter(
        issue_relation__relation_type="blocked_by",
        issue_relation__deleted_at__isnull=True,
        issue_relation__related_issue__state__group__in=("started", "unstarted", "backlog"),
    ).distinct()
    blockers = [
        _identifier(issue.project.identifier, issue.sequence_id) for issue in blocker_qs.order_by("sequence_id")
    ][:MAX_SELECTED_ITEMS]
    nxt = _next_cycle_for(cycle)
    return CycleClosing(
        cycle_id=str(cycle.id),
        project_id=str(cycle.project_id),
        project_identifier=cycle.project.identifier,
        name=cycle.name,
        start_date=cycle.start_date.isoformat() if cycle.start_date else "",
        end_date=cycle.end_date.isoformat() if cycle.end_date else "",
        total=total,
        done=done,
        carried_over=carried_over,
        completed=completed,
        unfinished=unfinished,
        blockers=blockers,
        next_cycle_id=str(nxt.id) if nxt is not None else "",
    )


def select_cycle_closings(
    rules: Iterable, *, now: Optional[datetime] = None, lookback_days: int = CYCLE_REPORT_LOOKBACK_DAYS
) -> list[CycleClosing]:
    """The cycles that ended since each cycle-report rule last ran.

    ``rules`` is the batch of rules a tick is running. Each rule reports on its
    own project (or, workspace-wide, on every project its owner can read) and
    only on cycles that ended after ``last_checked_at`` — so a first run with no
    checkpoint looks back ``lookback_days`` and later runs never repeat a cycle.
    Cycle REPORT rules are the only thing that reads ``last_checked_at``.
    """
    from plane.db.models import Cycle

    now = now or timezone.now()
    closings: list[CycleClosing] = []
    seen: set[str] = set()
    lookback_start = now - timedelta(days=lookback_days)
    for rule in rules:
        if getattr(rule, "builtin_key", "") != "cycle_report" or rule.project_id is None:
            continue
        # The checkpoint is the last run's time; a first run (no checkpoint)
        # looks back a month rather than mailing every cycle ever closed.
        since = getattr(rule, "last_checked_at", None) or lookback_start
        cycles = (
            Cycle.objects.filter(
                project_id=rule.project_id,
                deleted_at__isnull=True,
                end_date__isnull=False,
                end_date__gt=max(since, lookback_start),
                end_date__lte=now,
            )
            .select_related("project")
            .order_by("end_date")
        )
        for cycle in cycles:
            if str(cycle.id) in seen:
                continue
            seen.add(str(cycle.id))
            closings.append(cycle_closing(cycle))
    return closings


def next_cycle_choices(workspace, project=None, *, now: Optional[datetime] = None) -> list[dict]:
    """The cycles a reader could move unfinished work into, newest start first."""
    from plane.db.models import Cycle

    now = now or timezone.now()
    queryset = Cycle.objects.filter(workspace=workspace, deleted_at__isnull=True, end_date__gte=now)
    if project is not None:
        queryset = queryset.filter(project=project)
    return [
        {
            "cycle_id": str(cycle.id),
            "project_id": str(cycle.project_id),
            "name": cycle.name,
            "start_date": cycle.start_date.isoformat() if cycle.start_date else "",
            "end_date": cycle.end_date.isoformat() if cycle.end_date else "",
        }
        for cycle in queryset.select_related("project").order_by("start_date")[:MAX_SELECTED_ITEMS]
    ]


# ---------------------------------------------------------------------------
# The digest
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DigestData:
    """What a person's digest says: changed, needs you, overdue."""

    since: str
    until: str
    changed: list[dict] = field(default_factory=list)
    needs_you: list[dict] = field(default_factory=list)
    overdue: list[dict] = field(default_factory=list)
    stale: list[dict] = field(default_factory=list)
    # Counts before the list caps, so the digest can say "showing 10 of 41".
    changed_total: int = 0
    needs_you_total: int = 0

    @property
    def has_data(self) -> bool:
        return bool(self.changed or self.needs_you or self.overdue or self.stale)

    def to_payload(self) -> dict:
        return {
            "since": self.since,
            "until": self.until,
            "changed": self.changed,
            "needs_you": self.needs_you,
            "overdue": self.overdue,
            "stale": self.stale,
            "changed_total": self.changed_total,
            "needs_you_total": self.needs_you_total,
        }


def _visible_open_issues(user, workspace):
    """The open work items ``user`` can see, scoped to the workspace.

    Uses the same visibility check the home endpoints use (``_visible_issues_q``)
    so a digest never names an item its reader cannot open.
    """
    from plane.app.views.workspace.user import _visible_issues_q
    from plane.db.models import Issue

    return (
        Issue.issue_objects.filter(_visible_issues_q(user), workspace=workspace)
        .exclude(state__group__in=OPEN_STATE_GROUPS_EXCLUDE)
        .exclude(archived_at__isnull=False)
    )


def collect_digest_data(user, workspace, *, now: Optional[datetime] = None, days: int = 7, project=None) -> DigestData:
    """Gather a person's digest: what changed, what needs them, what is overdue.

    "Changed" is the workspace activity they can see inside the window (who did
    what to which item, capped). "Needs you" is their own open work with a target
    date inside the next few days or already past; "overdue" is the past part on
    its own, because that is the part that needs an apology. "Stale" reuses the
    stale-work selection for the person's own items, so the digest and the stale
    nudge never disagree.
    """
    now = now or timezone.now()
    since = now - timedelta(days=days)
    issues = _visible_open_issues(user, workspace)
    if project is not None:
        issues = issues.filter(project=project)

    assigned = issues.filter(assignees__id=user.id, issue_assignee__deleted_at__isnull=True).distinct()
    overdue_items, _ = select_overdue(assigned, now=now, limit=10)
    stale_items, _ = select_stale_items(
        assigned.filter(state__group__in=ACTIVE_STATE_GROUPS)
        .select_related("project", "state")
        .prefetch_related("issue_assignee__assignee"),
        days=stale_days(project),
        now=now,
        limit=10,
    )
    today = now.date()
    horizon = today + timedelta(days=DIGEST_NEEDS_YOU_DAYS)
    needs_you = issues.filter(
        assignees__id=user.id,
        issue_assignee__deleted_at__isnull=True,
        target_date__isnull=False,
        target_date__lte=horizon,
    ).distinct()
    needs_you_rows, needs_you_total = _needs_you_rows(needs_you, today=today)

    changed_rows, changed_total = _changed_rows(workspace, since=since, now=now, project=project)

    return DigestData(
        since=since.isoformat(),
        until=now.isoformat(),
        changed=changed_rows,
        needs_you=needs_you_rows,
        overdue=[item.to_payload() for item in overdue_items],
        stale=[item.to_payload() for item in stale_items],
        changed_total=changed_total,
        needs_you_total=needs_you_total,
    )


def _needs_you_rows(issues, *, today) -> tuple[list[dict], int]:
    rows = []
    shown = issues.select_related("project", "state").prefetch_related("issue_assignee__assignee")
    for issue in shown[:MAX_SELECTED_ITEMS]:
        if issue.target_date < today:
            why = f"Overdue by {(today - issue.target_date).days} day(s)"
        else:
            why = f"Due in {(issue.target_date - today).days} day(s)"
        rows.append(
            {
                "identifier": _identifier(issue.project.identifier, issue.sequence_id),
                "title": issue.name,
                "project_id": str(issue.project_id),
                "state": issue.state.name if issue.state_id else "",
                "target_date": issue.target_date.isoformat(),
                "why": why,
            }
        )
    return rows, issues.count()


def _changed_rows(workspace, *, since: datetime, now: datetime, project=None) -> tuple[list[dict], int]:
    """Activity inside the window, grouped by actor and field, capped."""
    from django.db.models import Count

    queryset = IssueActivity.objects.filter(
        workspace=workspace,
        created_at__gte=since,
        created_at__lte=now,
        issue__deleted_at__isnull=True,
    )
    if project is not None:
        queryset = queryset.filter(project=project)
    rows = [
        {
            "actor": row["actor__display_name"] or row["actor__email"] or "Someone",
            "field": row["field"] or "work_item",
            "count": row["count"],
        }
        for row in (
            queryset.values("actor__display_name", "actor__email", "field")
            .annotate(count=Count("id"))
            .order_by("-count")[:MAX_SELECTED_ITEMS]
        )
    ]
    return rows, queryset.count()


DIGEST_SYSTEM_PROMPT_FULL = (
    DIGEST_SYSTEM_PROMPT + "\n- You are writing a scheduled digest. Lead with what needs the reader's attention: "
    "overdue work, then what is due soon, then what changed. Name each item by identifier. "
    "Keep it to a few short bullets."
)


def render_digest_prompt(data: DigestData) -> str:
    """The user message for a digest: the data bundle, fenced as data."""
    lines = ["<digest>"]
    lines.append(f"Window: {data.since} to {data.until}")
    if data.needs_you:
        lines.append("Needs you:")
        for row in data.needs_you:
            lines.append(f"- {row['identifier']} {row['title']} - {row['why']}")
    if data.overdue:
        lines.append("Overdue:")
        for row in data.overdue:
            lines.append(f"- {row['identifier']} {row['title']} - {row['target_date']}")
    if data.changed:
        lines.append(f"What changed ({data.changed_total} update(s)):")
        for row in data.changed:
            lines.append(f"- {row['actor']}: {row['count']} {row['field']} update(s)")
    if data.stale:
        lines.append("Not moving:")
        for row in data.stale:
            lines.append(f"- {row['identifier']} {row['title']} - {row['days_quiet']} days quiet")
    lines.append("</digest>")
    lines.append("")
    lines.append("Write this person's digest now: what needs them, what is overdue, what changed.")
    return "\n".join(lines)


def compose_digest(provider, data: DigestData, *, now: Optional[datetime] = None) -> str:
    """The digest report. Empty data never reaches the model.

    Without a model (an unreachable provider) the caller falls back to
    :func:`digest_text`, so a digest is still delivered.
    """
    if not data.has_data:
        return ""
    return call_model_text(provider, DIGEST_SYSTEM_PROMPT_FULL, render_digest_prompt(data), max_chars=8000)


def digest_text(data: DigestData, *, heading: str = "Your digest") -> str:
    """A plain-text digest, rendered without a model (the deterministic fallback)."""
    lines = [heading]
    if not data.has_data:
        lines.append("Nothing needs you and nothing changed. Enjoy the quiet.")
        return "\n".join(lines)
    if data.overdue:
        lines.append(f"\nOverdue ({len(data.overdue)}):")
        lines.extend(f"- {row['identifier']} {row['title']} (due {row['target_date']})" for row in data.overdue)
    upcoming = [row for row in data.needs_you if row.get("target_date", "") >= data.until[:10]]
    if upcoming:
        lines.append("\nDue soon:")
        lines.extend(f"- {row['identifier']} {row['title']} - {row['why']}" for row in upcoming)
    if data.changed:
        lines.append("\nWhat changed:")
        lines.extend(f"- {row['actor']}: {row['count']} {row['field']} update(s)" for row in data.changed[-5:])
    if data.stale:
        lines.append("\nNot moving:")
        lines.extend(f"- {row['identifier']} {row['title']} ({row['days_quiet']} days)" for row in data.stale)
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Delivery timing (the digest's own time of day)
# ---------------------------------------------------------------------------


def rule_digest_days(rule) -> int:
    """``1`` for a daily built-in, ``7`` for the shipped weekly one."""
    config = rule.trigger_config if isinstance(rule.trigger_config, dict) else {}
    return 1 if config.get("digest") == "daily" else 7


def parse_digest_time(raw) -> Optional[time]:
    """``"07:30"`` as a ``time``, or ``None`` when it is not a whole time of day."""
    if not isinstance(raw, str):
        return None
    try:
        hour, minute = (int(part) for part in raw.strip().split(":", 1))
    except (TypeError, ValueError):
        return None
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return time(hour, minute)


def next_digest_time(rule) -> Optional[datetime]:
    """When the owner's digest is due for ``rule``'s next scheduled run.

    A person can set a digest time (``UserCopilotSettings.digest_time``, ``HH:MM``
    in the rule's own timezone). When they have not, the rule's own schedule is
    the answer. When they have, the report waits until that time on the same
    local day the schedule lands, which is how "my digest at 07:30" beats "the
    cron runs at 09:00 UTC". A day that has already passed its chosen time
    is due now rather than never.
    """
    nxt = rule.next_run_at
    if nxt is None:
        return None
    from plane.utils.copilot_agent_rules import user_copilot_settings

    row = user_copilot_settings(rule.owner) if rule.owner_id else None
    chosen = parse_digest_time(getattr(row, DIGEST_TIME_KEY, "") if row is not None else "")
    if chosen is None:
        return nxt
    config = rule.trigger_config if isinstance(rule.trigger_config, dict) else {}
    try:
        tz = ZoneInfo(config.get("timezone") or "UTC")
    except Exception:  # noqa: BLE001 - a bad stored name falls back to UTC
        tz = ZoneInfo("UTC")
    local = nxt.astimezone(tz)
    return datetime.combine(local.date(), chosen, tzinfo=tz)


def digest_delivery(user) -> str:
    """Where a person wants their digest: ``inbox``, ``notification`` or ``email``."""
    from plane.utils.copilot_agent_rules import user_copilot_settings

    row = user_copilot_settings(user)
    delivery = (getattr(row, DIGEST_DELIVERY_KEY, "") or "").strip() if row is not None else ""
    return delivery or "inbox"


def is_digest(rule) -> bool:
    """Whether ``rule`` is the shipped digest (its delivery is the owner's own choice)."""
    return getattr(rule, "builtin_key", "") == "weekly_digest"


def effective_delivery(rule) -> str:
    """Where a finished run of ``rule`` should be delivered.

    A rule carries its own ``delivery``, with one exception: a *personal* digest
    follows the person's own choice in "My agents" (``digest_delivery``), so
    "send my digest by email" works without editing the rule. Everything else
    — and a workspace-shared digest, whose readers are decided by the approval
    policy, not by one person's preference — keeps the rule's setting.
    """
    from plane.db.models import CopilotAgentRule

    if is_digest(rule) and rule.kind == CopilotAgentRule.KIND_PERSONAL and rule.owner_id:
        return digest_delivery(rule.owner)
    return rule.delivery or "inbox"


def digest_greeting(rule) -> str:
    """The heading a digest is delivered under ("Weekly digest · Ada")."""
    name = getattr(rule, "name", "") or "Digest"
    owner = getattr(rule, "owner", None)
    who = (getattr(owner, "display_name", "") or getattr(owner, "email", "") or "").strip()
    return f"{name} · {who}" if who else name


# ---------------------------------------------------------------------------
# Per-built-in selection (what a run is shown)
# ---------------------------------------------------------------------------


def _rule_issues(rule):
    """The open, live work items a rule can act on (its project, or the workspace)."""
    from plane.db.models import Issue

    queryset = Issue.issue_objects.filter(workspace=rule.workspace).exclude(state__group__in=OPEN_STATE_GROUPS_EXCLUDE)
    if rule.project_id is not None:
        queryset = queryset.filter(project_id=rule.project_id)
    return queryset.select_related("project", "state").prefetch_related("issue_assignee__assignee")


def stale_run_data(rule, *, now: Optional[datetime] = None) -> dict:
    issues = _rule_issues(rule).filter(state__group__in=ACTIVE_STATE_GROUPS)
    items, total = select_stale_items(issues, days=_rule_stale_days(rule), now=now)
    return {
        "kind": "stale_work",
        "threshold_days": _rule_stale_days(rule),
        "total": total,
        "items": [item.to_payload() for item in items],
        "summary": (
            f"{total} started item(s) have not moved in {_rule_stale_days(rule)} days."
            if total
            else f"Nothing has gone stale: no started item is older than {_rule_stale_days(rule)} days."
        ),
    }


def blocked_run_data(rule, *, now: Optional[datetime] = None) -> dict:
    items, total = select_blocked_items(_rule_issues(rule), now=now)
    return {
        "kind": "blocked_items",
        "total": total,
        "items": [item.to_payload() for item in items],
        "summary": (
            f"{total} work item(s) are blocked by a late or stuck item."
            if total
            else "Nothing is blocked by a late or stuck item."
        ),
    }


def digest_run_data(rule, *, now: Optional[datetime] = None) -> dict:
    data = collect_digest_data(
        rule.owner,
        rule.workspace,
        now=now,
        days=rule_digest_days(rule),
        project=rule.project,
    )
    return {"kind": "weekly_digest", "days": rule_digest_days(rule), **data.to_payload()}


def cycle_report_run_data(rule, *, now: Optional[datetime] = None) -> dict:
    closings = select_cycle_closings([rule], now=now)
    return {
        "kind": "cycle_report",
        "total": len(closings),
        "cycles": [closing.to_payload() for closing in closings],
        "summary": (
            f"{len(closings)} cycle(s) ended since this agent last ran."
            if closings
            else "No cycle has ended since this agent last ran."
        ),
    }


# The selectors that need the triggering event (they look at one item), keyed
# separately so a plain-rule call can still pass no event through.
_EVENT_SELECTORS = frozenset({"intake_triage", "duplicate_guard"})

_SELECTORS = {
    "stale_work": stale_run_data,
    "blocked_items": blocked_run_data,
    "weekly_digest": digest_run_data,
    "cycle_report": cycle_report_run_data,
}


def run_selection(rule, *, now: Optional[datetime] = None, event=None) -> Optional[dict]:
    """The selection a run of ``rule`` should be shown, or ``None``.

    ``None`` means "not a built-in this module owns" or "the selector failed":
    the run then proceeds exactly as a plain rule (the model reads with its
    read tools). A failing selector is logged, never allowed to fail the run,
    because a broken query must not stop the agent from reporting what it can.

    ``event`` is the rule event that fired this run; the intake triage and the
    duplicate guard need it to know *which* item arrived, so a schedule run of
    either (they are event-only agents) has nothing to select.
    """
    key = getattr(rule, "builtin_key", "") or ""
    if key in _EVENT_SELECTORS:
        return _event_selection(key, rule, event, now=now)
    selector = _SELECTORS.get(key)
    if selector is None:
        return None
    try:
        return selector(rule, now=now)
    except Exception as exc:  # noqa: BLE001 - a selection is an optimisation, not a gate
        log_exception(exc)
        return None


def _event_selection(key: str, rule, event, *, now: Optional[datetime] = None) -> Optional[dict]:
    """Intake triage / duplicate guard: the item the event names, scored."""
    if event is None:
        return None
    from plane.utils import copilot_agent_triage as triage

    selector = (
        triage.triage_selection if key == "intake_triage" else triage.duplicate_guard_selection
    )
    try:
        return selector(rule, event, now=now)
    except Exception as exc:  # noqa: BLE001 - a broken selection must not fail the run
        log_exception(exc)
        return None


# ---------------------------------------------------------------------------
# Deterministic suggestions (pills in the inbox, answered without a model)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class BuiltinSuggestion:
    """One deterministic pill a built-in adds to the inbox: a tool and its args."""

    tool: str
    arguments: dict
    label: str


def _comment_arguments(item: dict, template: str) -> dict:
    """The arguments ``add_work_item_comment`` takes, for one selected item.

    The tool resolves its target from ``identifier`` (``LAU-12``) inside
    ``project_id``: a work item's UUID is not accepted, so a pill that passed
    ``work_item_id`` was refused with "Work item not found or access denied"
    every time it was approved. ``comment_html`` is HTML, so a title or a state
    name with an angle bracket in it is escaped, and the assignee is mentioned
    by their user id (the same ``<mention-component>`` shape the app writes).
    """
    assignee_id = item.get("assignee_id") or ""
    mention = (
        f'<mention-component entity_identifier="{_html_escape(assignee_id)}" entity_name="user"></mention-component> '
        if assignee_id
        else ""
    )
    body = template.format(
        state=_html_escape(item.get("state") or "started"),
        days=_html_escape(item.get("days_quiet")),
        reason=_html_escape(item.get("reason")),
    )
    return {
        "project_id": item["project_id"],
        "identifier": item["identifier"],
        "comment_html": f"<p>{mention}{_html_escape(body)}</p>",
    }


def deterministic_suggestions(
    rule, selection: Optional[dict], *, now: Optional[datetime] = None
) -> list[BuiltinSuggestion]:
    """The pills a built-in's selection justifies, without a model in the loop.

    * **Stale work** — one ``add_work_item_comment`` per stale item, asking the
      assignee whether it is still planned. Only when the rule may propose a
      comment (its ``allowed_tools``); otherwise it reports only.
    * **Blocked items** — one ``add_work_item_comment`` per blocked item naming
      its blocker.
    * **Cycle report** — a ``create_page`` with the report, and, when the
      project's next cycle exists, a ``transfer_unfinished_work`` of what is left.

    Nothing destructive is ever proposed; the caller still scrubs against the
    rule's allowed tools and the destructive tier.

    Intake triage and the duplicate guard (card 50) are answered by
    :mod:`plane.utils.copilot_agent_triage`, which owns their similarity scoring.
    """
    if not isinstance(selection, dict):
        return []
    if selection.get("kind") in ("intake_triage", "duplicate_guard"):
        from plane.utils.copilot_agent_triage import selection_pills

        return [
            BuiltinSuggestion(
                tool=pill["tool"],
                arguments=pill["arguments"],
                label=pill["label"],
            )
            for pill in selection_pills(rule, selection)
        ]
    allowed = set(rule.allowed_tools or [])
    kind = selection.get("kind")
    now = now or timezone.now()
    out: list[BuiltinSuggestion] = []

    if kind == "stale_work" and "add_work_item_comment" in allowed:
        for item in selection.get("items") or []:
            if not item.get("assignee"):
                # Nobody to nudge: a comment on an unowned item is noise.
                continue
            out.append(
                BuiltinSuggestion(
                    tool="add_work_item_comment",
                    arguments=_comment_arguments(
                        item,
                        "This has been in {state} without an update for {days} days. Is it still planned, "
                        "or should it move back to the backlog or to someone else?",
                    ),
                    label=f"Ask about {item['identifier']} ({item['days_quiet']} days quiet)",
                )
            )
    elif kind == "blocked_items" and "add_work_item_comment" in allowed:
        for item in selection.get("items") or []:
            if not item.get("assignee"):
                # Without an owner the comment also loses its @mention, so a
                # bare "heads up" on nobody's item is noise.
                continue
            out.append(
                BuiltinSuggestion(
                    tool="add_work_item_comment",
                    arguments=_comment_arguments(
                        item,
                        "Heads up: {reason}. Should this wait, or is there a way round it?",
                    ),
                    label=f"Flag blocker on {item['identifier']}",
                )
            )
    elif kind == "cycle_report":
        for closing in selection.get("cycles") or []:
            if "create_page" in allowed:
                out.append(
                    BuiltinSuggestion(
                        tool="create_page",
                        arguments={
                            "project_id": closing["project_id"],
                            "name": f"Cycle report: {closing['name']}",
                            "description_html": render_cycle_report_html(closing),
                        },
                        label=f"Save the {closing['name']} report as a page",
                    )
                )
            if "transfer_unfinished_work" in allowed and closing.get("next_cycle_id") and closing.get("carried_over"):
                out.append(
                    BuiltinSuggestion(
                        tool="transfer_unfinished_work",
                        arguments={
                            "project_id": closing["project_id"],
                            "cycle_id": closing["cycle_id"],
                            "new_cycle_id": closing["next_cycle_id"],
                        },
                        label=(
                            f"Move {closing['carried_over']} unfinished item(s) from "
                            f"{closing['name']} to the next cycle"
                        ),
                    )
                )
    elif kind == "weekly_digest":
        # A digest is useful without a model: the same sections the report
        # names, rendered deterministically. It is saved as a page when the
        # rule may write one, otherwise it is posted as a comment on the most
        # urgent item the digest names - the only place a report-only agent has
        # to put a report somebody will actually see.
        digest = digest_from_selection(selection, now=now)
        if "create_page" in allowed and digest.has_data:
            out.append(
                BuiltinSuggestion(
                    tool="create_page",
                    arguments={
                        "project_id": _digest_project_id(selection, rule),
                        "name": _digest_page_name(now),
                        "description_html": render_digest_html(digest),
                    },
                    label="Save your digest as a page",
                )
            )
        elif "add_work_item_comment" in allowed:
            target = (digest.overdue or digest.needs_you or [])[:1]
            if target and target[0].get("project_id"):
                out.append(
                    BuiltinSuggestion(
                        tool="add_work_item_comment",
                        arguments={
                            "project_id": target[0]["project_id"],
                            "identifier": target[0]["identifier"],
                            "comment_html": f"<p>{_html_escape(digest_text(digest))}</p>",
                        },
                        label=f"Post your digest on {target[0]['identifier']}",
                    )
                )
    return out


def digest_from_selection(selection: dict, *, now: Optional[datetime] = None) -> DigestData:
    """The ``DigestData`` a digest run's selection payload already holds.

    A run's selection is the digest bundle serialised (see
    :func:`digest_run_data`), so rebuilding it never re-queries: the pills and
    the prompt are guaranteed to describe the same rows.
    """
    return DigestData(
        since=str(selection.get("since") or ""),
        until=str(selection.get("until") or (now or timezone.now()).isoformat()),
        changed=list(selection.get("changed") or []),
        needs_you=list(selection.get("needs_you") or []),
        overdue=list(selection.get("overdue") or []),
        stale=list(selection.get("stale") or []),
        changed_total=int(selection.get("changed_total") or 0),
        needs_you_total=int(selection.get("needs_you_total") or 0),
    )


def _digest_project_id(selection: dict, rule) -> str:
    """Which project a digest page belongs to: the rule's own, or the first named item's."""
    if getattr(rule, "project_id", None):
        return str(rule.project_id)
    for bucket in ("overdue", "needs_you", "stale"):
        for row in selection.get(bucket) or []:
            if row.get("project_id"):
                return str(row["project_id"])
    return ""


def _digest_page_name(now: datetime) -> str:
    return f"Digest for the week of {now.date().isoformat()}"


def render_digest_html(data: DigestData) -> str:
    """The digest as sanitised HTML a page can store (the cycle report's rules)."""
    parts = ["<h3>Your digest</h3>"]
    if not data.has_data:
        parts.append("<p>Nothing needs you and nothing changed.</p>")
        return "".join(parts)
    if data.overdue:
        parts.append("<p><strong>Overdue</strong></p><ul>")
        parts.extend(
            f"<li>{_html_escape(row.get('identifier'))} {_html_escape(row.get('title'))} "
            f"(due {_html_escape(row.get('target_date'))})</li>"
            for row in data.overdue
        )
        parts.append("</ul>")
    if data.needs_you:
        parts.append("<p><strong>Due soon</strong></p><ul>")
        parts.extend(
            f"<li>{_html_escape(row.get('identifier'))} {_html_escape(row.get('title'))} - "
            f"{_html_escape(row.get('why'))}</li>"
            for row in data.needs_you
        )
        parts.append("</ul>")
    if data.stale:
        parts.append("<p><strong>Not moving</strong></p><ul>")
        parts.extend(
            f"<li>{_html_escape(row.get('identifier'))} {_html_escape(row.get('title'))} "
            f"({_html_escape(row.get('days_quiet'))} days)</li>"
            for row in data.stale
        )
        parts.append("</ul>")
    if data.changed:
        parts.append(f"<p><strong>What changed</strong> ({data.changed_total} update(s))</p><ul>")
        parts.extend(
            f"<li>{_html_escape(row.get('actor'))}: {_html_escape(row.get('count'))} "
            f"{_html_escape(row.get('field'))} update(s)</li>"
            for row in data.changed
        )
        parts.append("</ul>")
    return "".join(parts)


def _html_escape(value) -> str:
    import html as html_module

    return html_module.escape("" if value is None else str(value), quote=False)


def render_cycle_report_html(closing: dict) -> str:
    """The cycle report as sanitised HTML a page can store.

    Only the tags the content allowlist keeps (``p``, ``h3``, ``ul``, ``li``,
    ``strong``) and only escaped text, so a cycle name or an identifier can
    never inject markup into a saved page.
    """
    done = closing.get("done", 0)
    total = closing.get("total", 0)
    percent = round(100 * done / total) if total else 0
    parts = [
        f"<h3>Cycle report: {_html_escape(closing.get('name'))}</h3>",
        f"<p><strong>{done}</strong> of <strong>{total}</strong> planned item(s) done ({percent}%).</p>",
    ]
    unfinished = closing.get("unfinished") or []
    if closing.get("carried_over"):
        names = ", ".join(_html_escape(label) for label in unfinished)
        shown = f" ({names})" if names else ""
        parts.append(f"<p><strong>Carried over:</strong> {closing.get('carried_over')} open item(s){shown}.</p>")
    blockers = closing.get("blockers") or []
    if blockers:
        parts.append("<p><strong>Blockers:</strong></p>")
        parts.append("<ul>" + "".join(f"<li>{_html_escape(label)}</li>" for label in blockers) + "</ul>")
    completed = closing.get("completed") or []
    if completed:
        parts.append("<p><strong>Done:</strong></p>")
        parts.append("<ul>" + "".join(f"<li>{_html_escape(label)}</li>" for label in completed) + "</ul>")
    if not closing.get("next_cycle_id"):
        parts.append("<p>There is no next cycle yet, so unfinished work has nowhere to move.</p>")
    return "".join(parts)


def cycle_report_text(closing: dict) -> str:
    """The closing report as plain text (the notification's message)."""
    total = closing.get("total", 0)
    done = closing.get("done", 0)
    percent = round(100 * done / total) if total else 0
    lines = [
        f"{closing.get('name')} ended.",
        f"{done} of {total} planned item(s) done ({percent}%).",
    ]
    if closing.get("carried_over"):
        lines.append(f"{closing.get('carried_over')} item(s) carried over.")
    if closing.get("blockers"):
        lines.append("Blocked: " + ", ".join(closing.get("blockers") or []))
    if closing.get("next_cycle_id"):
        lines.append("Unfinished work can move into the next cycle (suggested, awaiting approval).")
    return "\n".join(lines)
