# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Copilot resume endpoint contract.

The resume endpoint settles a whole turn in one request: ``decision.outcomes``
says per *proposal* whether it was approved, rejected or skipped. The server
reads the tool and arguments from the stored ``CopilotProposal`` (never the
client's ``turn``), executes only the approved subset under ``select_for_update``
— so a double approve replays the stored result and an expired proposal is
refused — then streams a per-card ``card_status`` event before handing the
enriched decision to ``resume_turn``.
"""

import json

import pytest
from django.urls import reverse
from django.utils import timezone
from rest_framework import status

from plane.app.views import ai_copilot as view_module
from plane.db.models import CopilotProposal, CopilotSession
from plane.utils import ai_copilot


def _sse_events(response):
    """Materialize a streaming SSE response into a list of parsed event dicts."""
    chunks = []
    for chunk in response.streaming_content:
        chunks.append(chunk.encode() if isinstance(chunk, str) else chunk)
    body = b"".join(chunks).decode()
    events = []
    for frame in body.split("\n\n"):
        line = frame.strip()
        if line.startswith("data:"):
            events.append(json.loads(line[len("data:") :].strip()))
    return events


# Three proposed writes, each landing in the database as a pending proposal:
# approve one, reject one, skip one.
ACTIONS = [
    {"tool": "create_module", "arguments": {"name": "A"}},
    {"tool": "create_work_item", "arguments": {"name": "B"}},
    {"tool": "create_page", "arguments": {"name": "C"}},
]


def _make_proposals(workspace, user, actions):
    """Create the pending proposal rows the resume endpoint resolves against."""
    session = CopilotSession.objects.create(workspace=workspace, user=user)
    ids = []
    for action in actions:
        proposal = CopilotProposal.objects.create(
            session=session,
            user=user,
            workspace=workspace,
            tool=action["tool"],
            arguments=action["arguments"],
            expires_at=timezone.now() + ai_copilot.PROPOSAL_TTL,
        )
        ids.append(str(proposal.id))
    return ids


@pytest.mark.contract
class TestCopilotResumeEndpoint:
    def _patch(self, monkeypatch, *, execute_result=None, disabled_tools=None):
        """Patch the view's collaborators; returns a call recorder dict."""
        recorder = {"executed": [], "logged": [], "resume": {}}

        monkeypatch.setattr(view_module, "require_personal_provider", lambda user, task=None: object())

        def fake_execute(user, slug, tool, args):
            recorder["executed"].append((tool, args))
            return execute_result if execute_result is not None else {"id": "created"}

        monkeypatch.setattr(ai_copilot, "execute_action", fake_execute)
        monkeypatch.setattr(ai_copilot, "is_destructive", lambda tool: False)
        monkeypatch.setattr(view_module, "disabled_tools_for", lambda workspace: disabled_tools or set())

        def fake_log(user, slug, tool, *, kind, args=None, result=None, entity=None, entity_id=None, action_id=None):
            recorder["logged"].append((tool, kind))

        monkeypatch.setattr(ai_copilot, "log_copilot_action", fake_log)

        def fake_resume_turn(
            provider,
            user,
            slug,
            messages,
            *,
            context=None,
            disabled_tools=None,
            memory=None,
            turn=None,
            decision=None,
            session_attachments=None,
            session_documents=None,
            summary=None,
            imported_visuals=None,
        ):
            recorder["resume"] = {"turn": turn, "decision": decision, "summary": summary}
            yield {"type": "text_delta", "text": "Done."}
            yield {"type": "done", "proposed": []}

        monkeypatch.setattr(view_module, "resume_turn", fake_resume_turn)
        return recorder

    def _post(self, session_client, workspace, proposal_ids, outcomes):
        return session_client.post(
            reverse("copilot-resume", kwargs={"slug": workspace.slug}),
            {
                "messages": [{"role": "user", "content": "do things"}],
                "turn": {"id": "assistant-1", "content": "Cards:", "actions": [], "tool_results": []},
                "decision": {"outcomes": outcomes},
            },
            format="json",
        )

    @pytest.mark.django_db
    def test_executes_only_the_approved_subset(self, session_client, create_user, workspace, monkeypatch):
        """One request settles three cards; only the approved write executes."""
        recorder = self._patch(monkeypatch)
        ids = _make_proposals(workspace, create_user, ACTIONS)

        response = self._post(
            session_client,
            workspace,
            ids,
            [
                {"id": ids[0], "approved": True},
                {"id": ids[1], "rejected": True, "note": "not needed"},
                {"id": ids[2], "skipped": True},
            ],
        )

        assert response.status_code == status.HTTP_200_OK
        events = _sse_events(response)

        # The approved subset is exactly one execution, with the proposal's arguments.
        assert [(tool, args["name"]) for tool, args in recorder["executed"]] == [("create_module", "A")]

        # A per-card status event streams for each *executed* write, ahead of text.
        card_status = [e for e in events if e["type"] == "card_status"]
        assert card_status == [
            {
                "type": "card_status",
                "id": ids[0],
                "status": "applied",
                "result": {"id": "created"},
                "undoable": True,
            }
        ]
        assert events[0]["type"] == "card_status"
        assert [e["type"] for e in events] == ["card_status", "text_delta", "done"]

        # The model-facing decision carries each outcome, with the result attached.
        outcomes = recorder["resume"]["decision"]["outcomes"]
        assert {(o["id"], "result" in o, o.get("approved")) for o in outcomes} == {
            (ids[0], True, True),
            (ids[1], False, None),
            (ids[2], False, None),
        }

    @pytest.mark.django_db
    def test_rejected_and_skipped_cards_never_execute(self, session_client, create_user, workspace, monkeypatch):
        recorder = self._patch(monkeypatch)
        ids = _make_proposals(workspace, create_user, ACTIONS)

        response = self._post(
            session_client,
            workspace,
            ids,
            [
                {"id": ids[0], "rejected": True, "note": "no"},
                {"id": ids[1], "skipped": True},
                {"id": ids[2], "rejected": True},
            ],
        )

        assert response.status_code == status.HTTP_200_OK
        events = _sse_events(response)
        # Nothing approved → no execution, no card_status events.
        assert recorder["executed"] == []
        assert [e for e in events if e["type"] == "card_status"] == []

    @pytest.mark.django_db
    def test_failed_write_streams_card_status_failed(self, session_client, create_user, workspace, monkeypatch):
        self._patch(monkeypatch, execute_result={"error": "Project not found or access denied"})
        ids = _make_proposals(workspace, create_user, [ACTIONS[0]])

        response = self._post(session_client, workspace, ids, [{"id": ids[0], "approved": True}])

        assert response.status_code == status.HTTP_200_OK
        card_status = [e for e in _sse_events(response) if e["type"] == "card_status"]
        assert card_status == [
            {
                "type": "card_status",
                "id": ids[0],
                "status": "failed",
                "error": "Project not found or access denied",
                "result": {"error": "Project not found or access denied"},
            }
        ]

    @pytest.mark.django_db
    def test_disabled_tool_is_not_executed_but_reported(self, session_client, create_user, workspace, monkeypatch):
        recorder = self._patch(monkeypatch, disabled_tools={"create_module"})
        ids = _make_proposals(workspace, create_user, [ACTIONS[0]])

        response = self._post(session_client, workspace, ids, [{"id": ids[0], "approved": True}])

        assert response.status_code == status.HTTP_200_OK
        assert recorder["executed"] == []  # permission re-check refused it before execution
        card_status = [e for e in _sse_events(response) if e["type"] == "card_status"]
        assert card_status == [
            {
                "type": "card_status",
                "id": ids[0],
                "status": "failed",
                "error": "This action is disabled in workspace settings.",
                "result": {"error": "This action is disabled in workspace settings."},
            }
        ]

    @pytest.mark.django_db
    def test_executed_action_is_audited(self, session_client, create_user, workspace, monkeypatch):
        recorder = self._patch(monkeypatch)
        ids = _make_proposals(workspace, create_user, [ACTIONS[0]])

        response = self._post(session_client, workspace, ids, [{"id": ids[0], "approved": True}])

        assert response.status_code == status.HTTP_200_OK
        assert recorder["logged"] == [("create_module", "write")]

    @pytest.mark.django_db
    def test_card_editable_keys_are_applied_from_the_override(
        self, session_client, create_user, workspace, monkeypatch
    ):
        """The card-edited fields win, so the user's edits execute, not the original proposal."""
        recorder = self._patch(monkeypatch)
        ids = _make_proposals(
            workspace,
            create_user,
            [
                {
                    "tool": "update_work_items",
                    "arguments": {"project_id": "real-project", "identifiers": ["TENANCY-1"], "priority": "low"},
                }
            ],
        )

        response = self._post(
            session_client,
            workspace,
            ids,
            [{"id": ids[0], "approved": True, "arguments": {"priority": "high"}}],
        )

        assert response.status_code == status.HTTP_200_OK
        tool, args = recorder["executed"][0]
        assert tool == "update_work_items"
        # The edited field is picked up...
        assert args["priority"] == "high"
        # ...and the rest of the proposal is preserved, not replaced by the override.
        assert args["project_id"] == "real-project"
        assert args["identifiers"] == ["TENANCY-1"]

    @pytest.mark.django_db
    def test_non_editable_argument_override_is_ignored(self, session_client, create_user, workspace, monkeypatch):
        """A decision cannot swap a field the card never exposes, e.g. project_id."""
        recorder = self._patch(monkeypatch)
        ids = _make_proposals(
            workspace,
            create_user,
            [
                {
                    "tool": "create_work_items",
                    "arguments": {
                        "project_id": "real-project",
                        "source_identifier": "TENANCY-4",
                        "mode": "separate",
                        "items": [{"name": "One"}],
                    },
                }
            ],
        )

        response = self._post(
            session_client,
            workspace,
            ids,
            [
                {
                    "id": ids[0],
                    "approved": True,
                    "arguments": {
                        "project_id": "evil-project",
                        "source_identifier": "EVIL-999",
                        "mode": "sub_items",
                        "items": [{"name": "Two"}],
                    },
                }
            ],
        )

        assert response.status_code == status.HTTP_200_OK
        tool, args = recorder["executed"][0]
        assert tool == "create_work_items"
        # Only the editable keys (mode, items) are taken from the client.
        assert args["project_id"] == "real-project"
        assert args["source_identifier"] == "TENANCY-4"
        assert args["mode"] == "sub_items"
        assert args["items"] == [{"name": "Two"}]

    @pytest.mark.django_db
    def test_tool_without_card_ignores_any_override(self, session_client, create_user, workspace, monkeypatch):
        """Tools with no editable card run the proposal verbatim, whatever the client sends."""
        recorder = self._patch(monkeypatch)
        ids = _make_proposals(workspace, create_user, [{"tool": "create_page", "arguments": {"name": "C"}}])

        response = self._post(
            session_client,
            workspace,
            ids,
            [{"id": ids[0], "approved": True, "arguments": {"name": "Edited C", "project_id": "evil"}}],
        )

        assert response.status_code == status.HTTP_200_OK
        assert recorder["executed"] == [("create_page", {"name": "C"})]

    @pytest.mark.django_db
    def test_requires_outcomes_list(self, session_client, workspace):
        response = session_client.post(
            reverse("copilot-resume", kwargs={"slug": workspace.slug}),
            {"messages": [{"role": "user", "content": "hi"}], "turn": {}, "decision": {"kind": "approved"}},
            format="json",
        )
        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert "outcomes" in response.data.get("error", "")

    @pytest.mark.django_db
    def test_the_conversation_s_visuals_survive_the_resume(self, session_client, create_user, workspace, monkeypatch):
        """This message keeps the visuals the answer above it drew.

        A resume is stored as its own assistant message. The panel sends the
        conversation's visuals with it, so approving one Place card does not
        erase the diagram the answer showed — and a malformed entry is dropped
        rather than stored.
        """
        recorder = self._patch(monkeypatch)
        captured = {}

        def fake_resume_turn(_provider, _user, _slug, _messages, **kwargs):
            captured.update(kwargs)
            yield {"type": "text_delta", "text": "Done."}
            yield {"type": "done", "proposed": []}

        monkeypatch.setattr(view_module, "resume_turn", fake_resume_turn)

        ids = _make_proposals(workspace, create_user, [ACTIONS[0]])
        response = session_client.post(
            reverse("copilot-resume", kwargs={"slug": workspace.slug}),
            {
                "messages": [{"role": "user", "content": "draw it"}],
                "turn": {"id": "assistant-1", "content": "", "actions": [], "tool_results": []},
                "decision": {"outcomes": [{"id": ids[0], "approved": True}]},
                "imported_visuals": [
                    {"kind": "mermaid", "diagram": "flowchart TD\n  a --> b", "caption": "Flow"},
                    {"kind": "mermaid", "diagram": "this is prose"},
                ],
            },
            format="json",
        )
        assert response.status_code == status.HTTP_200_OK
        assert list(response.streaming_content)
        assert captured["imported_visuals"] == [
            {"kind": "mermaid", "diagram": "flowchart TD\n  a --> b", "caption": "Flow"}
        ]
        assert recorder["executed"]

    @pytest.mark.django_db
    def test_resend_of_same_decision_does_not_re_execute(self, session_client, create_user, workspace, monkeypatch):
        """A re-sent decision replays the stored result instead of re-running."""
        executed = []

        monkeypatch.setattr(view_module, "require_personal_provider", lambda user, task=None: object())
        monkeypatch.setattr(ai_copilot, "is_destructive", lambda tool: False)
        monkeypatch.setattr(view_module, "disabled_tools_for", lambda workspace: set())

        def fake_execute(user, slug, tool, args):
            executed.append((tool, args))
            return {"id": "created", "identifier": "TENANCY-1"}

        monkeypatch.setattr(ai_copilot, "execute_action", fake_execute)

        def fake_resume_turn(
            provider,
            user,
            slug,
            messages,
            *,
            context=None,
            disabled_tools=None,
            memory=None,
            turn=None,
            decision=None,
            session_attachments=None,
            session_documents=None,
            summary=None,
        ):
            yield {"type": "text_delta", "text": "Done."}
            yield {"type": "done", "proposed": []}

        monkeypatch.setattr(view_module, "resume_turn", fake_resume_turn)

        ids = _make_proposals(workspace, create_user, [ACTIONS[0]])
        outcomes = [{"id": ids[0], "approved": True}]
        first = self._post(session_client, workspace, ids, outcomes)
        assert first.status_code == status.HTTP_200_OK
        assert len(executed) == 1

        # The identical decision arrives again (a double approve).
        second = self._post(session_client, workspace, ids, outcomes)
        assert second.status_code == status.HTTP_200_OK
        assert len(executed) == 1  # still exactly one execution

        # The replayed card still reports "applied" with the stored result.
        card_status = [e for e in _sse_events(second) if e["type"] == "card_status"]
        assert card_status == [
            {
                "type": "card_status",
                "id": ids[0],
                "status": "applied",
                "result": {"id": "created", "identifier": "TENANCY-1"},
                "undoable": True,
            }
        ]

    @pytest.mark.django_db
    def test_distinct_proposals_both_execute(self, session_client, create_user, workspace, monkeypatch):
        """Two different proposals are independent: both run when both are approved."""
        executed = []

        monkeypatch.setattr(view_module, "require_personal_provider", lambda user, task=None: object())
        monkeypatch.setattr(ai_copilot, "is_destructive", lambda tool: False)
        monkeypatch.setattr(view_module, "disabled_tools_for", lambda workspace: set())

        def fake_execute(user, slug, tool, args):
            executed.append((tool, args["name"]))
            return {"id": f"created-{len(executed)}"}

        monkeypatch.setattr(ai_copilot, "execute_action", fake_execute)
        monkeypatch.setattr(
            view_module,
            "resume_turn",
            lambda *a, **k: iter([{"type": "done", "proposed": []}]),
        )

        ids = _make_proposals(
            workspace,
            create_user,
            [
                {"tool": "create_module", "arguments": {"name": "A"}},
                {"tool": "create_module", "arguments": {"name": "B"}},
            ],
        )
        first = self._post(session_client, workspace, ids, [{"id": ids[0], "approved": True}])
        assert first.status_code == status.HTTP_200_OK
        second = self._post(session_client, workspace, ids, [{"id": ids[1], "approved": True}])
        assert second.status_code == status.HTTP_200_OK

        assert executed == [("create_module", "A"), ("create_module", "B")]

    @pytest.mark.django_db
    def test_proposal_lookup_is_scoped_to_user_and_workspace(
        self, session_client, create_user, workspace, monkeypatch
    ):
        """Another user's proposal id cannot be executed through this endpoint."""
        from plane.db.models import User, Workspace

        recorder = self._patch(monkeypatch)
        ids = _make_proposals(workspace, create_user, [ACTIONS[0]])

        other_workspace = Workspace.objects.create(name="Other", owner=create_user, slug="other-workspace")
        other_user = User.objects.create(email="other@example.com", username="other", display_name="Other")
        other_ids = _make_proposals(other_workspace, other_user, [ACTIONS[0]])

        response = self._post(session_client, workspace, ids, [{"id": other_ids[0], "approved": True}])

        assert response.status_code == status.HTTP_200_OK
        assert recorder["executed"] == []  # the foreign proposal id resolved to nothing
        card_status = [e for e in _sse_events(response) if e["type"] == "card_status"]
        assert card_status == [
            {"type": "card_status", "id": other_ids[0], "status": "failed", "error": "Unknown proposal"}
        ]

    @pytest.mark.django_db
    def test_expired_proposal_cannot_be_approved(self, session_client, create_user, workspace, monkeypatch):
        """An expired proposal is refused server-side, even after an explicit approve."""
        recorder = self._patch(monkeypatch)
        expiry = timezone.now() - ai_copilot.PROPOSAL_TTL
        session = CopilotSession.objects.create(workspace=workspace, user=create_user)
        proposal = CopilotProposal.objects.create(
            session=session,
            user=create_user,
            workspace=workspace,
            tool="create_module",
            arguments={"name": "Stale"},
            expires_at=expiry,
        )
        pid = str(proposal.id)

        response = self._post(session_client, workspace, [pid], [{"id": pid, "approved": True}])

        assert response.status_code == status.HTTP_200_OK
        assert recorder["executed"] == []
        card_status = [e for e in _sse_events(response) if e["type"] == "card_status"]
        assert [e["status"] for e in card_status] == ["failed"]
        assert "expired" in card_status[0]["error"].lower()
        proposal.refresh_from_db()
        assert proposal.status == CopilotProposal.STATUS_EXPIRED
    @pytest.mark.django_db
    def test_long_transcript_is_summarised_on_resume_not_dropped(
        self, session_client, create_user, workspace, monkeypatch
    ):
        """A resume with no saved summary summarises the folded turns, like the worker."""
        from types import SimpleNamespace

        from plane.utils import copilot_context

        recorder = self._patch(monkeypatch)
        # A small-window provider so the long transcript gets folded.
        provider = SimpleNamespace(
            api_key="k", base_url="http://localhost:9/v1", model="gpt-4", context_window=32_000
        )
        monkeypatch.setattr(view_module, "require_personal_provider", lambda user, task=None: provider)

        # The summarise step calls the model directly; stub it so no network is
        # touched, and record what it was given.
        summarised = {"calls": 0, "messages": None, "summary": "Earlier: discussed steps 0-80."}

        def fake_summarise(_client, _model, messages, existing_summary="", max_chars=None):
            summarised["calls"] += 1
            summarised["messages"] = messages
            return summarised["summary"]

        monkeypatch.setattr(copilot_context, "summarise_conversation", fake_summarise)

        # 120 long messages: many more than a 32k window fits, and no saved summary.
        messages = [
            {"role": "user" if i % 2 == 0 else "assistant", "content": f"message {i} " + "w " * 1000}
            for i in range(120)
        ]
        # A session with no summary, and one proposal to resume against.
        ids = _make_proposals(workspace, create_user, [ACTIONS[0]])
        session = CopilotSession.objects.filter(user=create_user, workspace=workspace).first()
        session.summary = ""
        session.summary_message_count = 0
        session.save(update_fields=["summary", "summary_message_count"])

        response = session_client.post(
            reverse("copilot-resume", kwargs={"slug": workspace.slug}),
            {
                "messages": messages,
                "turn": {"id": "assistant-1", "content": "", "actions": [], "tool_results": []},
                "decision": {"outcomes": [{"id": ids[0], "approved": True}]},
            },
            format="json",
        )
        assert response.status_code == status.HTTP_200_OK
        assert list(response.streaming_content)

        # The folded turns were summarised, not silently dropped.
        assert summarised["calls"] == 1
        assert summarised["messages"], "nothing was folded into the summary"
        session.refresh_from_db()
        assert session.summary == summarised["summary"]
        assert session.summary_message_count > 0
        # The continuation saw the running summary for the folded turns.
        assert recorder["resume"]["summary"] == summarised["summary"]
