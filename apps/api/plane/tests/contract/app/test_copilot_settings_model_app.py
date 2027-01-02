# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The one settings endpoint, over HTTP (card 52).

The resolver's own precedence is covered in ``test_copilot_settings_model``.
These tests prove the same rules through the API, because that is what the
settings screens read:

* every section arrives on the admin's payload;
* a member may read the switches but only an admin may change them;
* an unknown surface name or a nonsense cap is refused, not stored;
* clearing a budget removes it (unlimited) instead of storing a null;
* a project admin can switch their own project's copilot off and leave it out
  of the index, and a plain member cannot.
"""

import pytest
from django.urls import reverse
from rest_framework import status

from plane.db.models import CopilotAgentRule, Project, ProjectMember, User, UserCopilotSettings, WorkspaceMember
from plane.utils.copilot_embedding import SEARCH_BY_MEANING_KEY
from plane.utils.copilot_project_settings import PROJECT_COPILOT_KEY, PROJECT_INDEX_KEY
from plane.utils.copilot_surfaces import SURFACES_KEY
from plane.utils.copilot_usage import USER_TOKEN_BUDGET_KEY

pytestmark = pytest.mark.contract


def _member(workspace, role=15):
    from uuid import uuid4

    suffix = uuid4().hex[:8]
    member = User.objects.create(email=f"m-{suffix}@example.com", username=f"m{suffix}")
    WorkspaceMember.objects.create(workspace=workspace, member=member, role=role, is_active=True)
    return member


def _project(workspace, admins=()):
    project = Project.objects.create(
        name=f"Project {Project.objects.count() + 1}",
        identifier=f"PS{Project.objects.count() + 1}",
        workspace=workspace,
    )
    for admin in admins:
        ProjectMember.objects.create(workspace=workspace, project=project, member=admin, role=20, is_active=True)
    return project


def _settings_url(workspace):
    return reverse("copilot-agent-settings", kwargs={"slug": workspace.slug})


def _project_url(workspace, project):
    return reverse("project-agent-settings", kwargs={"slug": workspace.slug, "project_id": project.id})


@pytest.mark.contract
class TestTheOneSettingsPayload:
    @pytest.mark.django_db
    def test_every_section_arrives_for_a_member(self, session_client, workspace):
        member = _member(workspace)
        session_client.force_authenticate(user=member)

        response = session_client.get(_settings_url(workspace))

        assert response.status_code == status.HTTP_200_OK
        for key in ("surfaces", "safety", "search_by_meaning", "budgets", "surface_explanations"):
            assert key in response.data, key
        for section in ("workspace", "project", "personal", "agents", "permissions"):
            assert section in response.data["effective"], section

    @pytest.mark.django_db
    def test_each_surface_has_a_plain_explanation(self, session_client, workspace):
        session_client.force_authenticate(user=_member(workspace))

        response = session_client.get(_settings_url(workspace))

        explanations = response.data["surface_explanations"]
        assert explanations
        for surface, text in explanations.items():
            assert "_" not in text, surface

    @pytest.mark.django_db
    def test_the_safety_defaults_are_shown_with_the_live_values(self, session_client, workspace):
        session_client.force_authenticate(user=_member(workspace))

        safety = session_client.get(_settings_url(workspace)).data["safety"]

        assert set(safety["defaults"]) == {"plan_threshold_cards", "plan_threshold_items", "max_items_per_change"}
        assert safety["max_items_per_change"] == safety["defaults"]["max_items_per_change"]


@pytest.mark.contract
class TestWhoMayChangeEachSection:
    @pytest.mark.django_db
    def test_a_member_cannot_change_the_workspace_switches(self, session_client, workspace):
        session_client.force_authenticate(user=_member(workspace))

        response = session_client.patch(_settings_url(workspace), {"search_by_meaning": True}, format="json")

        assert response.status_code == status.HTTP_403_FORBIDDEN

    @pytest.mark.django_db
    def test_an_admin_can_switch_search_by_meaning_on(self, session_client, workspace, create_user):
        session_client.force_authenticate(user=create_user)

        response = session_client.patch(_settings_url(workspace), {"search_by_meaning": True}, format="json")

        assert response.status_code == status.HTTP_200_OK
        workspace.refresh_from_db()
        assert workspace.ai_settings[SEARCH_BY_MEANING_KEY] is True

    @pytest.mark.django_db
    def test_an_admin_can_close_one_surface_for_everyone(self, session_client, workspace, create_user):
        session_client.force_authenticate(user=create_user)

        response = session_client.patch(_settings_url(workspace), {"surfaces": {"comments": False}}, format="json")

        assert response.status_code == status.HTTP_200_OK
        workspace.refresh_from_db()
        assert workspace.ai_settings[SURFACES_KEY] == {"comments": False}

    @pytest.mark.django_db
    def test_a_surface_save_merges_instead_of_replacing(self, session_client, workspace, create_user):
        workspace.ai_settings = {SURFACES_KEY: {"comments": False}}
        workspace.save(update_fields=["ai_settings"])
        session_client.force_authenticate(user=create_user)

        session_client.patch(_settings_url(workspace), {"surfaces": {"chat_slash": False}}, format="json")

        workspace.refresh_from_db()
        assert workspace.ai_settings[SURFACES_KEY] == {"comments": False, "chat_slash": False}

    @pytest.mark.django_db
    def test_an_unknown_surface_is_refused(self, session_client, workspace, create_user):
        session_client.force_authenticate(user=create_user)

        response = session_client.patch(_settings_url(workspace), {"surfaces": {"telescope": False}}, format="json")

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert "telescope" in response.data["error"]

    @pytest.mark.django_db
    def test_a_non_boolean_surface_is_refused(self, session_client, workspace, create_user):
        session_client.force_authenticate(user=create_user)

        response = session_client.patch(_settings_url(workspace), {"surfaces": {"comments": "no"}}, format="json")

        assert response.status_code == status.HTTP_400_BAD_REQUEST

    @pytest.mark.django_db
    def test_a_zero_cap_is_refused(self, session_client, workspace, create_user):
        session_client.force_authenticate(user=create_user)

        response = session_client.patch(
            _settings_url(workspace), {"safety": {"max_items_per_change": 0}}, format="json"
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST

    @pytest.mark.django_db
    def test_a_cap_is_saved_and_read_back(self, session_client, workspace, create_user):
        session_client.force_authenticate(user=create_user)

        session_client.patch(_settings_url(workspace), {"safety": {"max_items_per_change": 250}}, format="json")
        workspace.refresh_from_db()

        assert workspace.ai_settings["max_items_per_change"] == 250

    @pytest.mark.django_db
    def test_a_budget_is_saved_then_cleared_to_unlimited(self, session_client, workspace, create_user):
        session_client.force_authenticate(user=create_user)
        session_client.patch(_settings_url(workspace), {"budgets": {"user_token_budget": 5000}}, format="json")
        workspace.refresh_from_db()
        assert workspace.ai_settings[USER_TOKEN_BUDGET_KEY] == 5000

        session_client.patch(_settings_url(workspace), {"budgets": {"user_token_budget": None}}, format="json")
        workspace.refresh_from_db()

        # Cleared means "no key", which every reader treats as unlimited.
        assert USER_TOKEN_BUDGET_KEY not in workspace.ai_settings

    @pytest.mark.django_db
    def test_one_section_save_keeps_the_other_sections(self, session_client, workspace, create_user):
        session_client.force_authenticate(user=create_user)
        session_client.patch(_settings_url(workspace), {"search_by_meaning": True}, format="json")

        session_client.patch(_settings_url(workspace), {"surfaces": {"comments": False}}, format="json")
        workspace.refresh_from_db()

        assert workspace.ai_settings[SEARCH_BY_MEANING_KEY] is True
        assert workspace.ai_settings[SURFACES_KEY] == {"comments": False}


@pytest.mark.contract
class TestProjectSwitches:
    @pytest.mark.django_db
    def test_a_project_admin_can_switch_the_copilot_off(self, session_client, workspace, create_user):
        project = _project(workspace, admins=(create_user,))
        session_client.force_authenticate(user=create_user)

        response = session_client.patch(_project_url(workspace, project), {"copilot_enabled": False}, format="json")

        assert response.status_code == status.HTTP_200_OK
        assert response.data["copilot_enabled"] is False
        project.refresh_from_db()
        assert project.ai_settings[PROJECT_COPILOT_KEY] == {"enabled": False}

    @pytest.mark.django_db
    def test_a_project_admin_can_leave_the_project_out_of_the_index(self, session_client, workspace, create_user):
        project = _project(workspace, admins=(create_user,))
        session_client.force_authenticate(user=create_user)

        response = session_client.patch(_project_url(workspace, project), {"indexed": False}, format="json")

        assert response.status_code == status.HTTP_200_OK
        project.refresh_from_db()
        assert project.ai_settings[PROJECT_INDEX_KEY] == {"enabled": False}

    @pytest.mark.django_db
    def test_a_plain_member_cannot_change_their_projects_switches(self, session_client, workspace):
        member = _member(workspace)
        project = _project(workspace)
        ProjectMember.objects.create(workspace=workspace, project=project, member=member, role=15, is_active=True)
        session_client.force_authenticate(user=member)

        response = session_client.patch(_project_url(workspace, project), {"copilot_enabled": False}, format="json")

        assert response.status_code == status.HTTP_403_FORBIDDEN

    @pytest.mark.django_db
    def test_the_project_switches_do_not_land_inside_the_agent_block(self, session_client, workspace, create_user):
        project = _project(workspace, admins=(create_user,))
        session_client.force_authenticate(user=create_user)

        session_client.patch(
            _project_url(workspace, project),
            {"copilot_enabled": False, "indexed": False, "enabled": False},
            format="json",
        )
        project.refresh_from_db()

        assert project.ai_settings[PROJECT_COPILOT_KEY] == {"enabled": False}
        assert project.ai_settings[PROJECT_INDEX_KEY] == {"enabled": False}
        # The agent block keeps only its own keys.
        assert "copilot_enabled" not in project.ai_settings["agents"]

    @pytest.mark.django_db
    def test_a_switched_off_project_pauses_its_agents_with_a_reason(self, session_client, workspace, create_user):
        from plane.utils.copilot_agent_rules import check_rule_can_run

        project = _project(workspace, admins=(create_user,))
        project.ai_settings = {PROJECT_COPILOT_KEY: {"enabled": False}}
        project.save(update_fields=["ai_settings"])
        rule = CopilotAgentRule.objects.create(
            workspace=workspace,
            owner=create_user,
            kind=CopilotAgentRule.KIND_PERSONAL,
            name="rule",
            instruction="do the thing",
            trigger_type=CopilotAgentRule.TRIGGER_SCHEDULE,
            trigger_config={"cron": "0 9 * * 1", "timezone": "UTC"},
            allowed_tools=[],
            project=project,
        )

        block = check_rule_can_run(rule)

        assert block is not None
        assert block.code == CopilotAgentRule.PAUSE_SETTING
        assert "switched the copilot off" in block.message


@pytest.mark.contract
class TestPersonalSection:
    @pytest.mark.django_db
    def test_a_member_can_choose_their_own_personal_switches(self, session_client, workspace):
        member = _member(workspace)
        session_client.force_authenticate(user=member)

        response = session_client.patch(
            reverse("copilot-agent-mine", kwargs={"slug": workspace.slug}),
            {"agents_enabled": False},
            format="json",
        )

        assert response.status_code == status.HTTP_200_OK
        assert UserCopilotSettings.objects.get(user=member).agents_enabled is False

    @pytest.mark.django_db
    def test_my_usage_today_is_mine_alone(self, session_client, workspace):
        member = _member(workspace)
        session_client.force_authenticate(user=member)

        usage = session_client.get(_settings_url(workspace)).data["effective"]["personal"]["usage_today"]

        assert usage["spent"] == 0
