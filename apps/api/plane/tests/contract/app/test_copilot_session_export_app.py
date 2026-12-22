# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Exporting a copilot chat as one pasteable Markdown transcript.

People debug the copilot by pasting a whole chat into another assistant, so the
export has to carry everything the panel shows and nothing it does not: every
message, each tool call with its approval decision and the result the write
returned, the read-tool lookups behind an answer, failed turns, the summary and
screen context the model was given, and trace ids. It is the owner's chat only.
"""

import pytest
from django.urls import reverse
from django.utils import timezone
from rest_framework import status

from plane.db.models import CopilotMessage, CopilotProposal, CopilotSession


def export_url(workspace, session_id):
    return reverse("copilot-session-export", kwargs={"slug": workspace.slug, "session_id": session_id})


@pytest.fixture
def session_url(workspace):
    return reverse("copilot-session", kwargs={"slug": workspace.slug})


@pytest.fixture
def chat(session_client, create_user, workspace, session_url):
    """A saved chat with a card, a read-tool result and a failure; returns its id."""
    session_client.force_authenticate(user=create_user)
    session_client.put(
        session_url,
        {
            "messages": [
                {"role": "user", "content": "Create a module called Alpha"},
                {
                    "role": "assistant",
                    "content": "I looked around and prepared this.",
                    "cards": [
                        {
                            "id": "11111111-1111-1111-1111-111111111111",
                            "tool": "create_module",
                            "arguments": {"name": "Alpha", "project_id": "p1"},
                            "description": "Create module Alpha",
                            "status": "waiting",
                            "proposed_at": "2026-01-01T00:00:00+00:00",
                        }
                    ],
                    "tool_results": [
                        {
                            "id": "call_0",
                            "tool": "get_project_context",
                            "arguments": {"project_id": "p1"},
                            "result": {"project": {"name": "QA"}},
                        }
                    ],
                    "trace_id": "abc123trace",
                },
                {"role": "user", "content": "why did that fail?"},
                {"role": "assistant", "content": "", "error": "Provider timed out"},
            ]
        },
        format="json",
    )
    return session_client.get(session_url).data["session_id"]


@pytest.mark.contract
class TestCopilotSessionExport:
    @pytest.mark.django_db
    def test_export_is_a_markdown_download(self, session_client, chat, workspace):
        response = session_client.get(export_url(workspace, chat))
        assert response.status_code == status.HTTP_200_OK
        assert response["Content-Type"].startswith("text/markdown")
        assert response["Content-Disposition"] == f'attachment; filename="copilot-chat-{chat}.md"'
        assert response["Cache-Control"] == "private, no-store"

    @pytest.mark.django_db
    def test_export_carries_messages_tool_calls_results_and_errors(self, session_client, chat, workspace):
        body = session_client.get(export_url(workspace, chat)).content.decode()
        # Every message, in order, labelled by role.
        assert "# Copilot chat: Create a module called Alpha" in body
        assert "# Copilot chat: Create a module called Alpha" in body
        assert body.index("## 👤 User") < body.index("Create a module called Alpha", body.index("## 👤 User"))
        assert "## 🤖 Assistant" in body
        assert "I looked around and prepared this." in body
        # The read-tool lookup behind the answer, with what it returned.
        assert "📄 Tool result: `get_project_context`" in body
        assert '"name": "QA"' in body
        # The approval card: tool, arguments, description and its decision.
        assert "🔧 Tool call: `create_module` — waiting for approval" in body
        assert "Create module Alpha" in body
        assert '"project_id": "p1"' in body
        # The failed turn keeps its reason, and the trace id is kept for Langfuse.
        assert "Turn failed: Provider timed out" in body
        assert "abc123trace" in body

    @pytest.mark.django_db
    def test_export_reports_the_servers_approval_decision_and_result(
        self, session_client, create_user, chat, workspace
    ):
        """A card whose proposal exists is exported with the server's truth, not the client's."""
        proposal = CopilotProposal.objects.create(
            # The card's own id is the proposal id the client round-trips.
            id="11111111-1111-1111-1111-111111111111",
            workspace=workspace,
            user=create_user,
            session_id=chat,
            tool="create_module",
            arguments={"name": "Alpha"},
            edited_arguments={"name": "Alpha (edited)"},
            status=CopilotProposal.STATUS_APPLIED,
            result={"id": "mod-1", "name": "Alpha"},
            expires_at=timezone.now(),
            decided_at=timezone.now(),
        )
        assert str(proposal.id) == "11111111-1111-1111-1111-111111111111"

        body = session_client.get(export_url(workspace, chat)).content.decode()
        assert "`create_module` — applied" in body
        assert "Edited arguments (what actually ran)" in body
        assert '"Alpha (edited)"' in body
        assert '"mod-1"' in body

    @pytest.mark.django_db
    def test_export_reports_a_rejected_card(self, session_client, create_user, chat, workspace):
        CopilotProposal.objects.create(
            workspace=workspace,
            user=create_user,
            session_id=chat,
            id="11111111-1111-1111-1111-111111111111",
            tool="create_module",
            status=CopilotProposal.STATUS_REJECTED,
            expires_at=timezone.now(),
        )
        body = session_client.get(export_url(workspace, chat)).content.decode()
        assert "`create_module` — rejected" in body

    @pytest.mark.django_db
    def test_export_includes_what_the_model_was_given(self, session_client, chat, workspace):
        """The summary and screen context the model saw travel with the turn."""
        message = CopilotMessage.objects.filter(session_id=chat, role=CopilotMessage.ROLE_ASSISTANT).first()
        message.turn_meta = {
            "summary": "The user is building the QA project.",
            "screen": [{"type": "module", "id": "m1", "title": "Alpha"}],
        }
        message.save(update_fields=["turn_meta"])

        body = session_client.get(export_url(workspace, chat)).content.decode()
        assert "Conversation summary the model was given" in body
        assert "The user is building the QA project." in body
        assert "Screen context the model was given" in body
        assert '"title": "Alpha"' in body

    @pytest.mark.django_db
    def test_export_survives_content_with_code_fences(self, session_client, create_user, workspace, session_url):
        """A message containing ``` must not break the transcript's own fences."""
        session_client.force_authenticate(user=create_user)
        session_client.put(
            session_url,
            {"messages": [{"role": "user", "content": "show me a ```python\nprint(1)\n``` block"}]},
            format="json",
        )
        session_id = session_client.get(session_url).data["session_id"]
        body = session_client.get(export_url(workspace, session_id)).content.decode()
        assert "print(1)" in body

    @pytest.mark.django_db
    def test_export_of_an_empty_chat(self, session_client, create_user, workspace):
        session_client.force_authenticate(user=create_user)
        session = CopilotSession.objects.create(workspace=workspace, user=create_user)
        response = session_client.get(export_url(workspace, session.id))
        assert response.status_code == status.HTTP_200_OK
        assert "no messages" in response.content.decode()

    @pytest.mark.django_db
    def test_export_unknown_session_is_not_found(self, session_client, create_user, workspace):
        session_client.force_authenticate(user=create_user)
        unknown = "00000000-0000-0000-0000-000000000000"
        response = session_client.get(export_url(workspace, unknown))
        assert response.status_code == status.HTTP_404_NOT_FOUND

    @pytest.mark.django_db
    def test_export_of_another_users_chat_is_not_found(self, session_client, create_user, chat, workspace):
        from plane.db.models import User, WorkspaceMember

        other = User.objects.create(email="copilot-export-other@example.com", username="copilotexportother")
        WorkspaceMember.objects.create(workspace=workspace, member=other, role=20, is_active=True)

        session_client.force_authenticate(user=other)
        response = session_client.get(export_url(workspace, chat))
        assert response.status_code == status.HTTP_404_NOT_FOUND

    @pytest.mark.django_db
    def test_export_uses_the_users_title(self, session_client, chat, workspace):
        CopilotSession.objects.filter(pk=chat).update(custom_title="Renamed by the user")
        body = session_client.get(export_url(workspace, chat)).content.decode()
        assert body.startswith("# Copilot chat: Renamed by the user")
