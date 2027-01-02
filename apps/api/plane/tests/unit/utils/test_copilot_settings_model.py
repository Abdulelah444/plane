# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The one settings model: surfaces, safety, search, budgets, project, personal.

Card 52 says every copilot feature has a switch at the right level, the
narrowest level wins, and no level can exceed the one above it. The agent
switches are covered in ``test_copilot_agent_settings``; these tests cover the
sections that live beside them on the same resolver:

* **Inline surfaces** — a surface is on only when the workspace allows it and
  the person kept it on. An admin's answer may be saved on the workspace or on
  the member's legacy column; either way the person can only narrow.
* **Safety** — the plan thresholds and the hard cap on items per change come
  from the workspace, and a garbage value falls back to the documented default
  rather than to zero.
* **Search by meaning** — off unless the workspace switched it on.
* **Budgets** — the workspace and per-member daily caps, plus the caller's own
  spend today.
* **Project** — a project admin can switch the copilot off for their project and
  leave it out of the index; both default on.
* **Personal** — diffs and memory default on for a new user.
"""

import pytest

from plane.db.models import CopilotUsage, Project, UserCopilotSettings
from plane.utils.copilot_agent_rules import effective_copilot_settings
from plane.utils.copilot_embedding import SEARCH_BY_MEANING_KEY
from plane.utils.copilot_plan import (
    DEFAULT_MAX_ITEMS_PER_CHANGE,
    DEFAULT_PLAN_THRESHOLD_CARDS,
    DEFAULT_PLAN_THRESHOLD_ITEMS,
)
from plane.utils.copilot_project_settings import (
    PROJECT_COPILOT_KEY,
    PROJECT_INDEX_KEY,
    project_copilot_enabled,
    project_indexed,
    store_project_copilot_enabled,
    store_project_indexed,
)
from plane.utils.copilot_surfaces import (
    COPILOT_SURFACES,
    SURFACES_KEY,
    effective_surface,
    effective_surfaces,
)
from plane.utils.copilot_usage import USER_TOKEN_BUDGET_KEY, WORKSPACE_TOKEN_BUDGET_KEY

pytestmark = pytest.mark.unit


def _two_users():
    """Two distinct members: the ``create_user`` fixture always returns one user."""
    from plane.tests.factories import UserFactory

    return UserFactory.create(), UserFactory.create()


def _project(workspace, **ai_settings):
    project = Project.objects.create(
        name=f"Project {Project.objects.count() + 1}",
        identifier=f"PX{Project.objects.count() + 1}",
        workspace=workspace,
    )
    if ai_settings:
        project.ai_settings = ai_settings
        project.save(update_fields=["ai_settings"])
    return project


def _row(user, **fields):
    row, _created = UserCopilotSettings.objects.get_or_create(user=user)
    for key, value in fields.items():
        setattr(row, key, value)
    row.save()
    return row


def _set_workspace(workspace, **settings):
    workspace.ai_settings = {**(workspace.ai_settings or {}), **settings}
    workspace.save(update_fields=["ai_settings"])


# ---------------------------------------------------------------------------
# Inline surfaces
# ---------------------------------------------------------------------------


class TestInlineSurfaces:
    def test_every_surface_is_on_for_a_person_who_never_saved(self, workspace, create_user):
        payload = effective_copilot_settings(create_user, workspace)

        assert set(payload["workspace"]["surfaces"]) == {surface for surface, _w, _p in COPILOT_SURFACES}
        assert all(entry["enabled"] for entry in payload["workspace"]["surfaces"].values())

    def test_every_surface_carries_a_plain_sentence(self, workspace, create_user):
        payload = effective_copilot_settings(create_user, workspace)

        for surface, entry in payload["workspace"]["surfaces"].items():
            assert entry["explanation"], surface
            # No jargon: the explanation is a sentence, not an identifier.
            assert "_" not in entry["explanation"], surface

    def test_a_person_turning_a_surface_off_narrows_only_themselves(self, workspace):
        mine, other = _two_users()
        _row(mine, comments_enabled=False)

        assert effective_copilot_settings(mine, workspace)["workspace"]["surfaces"]["comments"]["enabled"] is False
        assert effective_copilot_settings(other, workspace)["workspace"]["surfaces"]["comments"]["enabled"] is True

    def test_the_person_is_told_they_switched_it_off(self, workspace, create_user):
        _row(create_user, chat_slash_enabled=False)

        entry = effective_copilot_settings(create_user, workspace)["workspace"]["surfaces"]["chat_slash"]

        assert entry["blocked_by"] == "personal"
        assert entry["workspace_enabled"] is True

    def test_an_admin_saved_switch_closes_a_surface_for_everyone(self, workspace, create_user):
        _set_workspace(workspace, **{SURFACES_KEY: {"chat_slash": False}})

        entry = effective_copilot_settings(create_user, workspace)["workspace"]["surfaces"]["chat_slash"]

        assert entry["enabled"] is False
        assert entry["blocked_by"] == "workspace"

    def test_a_person_cannot_reopen_what_the_admin_closed(self, workspace, create_user):
        _set_workspace(workspace, **{SURFACES_KEY: {"comments": False}})
        _row(create_user, comments_enabled=True)

        assert effective_surface(UserCopilotSettings.objects.get(user=create_user), "comments", workspace) is False

    def test_a_person_cannot_open_what_the_legacy_admin_column_closed(self, workspace, create_user):
        # The column an admin used before the workspace key existed.
        _row(create_user, create_form_workspace_enabled=False, create_form_enabled=True)

        assert effective_surface(UserCopilotSettings.objects.get(user=create_user), "create_form") is False

    def test_the_workspace_key_wins_over_the_legacy_column(self, workspace, create_user):
        _set_workspace(workspace, **{SURFACES_KEY: {"comments": True}})
        row = _row(create_user, comments_workspace_enabled=False)

        assert effective_surface(row, "comments", workspace) is True

    def test_an_unknown_surface_key_in_the_workspace_is_ignored(self, workspace, create_user):
        _set_workspace(workspace, **{SURFACES_KEY: {"not_a_surface": False}})

        entry = effective_copilot_settings(create_user, workspace)["workspace"]["surfaces"]
        assert all(item["enabled"] for item in entry.values())

    def test_an_unknown_surface_name_raises(self):
        with pytest.raises(KeyError):
            effective_surfaces(None)["nope"]


# ---------------------------------------------------------------------------
# Safety rails
# ---------------------------------------------------------------------------


class TestSafety:
    def test_the_documented_defaults_are_reported(self, workspace, create_user):
        safety = effective_copilot_settings(create_user, workspace)["workspace"]["safety"]

        assert safety == {
            "plan_threshold_cards": DEFAULT_PLAN_THRESHOLD_CARDS,
            "plan_threshold_items": DEFAULT_PLAN_THRESHOLD_ITEMS,
            "max_items_per_change": DEFAULT_MAX_ITEMS_PER_CHANGE,
        }

    def test_an_admin_raised_cap_is_reported(self, workspace, create_user):
        _set_workspace(workspace, plan_threshold_cards=5, plan_threshold_items=50, max_items_per_change=1000)

        safety = effective_copilot_settings(create_user, workspace)["workspace"]["safety"]

        assert safety["plan_threshold_cards"] == 5
        assert safety["plan_threshold_items"] == 50
        assert safety["max_items_per_change"] == 1000

    @pytest.mark.parametrize("garbage", [0, -3, "lots", None, True])
    def test_a_garbage_cap_falls_back_instead_of_blocking_everything(self, workspace, create_user, garbage):
        # A cap of 0 would refuse every write, so garbage must mean "default".
        _set_workspace(workspace, max_items_per_change=garbage)

        safety = effective_copilot_settings(create_user, workspace)["workspace"]["safety"]

        assert safety["max_items_per_change"] == DEFAULT_MAX_ITEMS_PER_CHANGE


# ---------------------------------------------------------------------------
# Search by meaning
# ---------------------------------------------------------------------------


class TestSearchByMeaning:
    def test_off_unless_the_workspace_switches_it_on(self, workspace, create_user):
        assert effective_copilot_settings(create_user, workspace)["workspace"]["search_by_meaning"]["enabled"] is False

    def test_on_when_the_admin_switched_it_on(self, workspace, create_user):
        _set_workspace(workspace, **{SEARCH_BY_MEANING_KEY: True})

        assert effective_copilot_settings(create_user, workspace)["workspace"]["search_by_meaning"]["enabled"] is True


# ---------------------------------------------------------------------------
# Budgets and personal usage
# ---------------------------------------------------------------------------


class TestBudgets:
    def test_unset_budgets_are_unlimited(self, workspace, create_user):
        budgets = effective_copilot_settings(create_user, workspace)["workspace"]["budgets"]

        assert budgets == {"workspace_token_budget": None, "user_token_budget": None}

    def test_the_admin_caps_are_reported(self, workspace, create_user):
        _set_workspace(workspace, **{WORKSPACE_TOKEN_BUDGET_KEY: 50000, USER_TOKEN_BUDGET_KEY: 5000})

        budgets = effective_copilot_settings(create_user, workspace)["workspace"]["budgets"]

        assert budgets["workspace_token_budget"] == 50000
        assert budgets["user_token_budget"] == 5000

    def test_my_usage_today_counts_this_persons_tokens_only(self, workspace):
        me, other = _two_users()
        from django.utils import timezone

        CopilotUsage.objects.create(
            workspace=workspace, user=me, date=timezone.localdate(), prompt_tokens=100, completion_tokens=50, calls=2
        )
        CopilotUsage.objects.create(
            workspace=workspace, user=other, date=timezone.localdate(), prompt_tokens=900, completion_tokens=0
        )
        _set_workspace(workspace, **{USER_TOKEN_BUDGET_KEY: 5000})

        usage = effective_copilot_settings(me, workspace)["personal"]["usage_today"]

        assert usage["spent"] == 150
        assert usage["calls"] == 2
        assert usage["budget"] == 5000

    def test_my_usage_today_is_zero_with_no_spend(self, workspace, create_user):
        usage = effective_copilot_settings(create_user, workspace)["personal"]["usage_today"]

        assert usage["spent"] == 0
        assert usage["budget"] is None


# ---------------------------------------------------------------------------
# Project switches
# ---------------------------------------------------------------------------


class TestProjectSwitches:
    def test_a_project_is_on_and_indexed_by_default(self, workspace, create_user):
        project = _project(workspace)

        payload = effective_copilot_settings(create_user, workspace, project)["project"]

        assert payload["copilot_enabled"] is True
        assert payload["indexed"] is True

    def test_a_project_admin_can_switch_the_copilot_off_for_their_project(self, workspace, create_user):
        project = _project(workspace, **{PROJECT_COPILOT_KEY: {"enabled": False}})

        assert project_copilot_enabled(project) is False
        assert effective_copilot_settings(create_user, workspace, project)["project"]["copilot_enabled"] is False

    def test_a_project_can_be_left_out_of_the_index(self, workspace, create_user):
        project = _project(workspace, **{PROJECT_INDEX_KEY: {"enabled": False}})

        assert project_indexed(project) is False
        assert effective_copilot_settings(create_user, workspace, project)["project"]["indexed"] is False

    def test_a_bare_boolean_is_accepted(self, workspace):
        project = _project(workspace, **{PROJECT_COPILOT_KEY: False})

        assert project_copilot_enabled(project) is False

    def test_saving_one_project_switch_keeps_the_others(self, workspace):
        project = _project(workspace, sections=[{"title": "Keep me"}])

        store_project_copilot_enabled(project, False)
        project.refresh_from_db()

        assert project.ai_settings["sections"] == [{"title": "Keep me"}]
        assert project.ai_settings[PROJECT_COPILOT_KEY] == {"enabled": False}

        store_project_indexed(project, False)
        project.refresh_from_db()

        assert project.ai_settings[PROJECT_COPILOT_KEY] == {"enabled": False}
        assert project.ai_settings[PROJECT_INDEX_KEY] == {"enabled": False}

    def test_no_project_means_nothing_to_narrow(self, workspace, create_user):
        payload = effective_copilot_settings(create_user, workspace)["project"]

        assert payload["project_id"] is None
        assert payload["copilot_enabled"] is True


# ---------------------------------------------------------------------------
# Personal switches
# ---------------------------------------------------------------------------


class TestPersonalSwitches:
    def test_a_new_user_gets_diffs_and_memory_on(self, workspace, create_user):
        personal = effective_copilot_settings(create_user, workspace)["personal"]

        assert personal["always_show_diffs"] is True
        assert personal["memory_enabled"] is True

    def test_the_persons_own_choice_wins(self, workspace, create_user):
        _row(create_user, always_show_diffs=False, memory_enabled=False)

        personal = effective_copilot_settings(create_user, workspace)["personal"]

        assert personal["always_show_diffs"] is False
        assert personal["memory_enabled"] is False

    def test_the_personal_surface_switches_mirror_the_effective_rows(self, workspace, create_user):
        _row(create_user, sources_enabled=False)

        personal = effective_copilot_settings(create_user, workspace)["personal"]

        assert personal["surfaces"]["sources"] is False
        assert personal["surfaces"]["comments"] is True


# ---------------------------------------------------------------------------
# The whole payload
# ---------------------------------------------------------------------------


class TestShape:
    def test_every_section_is_present_for_a_member(self, workspace, create_user):
        payload = effective_copilot_settings(create_user, workspace, _project(workspace))

        for section in ("workspace", "project", "personal", "agents", "permissions"):
            assert section in payload, section
        for key in ("surfaces", "safety", "search_by_meaning", "budgets"):
            assert key in payload["workspace"], key
        for key in ("copilot_enabled", "indexed", "agents_enabled"):
            assert key in payload["project"], key
        for key in ("surfaces", "always_show_diffs", "memory_enabled", "usage_today"):
            assert key in payload["personal"], key

    def test_an_unknown_workspace_answers_conservatively(self, create_user):
        payload = effective_copilot_settings(create_user, None)

        assert payload["workspace"]["agents_enabled"] is False
        assert payload["project"]["copilot_enabled"] is False
        assert payload["personal"]["memory_enabled"] is False
