# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Server-side approval guarantees: proposals are the source of truth.

``decide_proposal`` resolves one resume decision against a ``CopilotProposal``
row under ``select_for_update``. These tests pin the four guarantees the card
promises: a tampered tool/arguments decision cannot redirect the write, a
double approve runs the write once, a reload reports the real status, and an
expired proposal cannot be approved.
"""

from datetime import timedelta
from uuid import uuid4

import pytest
from django.utils import timezone

from plane.app.views.ai import CopilotSessionView
from plane.db.models import CopilotProposal, CopilotSession
from plane.utils import ai_copilot


def _make_proposal(user, workspace, *, tool="create_work_item", arguments=None, expires_at=None):
    session = CopilotSession.objects.create(workspace=workspace, user=user)
    return CopilotProposal.objects.create(
        session=session,
        user=user,
        workspace=workspace,
        tool=tool,
        arguments=arguments if arguments is not None else {"name": "Original", "project_id": str(uuid4())},
        expires_at=expires_at if expires_at is not None else timezone.now() + ai_copilot.PROPOSAL_TTL,
    )


def test_proposal_card_status_mapping():
    assert ai_copilot.proposal_card_status("pending") == "waiting"
    assert ai_copilot.proposal_card_status("applied") == "approved"
    assert ai_copilot.proposal_card_status("failed") == "failed"
    assert ai_copilot.proposal_card_status("rejected") == "rejected"
    assert ai_copilot.proposal_card_status("skipped") == "skipped"
    assert ai_copilot.proposal_card_status("expired") == "expired"
    assert ai_copilot.proposal_card_status(None) == "waiting"


@pytest.mark.django_db
class TestDecideProposal:
    def test_tampered_tool_and_arguments_cannot_redirect_the_write(self, workspace, create_user, monkeypatch):
        """The tool and non-editable arguments come from the proposal, never the client."""
        proposal = _make_proposal(create_user, workspace, arguments={"name": "Original", "project_id": str(uuid4())})
        captured = {}

        def fake_execute(user, slug, tool, args):
            captured["tool"] = tool
            captured["args"] = args
            return {"id": "x", "identifier": "W-1"}

        monkeypatch.setattr(ai_copilot, "execute_action", fake_execute)

        # The client claims a different tool and smuggles non-editable fields.
        outcome = {
            "id": str(proposal.id),
            "approved": True,
            "arguments": {"name": "Tampered", "project_id": "evil", "priority": "high"},
        }
        decided = ai_copilot.decide_proposal(create_user, workspace, str(proposal.id), outcome)

        assert decided["tool"] == "create_work_item"
        assert captured["tool"] == "create_work_item"
        # create_work_item has no editable keys, so every override is ignored.
        assert captured["args"]["name"] == "Original"
        assert captured["args"]["project_id"] == proposal.arguments["project_id"]
        assert decided["status"] == "applied"

    def test_double_approve_runs_the_write_once(self, workspace, create_user, monkeypatch):
        proposal = _make_proposal(create_user, workspace)
        calls = []

        def fake_execute(user, slug, tool, args):
            calls.append(tool)
            return {"id": "x", "identifier": "W-1"}

        monkeypatch.setattr(ai_copilot, "execute_action", fake_execute)

        first = ai_copilot.decide_proposal(
            create_user, workspace, str(proposal.id), {"id": str(proposal.id), "approved": True}
        )
        second = ai_copilot.decide_proposal(
            create_user, workspace, str(proposal.id), {"id": str(proposal.id), "approved": True}
        )

        assert len(calls) == 1
        assert first["status"] == "applied"
        assert second["status"] == "applied"
        assert second["result"] == first["result"]

    def test_expired_proposal_cannot_be_approved(self, workspace, create_user, monkeypatch):
        proposal = _make_proposal(create_user, workspace, expires_at=timezone.now() - timedelta(seconds=1))
        calls = []

        monkeypatch.setattr(ai_copilot, "execute_action", lambda *a, **k: calls.append(1) or {"ok": True})

        decided = ai_copilot.decide_proposal(
            create_user, workspace, str(proposal.id), {"id": str(proposal.id), "approved": True}
        )

        assert decided["status"] == "failed"
        assert "expired" in decided["error"].lower()
        assert calls == []
        proposal.refresh_from_db()
        assert proposal.status == CopilotProposal.STATUS_EXPIRED


@pytest.mark.django_db
class TestReloadShowsTrueStatus:
    def test_applied_proposal_overlays_approved_onto_a_waiting_card(self, workspace, create_user):
        proposal = _make_proposal(create_user, workspace)
        proposal.status = CopilotProposal.STATUS_APPLIED
        proposal.result = {"identifier": "W-1"}
        proposal.save(update_fields=["status", "result"])

        view = CopilotSessionView()
        cards = [
            {
                "id": str(proposal.id),
                "tool": "create_work_item",
                "arguments": proposal.arguments,
                "description": "Create work item",
                "status": "waiting",
            }
        ]
        overlaid = view._overlay_proposals(cards, {str(proposal.id): proposal})

        assert overlaid[0]["status"] == "approved"
        assert overlaid[0]["applied"] is True
        assert overlaid[0]["result"] == {"identifier": "W-1"}

    def test_pending_proposal_overlays_waiting_despite_client_optimism(self, workspace, create_user):
        proposal = _make_proposal(create_user, workspace)

        view = CopilotSessionView()
        cards = [
            {
                "id": str(proposal.id),
                "tool": "create_work_item",
                "arguments": proposal.arguments,
                "description": "Create work item",
                "status": "approved",  # the client optimistically painted approved
            }
        ]
        overlaid = view._overlay_proposals(cards, {str(proposal.id): proposal})

        assert overlaid[0]["status"] == "waiting"
        assert "expires_at" in overlaid[0]