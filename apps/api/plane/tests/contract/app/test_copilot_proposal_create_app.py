# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The app's own proposal endpoint: what a Place action sends.

The chat's Place menu is the user's approved write, and it mints the same
``insert_visual`` proposal the model would have. This pins the door: one tool,
a real conversation, the workspace's switches, and never a second write path.
"""

import pytest
from django.urls import reverse
from rest_framework import status

from plane.db.models import CopilotProposal, CopilotSession


def _url(workspace):
    return reverse("copilot-proposal-create", kwargs={"slug": workspace.slug})


def _visual():
    return {
        "target": "vault",
        "kind": "mermaid",
        "mermaid": "flowchart TD\n  a --> b",
        "caption": "The flow",
    }


@pytest.mark.contract
class TestCopilotProposalCreateEndpoint:
    @pytest.mark.django_db
    def test_mints_an_insert_visual_proposal_for_the_live_conversation(self, session_client, create_user, workspace):
        session_client.force_authenticate(user=create_user)
        CopilotSession.objects.create(workspace=workspace, user=create_user)

        response = session_client.post(
            _url(workspace), {"tool": "insert_visual", "arguments": _visual()}, format="json"
        )

        assert response.status_code == status.HTTP_201_CREATED
        assert response.data["tool"] == "insert_visual"
        assert response.data["arguments"]["kind"] == "mermaid"
        proposal = CopilotProposal.objects.get(pk=response.data["id"])
        assert proposal.user == create_user
        assert proposal.workspace == workspace
        assert proposal.tool == "insert_visual"

    @pytest.mark.django_db
    def test_refuses_any_other_tool(self, session_client, create_user, workspace):
        session_client.force_authenticate(user=create_user)
        CopilotSession.objects.create(workspace=workspace, user=create_user)

        response = session_client.post(
            _url(workspace), {"tool": "delete_work_items", "arguments": {"project_id": "x"}}, format="json"
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert not CopilotProposal.objects.exists()

    @pytest.mark.django_db
    def test_refuses_a_tool_the_workspace_turned_off(self, session_client, create_user, workspace, monkeypatch):
        from plane.app.views import ai_copilot as view_module

        session_client.force_authenticate(user=create_user)
        CopilotSession.objects.create(workspace=workspace, user=create_user)
        monkeypatch.setattr(view_module, "disabled_tools_for", lambda workspace: {"insert_visual"})

        response = session_client.post(
            _url(workspace), {"tool": "insert_visual", "arguments": _visual()}, format="json"
        )

        assert response.status_code == status.HTTP_403_FORBIDDEN
        assert not CopilotProposal.objects.exists()

    @pytest.mark.django_db
    def test_refuses_a_visual_too_large_to_place_from_the_chat(self, session_client, create_user, workspace):
        session_client.force_authenticate(user=create_user)
        CopilotSession.objects.create(workspace=workspace, user=create_user)

        response = session_client.post(
            _url(workspace),
            {
                "tool": "insert_visual",
                "arguments": {**_visual(), "kind": "html", "html": "x" * (600 * 1024)},
            },
            format="json",
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert "too large" in response.data["error"]
