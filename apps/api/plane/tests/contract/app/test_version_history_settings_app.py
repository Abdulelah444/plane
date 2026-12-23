# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The workspace's version-history setting, through the real route.

An admin changes how many description versions a work item or page keeps, and
the instance's dedup window is reported read-only beside it. Members can read
the payload (the settings screen shows the value) but never change it.
"""

import pytest
from django.test import override_settings
from django.urls import reverse
from rest_framework import status

from plane.db.models import User, WorkspaceMember
from plane.utils.version_history import VERSION_HISTORY_LIMIT_KEY


def _member(workspace, role=15):
    from uuid import uuid4

    suffix = uuid4().hex[:8]
    member = User.objects.create(email=f"ver-{suffix}@example.com", username=f"ver{suffix}")
    WorkspaceMember.objects.create(workspace=workspace, member=member, role=role, is_active=True)
    return member


def _url(slug):
    return reverse("copilot-agent-settings", kwargs={"slug": slug})


@pytest.mark.contract
class TestVersionHistorySettings:
    @pytest.mark.django_db
    def test_the_payload_reports_the_cap_and_the_window(self, session_client, workspace):
        response = session_client.get(_url(workspace.slug))

        assert response.status_code == status.HTTP_200_OK
        block = response.data["version_history"]
        assert block["limit"] == 20
        assert block["instance_limit"] == 20
        assert block["dedup_window_seconds"] == 600
        assert block["range"]["min"] == 1
        assert block["range"]["max"] >= 20

    @pytest.mark.django_db
    def test_the_instance_environment_values_are_reported(self, session_client, workspace):
        with override_settings(VERSION_HISTORY_LIMIT=7, VERSION_DEDUP_WINDOW_SECONDS=120):
            response = session_client.get(_url(workspace.slug))

        block = response.data["version_history"]
        assert block["limit"] == 7
        assert block["instance_limit"] == 7
        assert block["dedup_window_seconds"] == 120

    @pytest.mark.django_db
    def test_an_admin_sets_a_workspace_cap(self, session_client, workspace):
        response = session_client.patch(_url(workspace.slug), {"version_history": {"limit": 5}}, format="json")

        assert response.status_code == status.HTTP_200_OK
        workspace.refresh_from_db()
        assert workspace.ai_settings[VERSION_HISTORY_LIMIT_KEY] == 5
        assert response.data["version_history"]["limit"] == 5
        # The instance default is still reported, so "reset" has a target.
        assert response.data["version_history"]["instance_limit"] == 20

    @pytest.mark.django_db
    def test_null_clears_back_to_the_instance_default(self, session_client, workspace):
        workspace.ai_settings = {VERSION_HISTORY_LIMIT_KEY: 5}
        workspace.save(update_fields=["ai_settings"], force_update=True)

        response = session_client.patch(_url(workspace.slug), {"version_history": {"limit": None}}, format="json")

        assert response.status_code == status.HTTP_200_OK
        workspace.refresh_from_db()
        assert VERSION_HISTORY_LIMIT_KEY not in (workspace.ai_settings or {})
        assert response.data["version_history"]["limit"] == 20

    @pytest.mark.django_db
    @pytest.mark.parametrize("bad", [0, -3, 100_000, "many", True, 2.5])
    def test_an_impossible_cap_is_refused(self, session_client, workspace, bad):
        response = session_client.patch(_url(workspace.slug), {"version_history": {"limit": bad}}, format="json")

        assert response.status_code == status.HTTP_400_BAD_REQUEST

    @pytest.mark.django_db
    def test_the_dedup_window_cannot_be_written(self, session_client, workspace):
        # It is an instance decision, so the API refuses to change it rather
        # than silently ignoring the key.
        response = session_client.patch(
            _url(workspace.slug), {"version_history": {"dedup_window_seconds": 10}}, format="json"
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST

    @pytest.mark.django_db
    def test_a_member_reads_but_cannot_change_it(self, session_client, workspace):
        member = _member(workspace)
        session_client.force_authenticate(user=member)

        assert session_client.get(_url(workspace.slug)).status_code == status.HTTP_200_OK
        response = session_client.patch(_url(workspace.slug), {"version_history": {"limit": 5}}, format="json")
        assert response.status_code == status.HTTP_403_FORBIDDEN

    @pytest.mark.django_db
    def test_the_cap_does_not_wipe_other_ai_settings(self, session_client, workspace):
        workspace.ai_settings = {"plan_threshold_cards": 9, "search_by_meaning": True}
        workspace.save(update_fields=["ai_settings"], force_update=True)

        response = session_client.patch(_url(workspace.slug), {"version_history": {"limit": 5}}, format="json")

        assert response.status_code == status.HTTP_200_OK
        workspace.refresh_from_db()
        assert workspace.ai_settings["plan_threshold_cards"] == 9
        assert workspace.ai_settings["search_by_meaning"] is True
        assert workspace.ai_settings[VERSION_HISTORY_LIMIT_KEY] == 5
