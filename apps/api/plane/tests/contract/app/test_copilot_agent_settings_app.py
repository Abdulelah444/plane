# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The agent settings API, level by level (card 52).

Every permission level is proved through the real routes:

* **Workspace admin** switches agents on/off (the kill switch), picks who may
  approve suggestions, decides whether members may create personal rules, and
  lists which built-ins the workspace offers.
* **Project admin** switches an agent off for one project and cannot reach
  another project's switches.
* **Member** reads what applies to them, adds a suggest-only agent for
  themselves, can be barred from creating rules, and can never change the
  workspace switches.
* **"Run now"** records a test that nobody has to approve, and refuses with a
  plain reason when the workspace switched agents off.
"""

import pytest
from django.urls import reverse
from rest_framework import status

from plane.db.models import (
    CopilotAgentRule,
    CopilotAgentRun,
    CopilotProposal,
    Project,
    ProjectMember,
    User,
    WorkspaceMember,
)
from plane.utils.copilot_agent_runner import AGENTS_ENABLED_KEY
from plane.utils.copilot_agent_rules import effective_copilot_settings
from plane.utils.copilot_builtin_agents import BUILTIN_AVAILABILITY_KEY, PROJECT_AGENTS_KEY
from plane.utils.copilot_agent_builtins import (
    DEFAULT_STALE_DAYS,
    MAX_STALE_DAYS,
    MIN_STALE_DAYS,
    stale_days,
)

PAYLOAD = {
    "name": "Weekly block report",
    "instruction": "Every Monday, list what is blocked and why.",
    "trigger_type": "schedule",
    "trigger_config": {"cron": "0 9 * * 1", "timezone": "UTC"},
    "allowed_tools": ["add_work_item_comment"],
    "kind": "personal",
}


def _member(workspace, role=15):
    from uuid import uuid4

    suffix = uuid4().hex[:8]
    member = User.objects.create(email=f"m-{suffix}@example.com", username=f"m{suffix}")
    WorkspaceMember.objects.create(workspace=workspace, member=member, role=role, is_active=True)
    return member


def _project(workspace, admins=()):
    project = Project.objects.create(
        name=f"Project {Project.objects.count() + 1}",
        identifier=f"PR{Project.objects.count() + 1}",
        workspace=workspace,
    )
    for admin in admins:
        ProjectMember.objects.create(workspace=workspace, project=project, member=admin, role=20, is_active=True)
    return project


def _rule(workspace, owner, **overrides):
    fields = {
        "name": "rule",
        "instruction": "do the thing",
        "trigger_type": CopilotAgentRule.TRIGGER_SCHEDULE,
        "trigger_config": {"cron": "0 9 * * 1", "timezone": "UTC"},
        "allowed_tools": [],
        "kind": CopilotAgentRule.KIND_PERSONAL,
        "owner": owner,
        "workspace": workspace,
    }
    fields.update(overrides)
    return CopilotAgentRule.objects.create(**fields)


def _add_provider(user):
    from plane.db.models import UserAIProvider
    from plane.license.utils.encryption import encrypt_data

    return UserAIProvider.objects.create(
        user=user,
        label="Member key",
        kind=UserAIProvider.KIND_OPENAI_COMPATIBLE,
        base_url="https://api.openai.com/v1",
        model="gpt-4o-mini",
        api_key_encrypted=encrypt_data("sk-test-member-0123456789"),
        is_default=True,
    )


_seen: dict = {}


def _fake_run(rule, *, events=None, trigger_payload=None, provider=None, now=None, actor=None):
    """Stand in for the real model loop: record who ran, propose a preview row."""
    from plane.utils.copilot_agent_runner import RunOutcome

    _seen["actor"] = actor
    run = CopilotAgentRun.objects.create(rule=rule, trigger_summary="run_now", status=CopilotAgentRun.STATUS_DONE)
    from datetime import timedelta

    from django.utils import timezone

    proposal = CopilotProposal.objects.create(
        workspace=rule.workspace,
        user=actor,
        tool="add_work_item_comment",
        arguments={"comment": "A preview"},
        status=CopilotProposal.STATUS_PENDING,
        source="rule",
        rule=rule,
        run=run,
        expires_at=timezone.now() + timedelta(hours=1),
    )
    return RunOutcome(run=run, status=CopilotAgentRun.STATUS_DONE, proposals=[str(proposal.id)], text="Reported.")


def _settings_url(slug):
    return reverse("copilot-agent-settings", kwargs={"slug": slug})


@pytest.mark.contract
class TestWorkspaceAdminSettings:
    @pytest.mark.django_db
    def test_the_settings_payload_explains_every_switch(self, session_client, workspace):
        response = session_client.get(_settings_url(workspace.slug))

        assert response.status_code == status.HTTP_200_OK
        assert response.data["agents_enabled"] is True
        assert response.data["members_can_create_rules"] is True
        builtins = {row["key"]: row for row in response.data["builtins"]}
        assert "weekly_digest" in builtins
        # Every built-in carries its one-line plain explanation.
        assert all(row["description"] for row in builtins.values())
        assert all(row["enabled"] for row in builtins.values())

    @pytest.mark.django_db
    def test_the_kill_switch_pauses_every_rule(self, session_client, workspace, create_user):
        rule = _rule(workspace, create_user)

        response = session_client.patch(_settings_url(workspace.slug), {"agents_enabled": False}, format="json")

        assert response.status_code == status.HTTP_200_OK
        workspace.refresh_from_db()
        assert workspace.ai_settings[AGENTS_ENABLED_KEY] is False
        # The next read of any rule says why it will not run.
        detail = session_client.get(
            reverse("copilot-agent-detail", kwargs={"slug": workspace.slug, "rule_id": rule.id})
        )
        assert detail.data["can_run"] is False
        assert "switched off" in detail.data["run_blocked_reason"].lower()

    @pytest.mark.django_db
    def test_an_admin_unlists_a_builtin_for_the_workspace(self, session_client, workspace):
        response = session_client.patch(_settings_url(workspace.slug), {"builtins": ["stale_work"]}, format="json")

        assert response.status_code == status.HTTP_200_OK
        workspace.refresh_from_db()
        assert "weekly_digest" in workspace.ai_settings[BUILTIN_AVAILABILITY_KEY]
        builtins = {row["key"]: row for row in response.data["builtins"]}
        assert builtins["weekly_digest"]["enabled"] is False
        assert builtins["stale_work"]["enabled"] is True

    @pytest.mark.django_db
    def test_an_unknown_builtin_is_refused(self, session_client, workspace):
        response = session_client.patch(_settings_url(workspace.slug), {"builtins": ["nope"]}, format="json")

        assert response.status_code == status.HTTP_400_BAD_REQUEST

    @pytest.mark.django_db
    def test_members_can_be_barred_from_creating_personal_rules(self, session_client, workspace):
        member = _member(workspace)
        session_client.force_authenticate(user=member)

        response = session_client.patch(
            _settings_url(workspace.slug), {"members_can_create_rules": False}, format="json"
        )

        assert response.status_code == status.HTTP_403_FORBIDDEN
        assert (workspace.ai_settings or {}).get("agent_members_can_create_rules") is None

    @pytest.mark.django_db
    def test_a_barred_member_cannot_create_but_an_admin_can(self, session_client, workspace, create_user):
        member = _member(workspace)
        workspace.ai_settings = {"agent_members_can_create_rules": False}
        workspace.save(update_fields=["ai_settings"], force_update=True)
        rules_url = reverse("copilot-agents", kwargs={"slug": workspace.slug})

        session_client.force_authenticate(user=member)
        assert session_client.post(rules_url, PAYLOAD, format="json").status_code == status.HTTP_403_FORBIDDEN

        session_client.force_authenticate(user=create_user)
        assert session_client.post(rules_url, PAYLOAD, format="json").status_code == status.HTTP_201_CREATED

    @pytest.mark.django_db
    def test_with_agents_off_a_member_cannot_create_a_rule(self, session_client, workspace):
        member = _member(workspace)
        workspace.ai_settings = {AGENTS_ENABLED_KEY: False}
        workspace.save(update_fields=["ai_settings"], force_update=True)
        session_client.force_authenticate(user=member)

        response = session_client.post(
            reverse("copilot-agents", kwargs={"slug": workspace.slug}), PAYLOAD, format="json"
        )

        assert response.status_code == status.HTTP_403_FORBIDDEN
        assert "switched off" in response.data["error"].lower()


@pytest.mark.contract
class TestProjectAdminSettings:
    @pytest.mark.django_db
    def test_a_project_admin_switches_agents_off_for_their_project(self, session_client, workspace, create_user):
        member = _member(workspace)
        project = _project(workspace, admins=[member])
        session_client.force_authenticate(user=member)
        url = reverse("project-agent-settings", kwargs={"slug": workspace.slug, "project_id": project.id})

        response = session_client.patch(url, {"enabled": False}, format="json")

        assert response.status_code == status.HTTP_200_OK
        project.refresh_from_db()
        assert project.ai_settings[PROJECT_AGENTS_KEY]["enabled"] is False
        assert response.data["effective"]["project"]["agents_enabled"] is False

    @pytest.mark.django_db
    def test_an_ordinary_member_cannot_change_another_projects_agents(self, session_client, workspace):
        member = _member(workspace)
        project = _project(workspace)  # a project they do not administer
        session_client.force_authenticate(user=member)

        response = session_client.patch(
            reverse("project-agent-settings", kwargs={"slug": workspace.slug, "project_id": project.id}),
            {"enabled": False},
            format="json",
        )

        assert response.status_code == status.HTTP_403_FORBIDDEN

    @pytest.mark.django_db
    def test_a_project_switch_never_widens_the_workspace(self, session_client, workspace, create_user):
        # The admin unlists every built-in except the digest, through the real
        # settings route (which stores the disabled inverse).
        response = session_client.patch(_settings_url(workspace.slug), {"builtins": ["weekly_digest"]}, format="json")
        assert response.status_code == status.HTTP_200_OK
        offered = {row["key"]: row["enabled"] for row in response.data["builtins"]}
        assert offered["weekly_digest"] is True
        assert offered["stale_work"] is False

        project = _project(workspace)
        effective = effective_copilot_settings(create_user, workspace, project)
        digest = next(agent for agent in effective["agents"] if agent["key"] == "weekly_digest")
        assert digest["enabled"] is True
        # A project's own switch only ever says "this project does not block it",
        # which must never be enough on its own to switch an agent back on.
        stale = next(agent for agent in effective["agents"] if agent["key"] == "stale_work")
        assert stale["workspace_enabled"] is False  # the workspace does not offer it
        assert stale["project_enabled"] is True  # this project does not block it
        assert stale["enabled"] is False

        # The endpoint reports the same resolver, for the project settings screen.
        response = session_client.get(
            reverse("project-agent-settings", kwargs={"slug": workspace.slug, "project_id": project.id})
        )
        assert response.status_code == status.HTTP_200_OK
        served = {agent["key"]: agent for agent in response.data["effective"]["agents"]}
        for key, agent in served.items():
            assert agent == next(row for row in effective["agents"] if row["key"] == key)

    @pytest.mark.django_db
    def test_a_project_admin_sets_its_stale_threshold(self, session_client, workspace):
        member = _member(workspace)
        project = _project(workspace, admins=[member])
        session_client.force_authenticate(user=member)
        url = reverse("project-agent-settings", kwargs={"slug": workspace.slug, "project_id": project.id})

        # A project with nothing set reports the shipped default.
        before = session_client.get(url)
        assert before.status_code == status.HTTP_200_OK
        assert before.data["thresholds"]["stale_days"] == DEFAULT_STALE_DAYS
        assert before.data["thresholds"]["defaults"]["stale_days"] == DEFAULT_STALE_DAYS
        assert before.data["thresholds"]["stale_days_range"] == {"min": MIN_STALE_DAYS, "max": MAX_STALE_DAYS}

        response = session_client.patch(url, {"stale_days": 14}, format="json")

        assert response.status_code == status.HTTP_200_OK
        assert response.data["thresholds"]["stale_days"] == 14
        project.refresh_from_db()
        assert project.ai_settings[PROJECT_AGENTS_KEY]["stale_days"] == 14
        # The stale sweep actually reads the new threshold.
        assert stale_days(project) == 14
        # Reading it back is the same number.
        assert session_client.get(url).data["thresholds"]["stale_days"] == 14

    @pytest.mark.django_db
    def test_clearing_the_stale_threshold_returns_to_the_default(self, session_client, workspace):
        member = _member(workspace)
        project = _project(workspace, admins=[member])
        session_client.force_authenticate(user=member)
        url = reverse("project-agent-settings", kwargs={"slug": workspace.slug, "project_id": project.id})

        session_client.patch(url, {"stale_days": 30}, format="json")
        response = session_client.patch(url, {"stale_days": None}, format="json")

        assert response.status_code == status.HTTP_200_OK
        assert response.data["thresholds"]["stale_days"] == DEFAULT_STALE_DAYS
        project.refresh_from_db()
        # Cleared means "unset", not "null": the key is gone, so every reader
        # of the setting falls back to the same default.
        assert "stale_days" not in project.ai_settings[PROJECT_AGENTS_KEY]
        assert stale_days(project) == DEFAULT_STALE_DAYS

    @pytest.mark.django_db
    @pytest.mark.parametrize("raw", [0, -3, 366, 1000, 4.5, "lots", True, [7]])
    def test_a_nonsense_stale_threshold_is_refused(self, session_client, workspace, raw):
        member = _member(workspace)
        project = _project(workspace, admins=[member])
        session_client.force_authenticate(user=member)

        response = session_client.patch(
            reverse("project-agent-settings", kwargs={"slug": workspace.slug, "project_id": project.id}),
            {"stale_days": raw},
            format="json",
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert "stale_days" in response.data["error"]
        project.refresh_from_db()
        assert "stale_days" not in (project.ai_settings or {}).get(PROJECT_AGENTS_KEY, {})

    @pytest.mark.django_db
    def test_the_stale_threshold_accepts_a_whole_number_sent_as_text(self, session_client, workspace):
        # An HTML number field sends "14", and that is the same setting.
        member = _member(workspace)
        project = _project(workspace, admins=[member])
        session_client.force_authenticate(user=member)

        response = session_client.patch(
            reverse("project-agent-settings", kwargs={"slug": workspace.slug, "project_id": project.id}),
            {"stale_days": "14"},
            format="json",
        )

        assert response.status_code == status.HTTP_200_OK
        assert response.data["thresholds"]["stale_days"] == 14

    @pytest.mark.django_db
    def test_a_malformed_stored_stale_threshold_falls_back_to_the_default(self, session_client, workspace):
        # Written by a hand edit, not by this API: reading it must not break the
        # screen, and the sweep must not nag about everything or nothing.
        member = _member(workspace)
        project = _project(workspace, admins=[member])
        project.ai_settings = {**(project.ai_settings or {}), PROJECT_AGENTS_KEY: {"stale_days": "soon"}}
        project.save(update_fields=["ai_settings"])
        session_client.force_authenticate(user=member)

        response = session_client.get(
            reverse("project-agent-settings", kwargs={"slug": workspace.slug, "project_id": project.id})
        )

        assert response.status_code == status.HTTP_200_OK
        assert response.data["thresholds"]["stale_days"] == DEFAULT_STALE_DAYS
        assert stale_days(project) == DEFAULT_STALE_DAYS

    @pytest.mark.django_db
    def test_an_ordinary_member_cannot_set_the_stale_threshold(self, session_client, workspace):
        member = _member(workspace)
        project = _project(workspace)  # a project they do not administer
        session_client.force_authenticate(user=member)

        response = session_client.patch(
            reverse("project-agent-settings", kwargs={"slug": workspace.slug, "project_id": project.id}),
            {"stale_days": 10},
            format="json",
        )

        assert response.status_code == status.HTTP_403_FORBIDDEN
        assert stale_days(project) == DEFAULT_STALE_DAYS


@pytest.mark.contract
class TestMemberSettings:
    @pytest.mark.django_db
    def test_a_member_reads_what_applies_to_them(self, session_client, workspace):
        member = _member(workspace)
        session_client.force_authenticate(user=member)

        response = session_client.get(reverse("copilot-agent-builtins", kwargs={"slug": workspace.slug}))

        assert response.status_code == status.HTTP_200_OK
        assert response.data["permissions"]["can_manage_workspace_agents"] is False
        assert response.data["permissions"]["can_approve"] is False

    @pytest.mark.django_db
    def test_a_member_turns_a_suggest_only_agent_on_for_themselves(self, session_client, workspace):
        member = _member(workspace)
        session_client.force_authenticate(user=member)

        response = session_client.post(
            reverse("copilot-agent-builtin-add", kwargs={"slug": workspace.slug}),
            {"builtin_key": "weekly_digest"},
            format="json",
        )

        assert response.status_code == status.HTTP_201_CREATED
        rule = CopilotAgentRule.objects.get(pk=response.data["id"])
        assert rule.kind == CopilotAgentRule.KIND_PERSONAL
        assert rule.owner_id == member.id
        assert rule.builtin_key == "weekly_digest"
        # Suggest-only: nothing destructive, and it reports before it writes.
        assert not set(rule.allowed_tools) & {"delete_work_item", "archive_work_item"}

    @pytest.mark.django_db
    def test_adding_the_same_builtin_twice_opens_the_existing_one(self, session_client, workspace, create_user):
        url = reverse("copilot-agent-builtin-add", kwargs={"slug": workspace.slug})
        first = session_client.post(url, {"builtin_key": "stale_work"}, format="json")
        second = session_client.post(url, {"builtin_key": "stale_work"}, format="json")

        assert first.status_code == status.HTTP_201_CREATED
        assert second.status_code == status.HTTP_200_OK
        assert first.data["id"] == second.data["id"]
        assert CopilotAgentRule.objects.filter(builtin_key="stale_work", owner=create_user).count() == 1

    @pytest.mark.django_db
    def test_a_member_turns_on_a_daily_digest(self, session_client, workspace):
        member = _member(workspace)
        session_client.force_authenticate(user=member)

        response = session_client.post(
            reverse("copilot-agent-builtin-add", kwargs={"slug": workspace.slug}),
            {"builtin_key": "weekly_digest", "digest_frequency": "daily"},
            format="json",
        )

        assert response.status_code == status.HTTP_201_CREATED
        rule = CopilotAgentRule.objects.get(pk=response.data["id"])
        # Every day, not Monday only, and the agent is told which period it covers.
        assert rule.trigger_config["cron"] == "0 9 * * *"
        assert rule.trigger_config["digest"] == "daily"
        assert "last day" in rule.instruction
        # It may save the report as a page, so a digest is not a dead end.
        assert "create_page" in rule.allowed_tools

    @pytest.mark.django_db
    def test_a_member_turns_on_stale_work_with_their_own_days(self, session_client, workspace):
        member = _member(workspace)
        session_client.force_authenticate(user=member)
        url = reverse("copilot-agent-builtin-add", kwargs={"slug": workspace.slug})

        response = session_client.post(url, {"builtin_key": "stale_work", "stale_days": 3}, format="json")

        assert response.status_code == status.HTTP_201_CREATED
        rule = CopilotAgentRule.objects.get(pk=response.data["id"])
        # The instruction the agent runs carries the chosen number…
        assert "3 days" in rule.instruction
        # …and the card can show the choice, not just the sentence.
        assert rule.trigger_config["options"]["stale_days"] == 3
        assert response.data["preferences"] == {"stale_days": 3}

    @pytest.mark.django_db
    @pytest.mark.parametrize("raw", [0, 366, "lots", 4.5])
    def test_a_nonsense_stale_days_is_refused_when_adding(self, session_client, workspace, raw):
        member = _member(workspace)
        session_client.force_authenticate(user=member)

        response = session_client.post(
            reverse("copilot-agent-builtin-add", kwargs={"slug": workspace.slug}),
            {"builtin_key": "stale_work", "stale_days": raw},
            format="json",
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert "stale_days" in response.data
        assert not CopilotAgentRule.objects.filter(owner=member, builtin_key="stale_work").exists()

    @pytest.mark.django_db
    def test_an_unknown_digest_frequency_is_refused(self, session_client, workspace):
        member = _member(workspace)
        session_client.force_authenticate(user=member)

        response = session_client.post(
            reverse("copilot-agent-builtin-add", kwargs={"slug": workspace.slug}),
            {"builtin_key": "weekly_digest", "digest_frequency": "hourly"},
            format="json",
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert "digest_frequency" in response.data
        assert not CopilotAgentRule.objects.filter(owner=member, builtin_key="weekly_digest").exists()

    @pytest.mark.django_db
    def test_a_member_cannot_add_a_workspace_agent(self, session_client, workspace):
        member = _member(workspace)
        session_client.force_authenticate(user=member)

        response = session_client.post(
            reverse("copilot-agent-builtin-add", kwargs={"slug": workspace.slug}),
            {"builtin_key": "weekly_digest", "kind": "workspace"},
            format="json",
        )

        assert response.status_code == status.HTTP_403_FORBIDDEN

    @pytest.mark.django_db
    def test_my_agents_defaults_and_round_trip(self, session_client):
        url = reverse("copilot-agent-mine", kwargs={"slug": "any"})

        initial = session_client.get(url)
        assert initial.status_code == status.HTTP_200_OK
        assert initial.data["suggest_only_agents"] is True
        assert initial.data["digest_delivery"] == "inbox"

        updated = session_client.patch(url, {"digest_time": "8:5", "digest_delivery": "notification"}, format="json")
        assert updated.status_code == status.HTTP_200_OK
        assert updated.data["digest_time"] == "08:05"
        assert updated.data["digest_delivery"] == "notification"

    @pytest.mark.django_db
    def test_a_bad_digest_time_is_refused(self, session_client):
        response = session_client.patch(
            reverse("copilot-agent-mine", kwargs={"slug": "any"}), {"digest_time": "25:00"}, format="json"
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST


@pytest.mark.contract
class TestRunNow:
    @pytest.mark.django_db
    def test_run_now_refuses_with_a_plain_reason_when_agents_are_off(self, session_client, workspace, create_user):
        workspace.ai_settings = {AGENTS_ENABLED_KEY: False}
        workspace.save(update_fields=["ai_settings"], force_update=True)
        rule = _rule(workspace, create_user)

        response = session_client.post(
            reverse("copilot-agent-detail", kwargs={"slug": workspace.slug, "rule_id": rule.id}), {}, format="json"
        )

        assert response.status_code == status.HTTP_409_CONFLICT
        assert "switched off" in response.data["error"].lower()

    @pytest.mark.django_db
    def test_run_now_without_a_provider_saves_nothing(self, session_client, workspace, create_user):
        rule = _rule(workspace, create_user)

        response = session_client.post(
            reverse("copilot-agent-detail", kwargs={"slug": workspace.slug, "rule_id": rule.id}), {}, format="json"
        )

        assert response.status_code == status.HTTP_409_CONFLICT
        assert response.data["blocked_code"] == CopilotAgentRule.PAUSE_NO_PROVIDER
        assert not CopilotProposal.objects.exists()

    # ``transaction=True``: the preview cleanup runs ``on_commit`` (so it never
    # rolls back with the run). Inside a test's wrapping transaction that hook
    # never fires, so this one test really commits, exactly like production.
    @pytest.mark.django_db(transaction=True)
    def test_run_now_is_a_preview_run_as_the_caller(self, session_client, workspace, create_user, monkeypatch):
        """The test runs as the caller, so a member's test never spends the
        owner's tokens, and nothing it proposes is kept for approval."""
        member = _member(workspace)
        rule = _rule(workspace, member, builtin_key="weekly_digest")
        _add_provider(member)
        # A report-only agent: the loop runs, proposes nothing, and finishes.
        monkeypatch.setattr(
            "plane.utils.copilot_agent_runner.run_agent",
            _fake_run,
        )
        session_client.force_authenticate(user=member)

        response = session_client.post(
            reverse("copilot-agent-detail", kwargs={"slug": workspace.slug, "rule_id": rule.id}), {}, format="json"
        )

        assert response.status_code == status.HTTP_200_OK
        assert _seen["actor"] == member
        # What it *would* suggest is shown in the response...
        assert len(response.data["suggestions"]) == 1
        # ...and nothing is left behind for anyone to approve: the preview rows
        # are deleted once the run's transaction commits.
        assert response.data["status"] == CopilotAgentRun.STATUS_DONE
        # The inbox reads with the same soft-delete manager, so it finds nothing.
        assert not CopilotProposal.objects.exists()
        # The test is recorded so the card's history shows it.
        assert CopilotAgentRun.objects.filter(rule=rule).count() == 1

    @pytest.mark.django_db
    def test_a_member_cannot_run_another_owners_personal_rule(self, session_client, workspace, create_user):
        member = _member(workspace)
        rule = _rule(workspace, create_user)
        session_client.force_authenticate(user=member)

        response = session_client.post(
            reverse("copilot-agent-mine", kwargs={"slug": workspace.slug}), {}, format="json"
        )
        # The mine route is GET/PATCH only; a POST there is not a run.
        assert response.status_code in (status.HTTP_405_METHOD_NOT_ALLOWED, status.HTTP_404_NOT_FOUND)
        # And the rule itself is invisible to them, so it cannot be run by id.
        detail = session_client.get(
            reverse("copilot-agent-detail", kwargs={"slug": workspace.slug, "rule_id": rule.id})
        )
        assert detail.status_code == status.HTTP_404_NOT_FOUND


@pytest.mark.contract
class TestPausedRunsAreRecorded:
    @pytest.mark.django_db
    def test_pausing_by_hand_keeps_the_reason(self, session_client, workspace, create_user):
        rule = _rule(workspace, create_user)
        detail = reverse("copilot-agent-detail", kwargs={"slug": workspace.slug, "rule_id": rule.id})

        paused = session_client.patch(detail, {"pause": True}, format="json")

        assert paused.status_code == status.HTTP_200_OK
        assert paused.data["enabled"] is False
        rule.refresh_from_db()
        assert rule.paused_code == CopilotAgentRule.PAUSE_DISABLED

        resumed = session_client.patch(detail, {"pause": False}, format="json")

        assert resumed.status_code == status.HTTP_200_OK
        assert resumed.data["enabled"] is True
        rule.refresh_from_db()
        # Resumed, but with no provider the live reason now explains the pause.
        assert rule.paused_code == CopilotAgentRule.PAUSE_NO_PROVIDER


@pytest.mark.contract
class TestStepTitlesSwitch:
    """Model-written step titles are a workspace switch that starts OFF.

    The setting only decides whether the copilot *may* ask the model for a
    title; it never changes what a step says when off, and it is stored beside
    the other copilot switches without disturbing them.
    """

    @pytest.mark.django_db
    def test_titles_are_off_by_default(self, session_client, workspace):
        response = session_client.get(_settings_url(workspace.slug))

        assert response.status_code == status.HTTP_200_OK
        assert response.data["llm_step_titles"] is False

    @pytest.mark.django_db
    def test_an_admin_turns_it_on_and_it_is_stored(self, session_client, workspace):
        from plane.utils.copilot.step_titles import STEP_TITLES_KEY, titles_enabled

        response = session_client.patch(_settings_url(workspace.slug), {"llm_step_titles": True}, format="json")

        assert response.status_code == status.HTTP_200_OK
        assert response.data["llm_step_titles"] is True
        workspace.refresh_from_db()
        assert workspace.ai_settings[STEP_TITLES_KEY] is True
        # The save forgets the cached answer, so the very next step sees it.
        assert titles_enabled(workspace) is True

    @pytest.mark.django_db
    def test_turning_it_on_leaves_the_other_switches_alone(self, session_client, workspace):
        session_client.patch(_settings_url(workspace.slug), {"agents_enabled": False}, format="json")
        session_client.patch(_settings_url(workspace.slug), {"llm_step_titles": True}, format="json")

        workspace.refresh_from_db()
        assert workspace.ai_settings["agents_enabled"] is False
        assert workspace.ai_settings["llm_step_titles"] is True

    @pytest.mark.django_db
    @pytest.mark.parametrize("value", ["yes", 1, None])
    def test_a_value_that_is_not_a_boolean_is_refused(self, session_client, workspace, value):
        response = session_client.patch(_settings_url(workspace.slug), {"llm_step_titles": value}, format="json")

        assert response.status_code == status.HTTP_400_BAD_REQUEST

    @pytest.mark.django_db
    def test_a_member_cannot_turn_it_on(self, session_client, workspace):
        member = _member(workspace)
        session_client.force_authenticate(user=member)

        response = session_client.patch(_settings_url(workspace.slug), {"llm_step_titles": True}, format="json")

        assert response.status_code == status.HTTP_403_FORBIDDEN
        workspace.refresh_from_db()
        assert (workspace.ai_settings or {}).get("llm_step_titles") is None
