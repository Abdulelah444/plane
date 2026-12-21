# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Copilot resume endpoint contract.

The resume endpoint settles a whole turn in one request: ``decision.outcomes``
says per card whether it was approved, rejected or skipped. The server executes
only the approved subset (re-checking the workspace permission and writing the
audit entry per action), streams a per-card ``card_status`` event before the
model continuation, and hands the enriched decision to ``resume_turn``.
"""

import json
import re

import pytest
from django.urls import reverse
from rest_framework import status

from plane.app.views import ai_copilot as view_module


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


def _make_turn(actions):
    return {"id": "assistant-1", "content": "Cards:", "actions": actions, "tool_results": []}


# Three proposed writes: approve one, reject one, skip one.
ACTIONS = [
    {"id": "call_1", "tool": "create_module", "arguments": {"name": "A"}},
    {"id": "call_2", "tool": "create_work_item", "arguments": {"name": "B"}},
    {"id": "call_3", "tool": "create_page", "arguments": {"name": "C"}},
]


@pytest.mark.contract
class TestCopilotResumeEndpoint:
    def _patch(self, monkeypatch, *, execute_result=None, disabled_tools=None):
        """Patch the view's collaborators; returns a call recorder dict."""
        recorder = {"executed": [], "logged": [], "resume": {}}

        monkeypatch.setattr(view_module, "require_personal_provider", lambda user, task=None: object())

        def fake_execute(user, slug, tool, args):
            recorder["executed"].append((tool, args))
            return execute_result if execute_result is not None else {"id": "created"}

        monkeypatch.setattr(view_module, "execute_action", fake_execute)
        monkeypatch.setattr(view_module, "is_destructive", lambda tool: False)
        monkeypatch.setattr(view_module, "disabled_tools_for", lambda workspace: disabled_tools or set())

        def fake_log(user, slug, tool, *, kind, args=None, result=None, entity=None, entity_id=None, action_id=None):
            recorder["logged"].append((tool, kind, args, result))

        monkeypatch.setattr(view_module, "log_copilot_action", fake_log)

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
        ):
            recorder["resume"] = {"turn": turn, "decision": decision, "disabled_tools": disabled_tools}
            yield {"type": "text_delta", "text": "Done."}
            yield {"type": "done", "proposed": []}

        monkeypatch.setattr(view_module, "resume_turn", fake_resume_turn)
        return recorder

    def _post(self, session_client, workspace, actions, outcomes):
        return session_client.post(
            reverse("copilot-resume", kwargs={"slug": workspace.slug}),
            {
                "messages": [{"role": "user", "content": "do things"}],
                "turn": _make_turn(actions),
                "decision": {"outcomes": outcomes},
            },
            format="json",
        )

    @pytest.mark.django_db
    def test_executes_only_the_approved_subset(self, session_client, create_user, workspace, monkeypatch):
        """One request settles three cards; only the approved write executes."""
        recorder = self._patch(monkeypatch)

        response = self._post(
            session_client,
            workspace,
            ACTIONS,
            [
                {"id": "call_1", "approved": True},
                {"id": "call_2", "rejected": True, "note": "not needed"},
                {"id": "call_3", "skipped": True},
            ],
        )

        assert response.status_code == status.HTTP_200_OK
        events = _sse_events(response)

        # The approved subset is exactly one execution, with its own arguments.
        assert [(tool, args["name"]) for tool, args in recorder["executed"]] == [("create_module", "A")]

        # A per-card status event streams for each *executed* write, ahead of text.
        card_status = [e for e in events if e["type"] == "card_status"]
        assert card_status == [
            {"type": "card_status", "id": "call_1", "status": "applied", "result": {"id": "created"}}
        ]
        assert events[0]["type"] == "card_status"
        assert [e["type"] for e in events] == ["card_status", "text_delta", "done"]

        # The model-facing decision carries each outcome, with the result attached.
        outcomes = recorder["resume"]["decision"]["outcomes"]
        assert {(o["id"], "result" in o, o.get("approved")) for o in outcomes} == {
            ("call_1", True, True),
            ("call_2", False, None),
            ("call_3", False, None),
        }

    @pytest.mark.django_db
    def test_rejected_and_skipped_cards_never_execute(self, session_client, create_user, workspace, monkeypatch):
        recorder = self._patch(monkeypatch)

        response = self._post(
            session_client,
            workspace,
            ACTIONS,
            [
                {"id": "call_1", "rejected": True, "note": "no"},
                {"id": "call_2", "skipped": True},
                {"id": "call_3", "rejected": True},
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

        response = self._post(
            session_client,
            workspace,
            [ACTIONS[0]],
            [{"id": "call_1", "approved": True}],
        )

        assert response.status_code == status.HTTP_200_OK
        card_status = [e for e in _sse_events(response) if e["type"] == "card_status"]
        assert card_status == [
            {
                "type": "card_status",
                "id": "call_1",
                "status": "failed",
                "error": "Project not found or access denied",
                "result": {"error": "Project not found or access denied"},
            }
        ]

    @pytest.mark.django_db
    def test_disabled_tool_is_not_executed_but_reported(self, session_client, create_user, workspace, monkeypatch):
        recorder = self._patch(monkeypatch, disabled_tools={"create_module"})

        response = self._post(
            session_client,
            workspace,
            [ACTIONS[0]],
            [{"id": "call_1", "approved": True}],
        )

        assert response.status_code == status.HTTP_200_OK
        assert recorder["executed"] == []  # permission re-check refused it before execution
        card_status = [e for e in _sse_events(response) if e["type"] == "card_status"]
        assert card_status == [
            {
                "type": "card_status",
                "id": "call_1",
                "status": "failed",
                "error": "This action is disabled in workspace settings.",
                "result": {"error": "This action is disabled in workspace settings."},
            }
        ]

    @pytest.mark.django_db
    def test_executed_action_is_audited(self, session_client, create_user, workspace, monkeypatch):
        recorder = self._patch(monkeypatch)

        response = self._post(
            session_client,
            workspace,
            [ACTIONS[0]],
            [{"id": "call_1", "approved": True}],
        )

        assert response.status_code == status.HTTP_200_OK
        assert [entry[:2] for entry in recorder["logged"]] == [("create_module", "write")]

    @pytest.mark.django_db
    def test_card_editable_keys_are_applied_from_the_override(
        self, session_client, create_user, workspace, monkeypatch
    ):
        """The card-edited fields win, so the user's edits execute, not the original proposal."""
        recorder = self._patch(monkeypatch)

        action = {
            "id": "call_1",
            "tool": "update_work_items",
            "arguments": {
                "project_id": "real-project",
                "identifiers": ["TENANCY-1"],
                "priority": "low",
            },
        }
        response = self._post(
            session_client,
            workspace,
            [action],
            [{"id": "call_1", "approved": True, "arguments": {"priority": "high"}}],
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

        action = {
            "id": "call_1",
            "tool": "create_work_items",
            "arguments": {
                "project_id": "real-project",
                "source_identifier": "TENANCY-4",
                "mode": "separate",
                "items": [{"name": "One"}],
            },
        }
        response = self._post(
            session_client,
            workspace,
            [action],
            [
                {
                    "id": "call_1",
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

        response = self._post(
            session_client,
            workspace,
            [{"id": "call_1", "tool": "create_page", "arguments": {"name": "C"}}],
            [{"id": "call_1", "approved": True, "arguments": {"name": "Edited C", "project_id": "evil"}}],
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
    def test_resend_of_same_decision_does_not_re_execute(self, session_client, create_user, workspace, monkeypatch):
        """A re-sent decision (double-click / retry) skips an already-executed action.

        The audit log records the tool-call id of every executed action, so a
        second resume request carrying the same approved id replays the stored
        result instead of running the write again.
        """
        executed = []

        monkeypatch.setattr(view_module, "require_personal_provider", lambda user, task=None: object())
        monkeypatch.setattr(view_module, "is_destructive", lambda tool: False)
        monkeypatch.setattr(view_module, "disabled_tools_for", lambda workspace: set())

        def fake_execute(user, slug, tool, args):
            executed.append((tool, args))
            return {"id": "created", "identifier": "TENANCY-1"}

        monkeypatch.setattr(view_module, "execute_action", fake_execute)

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
        ):
            yield {"type": "text_delta", "text": "Done."}
            yield {"type": "done", "proposed": []}

        monkeypatch.setattr(view_module, "resume_turn", fake_resume_turn)

        outcomes = [{"id": "call_1", "approved": True}]
        first = self._post(session_client, workspace, [ACTIONS[0]], outcomes)
        assert first.status_code == status.HTTP_200_OK
        assert len(executed) == 1

        # The identical decision arrives again (a double-click that raced the
        # first response, or the panel's Retry after a dropped stream).
        second = self._post(session_client, workspace, [ACTIONS[0]], outcomes)
        assert second.status_code == status.HTTP_200_OK
        assert len(executed) == 1  # still exactly one execution

        # The replayed card still reports "applied" with the stored result.
        card_status = [e for e in _sse_events(second) if e["type"] == "card_status"]
        assert card_status == [
            {
                "type": "card_status",
                "id": "call_1",
                "status": "applied",
                "result": {"id": "created", "identifier": "TENANCY-1"},
            }
        ]

    @pytest.mark.django_db
    def test_distinct_action_ids_both_execute_across_turns(self, session_client, create_user, workspace, monkeypatch):
        """A later turn with a fresh action id executes, never replayed from turn 1.

        Providers that stream no tool-call id get a unique synthetic id per turn
        (the propose loop mints ``call_<uuid4 hex>``), so turn 2 carries an id
        unlike turn 1's. The idempotency check must be scoped to this request's
        action ids, so turn 2's fresh id still runs even though turn 1's executed
        id — and plenty of unrelated history — sit in the audit log.
        """
        executed = []

        monkeypatch.setattr(view_module, "require_personal_provider", lambda user, task=None: object())
        monkeypatch.setattr(view_module, "is_destructive", lambda tool: False)
        monkeypatch.setattr(view_module, "disabled_tools_for", lambda workspace: set())

        def fake_execute(user, slug, tool, args):
            executed.append((tool, args["name"]))
            return {"id": f"created-{len(executed)}"}

        monkeypatch.setattr(view_module, "execute_action", fake_execute)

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
        ):
            yield {"type": "done", "proposed": []}

        monkeypatch.setattr(view_module, "resume_turn", fake_resume_turn)

        # Turn 1 executes call_1 (the real audit logger records it).
        first = self._post(
            session_client,
            workspace,
            [{"id": "call_1", "tool": "create_module", "arguments": {"name": "A"}}],
            [{"id": "call_1", "approved": True}],
        )
        assert first.status_code == status.HTTP_200_OK

        # Unrelated history: many other action ids this request does not touch.
        from plane.db.models import CopilotAuditLog

        for i in range(50):
            CopilotAuditLog.objects.create(
                workspace=workspace,
                user=create_user,
                tool="create_module",
                kind="write",
                action_id=f"call_other_{i}",
                result={"id": "other"},
            )

        # Turn 2 carries a fresh unique id (what a no-id provider now mints).
        turn_2_action = {
            "id": "call_9f3c2b1a4d5e6f708192a3b4c5d6e7f8",
            "tool": "create_module",
            "arguments": {"name": "B"},
        }
        second = self._post(
            session_client,
            workspace,
            [turn_2_action],
            [{"id": turn_2_action["id"], "approved": True}],
        )
        assert second.status_code == status.HTTP_200_OK

        # Both writes ran: the fresh id in turn 2 was not mistaken for turn 1's.
        assert executed == [("create_module", "A"), ("create_module", "B")]

    @pytest.mark.django_db
    def test_idempotency_lookup_is_scoped_to_request_action_ids(
        self, session_client, create_user, workspace, monkeypatch
    ):
        """The duplicate-run check is one bounded ``IN`` over this request's ids.

        It must not grow with the audit log: whatever the audit log holds, the
        resume endpoint asks about the request's action ids only, never the
        user's whole history.
        """
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        from plane.db.models import CopilotAuditLog

        monkeypatch.setattr(view_module, "require_personal_provider", lambda user, task=None: object())
        monkeypatch.setattr(view_module, "is_destructive", lambda tool: False)
        monkeypatch.setattr(view_module, "disabled_tools_for", lambda workspace: set())
        monkeypatch.setattr(view_module, "execute_action", lambda user, slug, tool, args: {"id": "created"})
        monkeypatch.setattr(view_module, "log_copilot_action", lambda *args, **kwargs: None)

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
        ):
            yield {"type": "done", "proposed": []}

        monkeypatch.setattr(view_module, "resume_turn", fake_resume_turn)

        # Grow the audit log with many unrelated actions for this user.
        for i in range(500):
            CopilotAuditLog.objects.create(
                workspace=workspace,
                user=create_user,
                tool="list_projects",
                kind="read",
                action_id=f"call_other_{i}",
            )

        action = {"id": "call_af3c00000000000000000000000000cd", "tool": "create_module", "arguments": {"name": "B"}}
        with CaptureQueriesContext(connection) as ctx:
            response = self._post(session_client, workspace, [action], [{"id": action["id"], "approved": True}])

        assert response.status_code == status.HTTP_200_OK

        audit_selects = [
            q for q in ctx.captured_queries if "SELECT" in q["sql"] and "copilot_audit_logs" in q["sql"]
        ]
        assert len(audit_selects) == 1
        sql = audit_selects[0]["sql"]

        # The duplicate check filters by ``action_id IN (...)`` — scoped to this
        # request's action ids — rather than a ``> ''`` range over all history.
        match = re.search(r"""["'`]?action_id["'`]?\s*IN \((.*?)\)""", sql)
        assert match is not None, f"expected a scoped IN lookup, got: {sql}"
        in_clause = match.group(1)
        assert action["id"] in in_clause
        # Exactly one action id: the audit log can hold thousands of rows without
        # this query growing to match.
        assert "," not in in_clause
