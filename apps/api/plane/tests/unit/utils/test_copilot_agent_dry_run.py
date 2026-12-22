# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The dry-run preview a rule proposal shows before anyone approves it.

The count answers "how often would this have fired last week" from the trigger
alone: a schedule is expanded from its cron expression, an event rule is counted
from the events that actually happened. These tests pin the arithmetic and the
honesty rules — an unreadable trigger says so instead of reporting zero.
"""

from datetime import date

import pytest

from plane.utils.copilot_agent_dry_run import (
    BUSY_THRESHOLD,
    LOOKBACK_DAYS,
    _cron_day_of_month,
    _cron_weekdays,
    count_cron_fires,
    dry_run,
    event_dry_run,
)

pytestmark = pytest.mark.unit


def test_cron_weekdays_understands_star_names_ranges_and_lists():
    assert _cron_weekdays("*") == set(range(7))
    assert _cron_weekdays("1") == {1}
    assert _cron_weekdays("mon") == {1}
    assert _cron_weekdays("1-5") == {1, 2, 3, 4, 5}
    assert _cron_weekdays("1,3") == {1, 3}
    # 7 is Sunday in cron, and 0 is too.
    assert _cron_weekdays("7") == {0}
    assert _cron_weekdays("0") == {0}
    # A range that wraps: friday..sunday (5, 6, 0).
    assert _cron_weekdays("fri-sun") == {5, 6, 0}


def test_cron_weekdays_rejects_what_it_does_not_understand():
    assert _cron_weekdays("nonsense") is None
    assert _cron_weekdays("") is None


def test_cron_day_of_month_expands_a_range_and_a_step():
    assert _cron_day_of_month("1") == {1}
    assert _cron_day_of_month("*") == set(range(1, 32))
    assert _cron_day_of_month("1-3") == {1, 2, 3}
    assert _cron_day_of_month("1-7/2") == {1, 3, 5, 7}


def test_every_monday_counts_only_mondays():
    # 2026-12-07 is a Monday; a full week of Mondays.
    start, end = date(2026, 12, 7), date(2026, 12, 13)
    assert count_cron_fires("0 9 * * 1", start, end) == 1
    # Two Mondays in a fourteen-day window.
    assert count_cron_fires("0 9 * * 1", date(2026, 12, 7), date(2026, 12, 20)) == 2


def test_every_day_counts_each_day_of_the_window():
    assert count_cron_fires("0 9 * * *", date(2026, 12, 1), date(2026, 12, 7)) == 7


def test_weekday_range_counts_the_work_days():
    # Mon 7th → Fri 11th is five work days.
    assert count_cron_fires("0 9 * * 1-5", date(2026, 12, 7), date(2026, 12, 11)) == 5


def test_a_bad_expression_is_not_counted():
    assert count_cron_fires("not a cron", date(2026, 12, 1), date(2026, 12, 7)) is None
    assert count_cron_fires("0 9 * * nonsense", date(2026, 12, 1), date(2026, 12, 7)) is None


def test_a_schedule_dry_run_reads_as_a_sentence():
    result = dry_run("schedule", {"cron": "0 9 * * 1", "timezone": "UTC"})
    assert result["source"] == "schedule"
    assert result["known"] is True
    assert result["window_days"] == LOOKBACK_DAYS
    assert "would have fired" in result["summary"] or "would not have fired" in result["summary"]
    assert "every project" in result["summary"]


def test_an_unreadable_schedule_says_so_instead_of_zero():
    result = dry_run("schedule", {"cron": "whenever"})
    assert result["known"] is False
    assert result["count"] == 0
    assert "not one the preview can count" in result["summary"]


def test_a_missing_schedule_says_so():
    result = dry_run("schedule", {})
    assert result["known"] is False
    assert "missing" in result["summary"]


def test_a_missing_event_list_says_so():
    result = dry_run("event", {})
    assert result["known"] is False
    assert "missing" in result["summary"]


def test_an_unknown_trigger_type_says_so():
    # Not the run loop's vocabulary; the preview must not pretend to know it.
    result = dry_run("whenever", {})
    assert result["known"] is False


@pytest.mark.django_db
def test_an_event_dry_run_counts_the_events_that_happened(workspace):
    # No projects ran anything in the window: an event rule that has never had
    # a chance to fire reports zero, honestly, with a known count.
    result = event_dry_run(["work_item.created"])
    assert result["source"] == "event"
    assert result["known"] is True
    assert result["count"] == 0
    assert "would not have fired" in result["summary"]


@pytest.mark.django_db
def test_an_event_rule_summing_several_events_lists_each(workspace):
    result = event_dry_run(["work_item.created", "cycle.started"])
    assert result["count"] == 0
    labels = {row["event"]: row["label"] for row in result["per_event"]}
    assert labels["work_item.created"] == "a work item is created"
    assert "would not have fired" in result["summary"]


@pytest.mark.django_db
def test_a_noisy_event_rule_is_called_out_as_busy(workspace):
    # The warning is about the count: a trigger that happened more than the
    # threshold in the window says so in the same sentence. Fifty-one work items
    # created "last week" cross it.
    from datetime import timedelta

    from django.utils import timezone

    from plane.db.models import Issue, Project

    project = Project.objects.create(name="Noisy", identifier="NOISY", workspace=workspace)
    for index in range(BUSY_THRESHOLD + 1):
        Issue.objects.create(project=project, workspace=workspace, name=f"Item {index}")

    result = event_dry_run(["work_item.created"])
    assert result["count"] >= BUSY_THRESHOLD + 1
    assert "very often" in result["summary"]
    # The window really is the recent past, not all time: an older item does not
    # change the count.
    old = Issue.objects.create(project=project, workspace=workspace, name="Ancient")
    Issue.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(days=LOOKBACK_DAYS + 1))
    assert event_dry_run(["work_item.created"])["count"] == result["count"]


def test_a_quiet_schedule_is_not_called_busy():
    quiet = dry_run("schedule", {"cron": "0 9 * * 1"})
    assert "very often" not in quiet["summary"]


@pytest.mark.django_db
def test_a_rule_scoped_to_a_project_names_it(workspace):
    from plane.db.models import Project

    project = Project.objects.create(name="Team page", identifier="TEAM", workspace=workspace)
    result = dry_run("schedule", {"cron": "0 9 * * 1"}, project=project)
    assert "Team page" in result["summary"]


@pytest.mark.django_db
def test_event_labels_come_from_the_shared_words():
    # The sentence reuses the plain words the rule card already shows, so chat
    # and the Agents screen never describe a trigger differently.
    from plane.utils.copilot_trigger_text import EVENT_LABELS

    result = dry_run("event", {"events": ["work_item.created"]})
    assert EVENT_LABELS["work_item.created"] in result["summary"]
