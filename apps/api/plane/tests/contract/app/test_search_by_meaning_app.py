# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Search-by-meaning endpoints.

The workspace AI settings payload carries a ``search_by_meaning`` section, and
the dedicated endpoints let an admin download/remove the shared local model and
configure a remote endpoint. These tests exercise the switch, the payload shape,
the remove path (which clears the workspace index) and the permission boundary.
"""

import pytest
from django.urls import reverse
from rest_framework import status

from plane.db.models import EmbeddingModel
from plane.utils import copilot_embedding


@pytest.mark.contract
class TestSearchByMeaningPayload:
    @pytest.mark.django_db
    def test_payload_reports_switch_and_model(self, session_client, create_user, workspace):
        session_client.force_authenticate(user=create_user)

        response = session_client.get(reverse("workspace-ai-settings", kwargs={"slug": workspace.slug}))

        assert response.status_code == status.HTTP_200_OK
        section = response.data["search_by_meaning"]
        assert section["enabled"] is False
        assert section["model"]["name"] is None
        assert section["model"]["status"] == EmbeddingModel.STATUS_NOT_INSTALLED
        assert section["indexed_items"] == 0

    @pytest.mark.django_db
    def test_admin_can_toggle_the_switch(self, session_client, create_user, workspace):
        session_client.force_authenticate(user=create_user)

        response = session_client.patch(
            reverse("workspace-ai-settings", kwargs={"slug": workspace.slug}),
            {"enabled_tools": [], "search_by_meaning": True},
            format="json",
        )

        assert response.status_code == status.HTTP_200_OK
        assert response.data["search_by_meaning"]["enabled"] is True
        workspace.refresh_from_db()
        assert workspace.ai_settings[copilot_embedding.SEARCH_BY_MEANING_KEY] is True

    @pytest.mark.django_db
    def test_non_bool_switch_is_rejected(self, session_client, create_user, workspace):
        session_client.force_authenticate(user=create_user)

        response = session_client.patch(
            reverse("workspace-ai-settings", kwargs={"slug": workspace.slug}),
            {"enabled_tools": [], "search_by_meaning": "yes"},
            format="json",
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST

    @pytest.mark.django_db
    def test_toggling_the_switch_does_not_touch_tools(self, session_client, create_user, workspace):
        """A partial patch that only sets the switch must not disable tools."""
        session_client.force_authenticate(user=create_user)
        # Turn one tool off first so its state is "known off".
        session_client.patch(
            reverse("workspace-ai-settings", kwargs={"slug": workspace.slug}),
            {"enabled_tools": [k for k in _all_tool_keys() if k != "create_work_item"]},
            format="json",
        )
        workspace.refresh_from_db()
        before = dict(workspace.ai_settings)

        response = session_client.patch(
            reverse("workspace-ai-settings", kwargs={"slug": workspace.slug}),
            {"search_by_meaning": True},
            format="json",
        )

        assert response.status_code == status.HTTP_200_OK
        workspace.refresh_from_db()
        assert workspace.ai_settings["disabled_tools"] == before["disabled_tools"]
        assert workspace.ai_settings[copilot_embedding.SEARCH_BY_MEANING_KEY] is True


def _all_tool_keys():
    from plane.app.views.ai import COPILOT_TOOL_CATALOGUE

    return list(COPILOT_TOOL_CATALOGUE)


@pytest.mark.contract
class TestSearchByMeaningDownload:
    @pytest.mark.django_db
    def test_download_enqueues_a_task(self, session_client, create_user, workspace, mock_celery):
        session_client.force_authenticate(user=create_user)

        response = session_client.post(
            reverse("workspace-search-by-meaning-download", kwargs={"slug": workspace.slug}),
            {},
            format="json",
        )

        assert response.status_code == status.HTTP_202_ACCEPTED
        assert mock_celery.called
        # The row is marked "downloading" synchronously so the UI reflects it.
        model = EmbeddingModel.objects.get(name=copilot_embedding.BUNDLED_LOCAL_MODEL)
        assert model.status == EmbeddingModel.STATUS_DOWNLOADING

    @pytest.mark.django_db
    def test_member_cannot_download(self, session_client, workspace):
        from plane.db.models import User, WorkspaceMember

        member = User.objects.create(email="member-sbm@example.com", username="membersbm")
        WorkspaceMember.objects.create(workspace=workspace, member=member, role=15, is_active=True)
        session_client.force_authenticate(user=member)

        response = session_client.post(
            reverse("workspace-search-by-meaning-download", kwargs={"slug": workspace.slug}),
            {},
            format="json",
        )

        assert response.status_code == status.HTTP_403_FORBIDDEN


@pytest.mark.contract
class TestSearchByMeaningRemove:
    @pytest.mark.django_db
    def test_remove_turns_switch_off_and_clears_index(self, session_client, create_user, workspace, mock_celery):
        session_client.force_authenticate(user=create_user)
        workspace.ai_settings = {copilot_embedding.SEARCH_BY_MEANING_KEY: True, "embedding_indexing": True}
        workspace.save(update_fields=["ai_settings"])

        response = session_client.post(
            reverse("workspace-search-by-meaning-remove", kwargs={"slug": workspace.slug}),
            {},
            format="json",
        )

        assert response.status_code == status.HTTP_200_OK
        assert response.data["search_by_meaning"]["enabled"] is False
        workspace.refresh_from_db()
        assert workspace.ai_settings[copilot_embedding.SEARCH_BY_MEANING_KEY] is False
        assert "embedding_indexing" not in workspace.ai_settings

    @pytest.mark.django_db
    def test_remove_schedules_model_deletion(self, session_client, create_user, workspace, mock_celery):
        session_client.force_authenticate(user=create_user)
        EmbeddingModel.objects.create(
            name=copilot_embedding.BUNDLED_LOCAL_MODEL,
            source=EmbeddingModel.SOURCE_LOCAL,
            status=EmbeddingModel.STATUS_READY,
        )

        response = session_client.post(
            reverse("workspace-search-by-meaning-remove", kwargs={"slug": workspace.slug}),
            {},
            format="json",
        )

        assert response.status_code == status.HTTP_200_OK
        assert mock_celery.called


@pytest.mark.contract
class TestSearchByMeaningRemote:
    @pytest.mark.django_db
    def test_remote_requires_base_url(self, session_client, create_user, workspace):
        session_client.force_authenticate(user=create_user)

        response = session_client.post(
            reverse("workspace-search-by-meaning-remote", kwargs={"slug": workspace.slug}),
            {"model": "text-embedding-3-small"},
            format="json",
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST

    @pytest.mark.django_db
    def test_remote_saves_ready_model(self, session_client, create_user, workspace, monkeypatch):
        session_client.force_authenticate(user=create_user)

        def fake_test_remote(base_url, api_key, model):
            return {"ok": True, "dims": 1536, "error": None}

        monkeypatch.setattr(copilot_embedding, "test_remote", fake_test_remote)

        response = session_client.post(
            reverse("workspace-search-by-meaning-remote", kwargs={"slug": workspace.slug}),
            {"base_url": "https://api.openai.com/v1", "model": "text-embedding-3-small", "api_key": "k"},
            format="json",
        )

        assert response.status_code == status.HTTP_200_OK
        model = EmbeddingModel.objects.get(name="text-embedding-3-small")
        assert model.source == EmbeddingModel.SOURCE_REMOTE
        assert model.status == EmbeddingModel.STATUS_READY
        assert model.dims == 1536

    @pytest.mark.django_db
    def test_remote_failure_is_rejected(self, session_client, create_user, workspace, monkeypatch):
        session_client.force_authenticate(user=create_user)

        def fake_test_remote(base_url, api_key, model):
            return {"ok": False, "dims": None, "error": "nope"}

        monkeypatch.setattr(copilot_embedding, "test_remote", fake_test_remote)

        response = session_client.post(
            reverse("workspace-search-by-meaning-remote", kwargs={"slug": workspace.slug}),
            {"base_url": "https://api.openai.com/v1", "model": "text-embedding-3-small"},
            format="json",
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert EmbeddingModel.objects.filter(name="text-embedding-3-small").count() == 0
