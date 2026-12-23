# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The selection-suggestion endpoints.

``selection-suggestions/`` answers a dropdown, so its contract is shaped by what
the dropdown can survive: an instant list before the model is even asked, a
soft empty list when there is no provider or the switch is off, and one shape
for a pick whether the request was well formed or not. ``selection-picks/``
records why a kind was picked — and must never record the text itself.
"""

import json

import pytest
from django.urls import reverse
from rest_framework import status

from plane.app.views.ai_copilot import _suggestion_context


def _events(response) -> list[dict]:
    body = b"".join(response.streaming_content).decode()
    events = []
    for line in body.splitlines():
        if line.startswith("data: "):
            events.append(json.loads(line[len("data: ") :]))
    return events


@pytest.mark.contract
class TestSelectionSuggestionsEndpoint:
    @pytest.mark.django_db
    def test_instant_suggestions_arrive_before_any_model_call(self, session_client, create_user, workspace):
        session_client.force_authenticate(user=create_user)

        response = session_client.post(
            reverse("copilot-selection-suggestions", kwargs={"slug": workspace.slug}),
            {
                "selection": "the caller is not an admin",
                "context": {"text_kind": "table_cell", "column_label": "Refused when", "row_label": "T2"},
            },
            format="json",
        )

        assert response.status_code == status.HTTP_200_OK
        events = _events(response)
        assert events[0]["type"] == "instant"
        assert "Refused when" in " ".join(item["label"] for item in events[0]["items"])

    @pytest.mark.django_db
    def test_no_provider_still_answers_without_an_error(self, session_client, create_user, workspace):
        """Without a provider the dropdown keeps its instant rows and shows no error."""
        session_client.force_authenticate(user=create_user)

        response = session_client.post(
            reverse("copilot-selection-suggestions", kwargs={"slug": workspace.slug}),
            {"selection": "hello", "context": {"text_kind": "prose"}},
            format="json",
        )

        events = _events(response)
        assert {event["type"] for event in events} <= {"instant", "suggestions", "done"}
        final = next(event for event in events if event["type"] == "suggestions")
        assert final["items"] == []
        assert "provider" in (final["reason"] or "").lower()

    @pytest.mark.django_db
    def test_the_switch_off_sends_nothing_to_the_model(self, session_client, create_user, workspace, mocker):
        from plane.db.models import UserCopilotSettings

        UserCopilotSettings.objects.create(user=create_user, selection_suggestions_enabled=False)
        session_client.force_authenticate(user=create_user)
        stream = mocker.patch("plane.utils.ai_selection_suggestions.stream_suggestions")

        response = session_client.post(
            reverse("copilot-selection-suggestions", kwargs={"slug": workspace.slug}),
            {"selection": "hello"},
            format="json",
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert response.data["code"] == "disabled"
        stream.assert_not_called()

    @pytest.mark.django_db
    def test_context_fields_are_trimmed_to_what_the_prompt_reads(self, session_client, create_user, workspace, mocker):
        """The view keeps the fields the prompt reads and drops everything else."""
        trimmed = _suggestion_context(
            {
                "text_kind": "code",
                "section_key": "requests",
                "unknown_field": "dropped",
                "open_markers": ["Is this final?"],
                "not_a_list": "ignored",
            }
        )

        assert trimmed == {
            "text_kind": "code",
            "section_key": "requests",
            "open_markers": ["Is this final?"],
        }

    @pytest.mark.django_db
    def test_the_trimmed_context_reaches_the_model_call(self, session_client, create_user, workspace, mocker):
        captured = {}

        def fake_stream(provider, *, selection, context, fallback=None):
            captured["context"] = context
            yield {"type": "suggestions", "items": [], "partial": False}
            yield {"type": "done", "usage": None}

        # The provider modules are imported inside the view, so patch the modules
        # themselves; what is under test is the view's own trimming.
        mocker.patch("plane.utils.ai_selection_suggestions.stream_suggestions", side_effect=fake_stream)
        # Imported inside the view, so the stub goes on the calling module's name.
        mocker.patch("plane.app.views.ai_copilot.require_personal_provider", return_value=object())
        mocker.patch("plane.utils.copilot_usage.check_token_budget")
        mocker.patch("plane.utils.copilot_usage.record_copilot_usage")
        session_client.force_authenticate(user=create_user)

        response = session_client.post(
            reverse("copilot-selection-suggestions", kwargs={"slug": workspace.slug}),
            {
                "selection": "x",
                "context": {
                    "text_kind": "code",
                    "section_key": "requests",
                    "unknown_field": "dropped",
                    "open_markers": ["Is this final?"],
                    "not_a_list": "ignored",
                },
            },
            format="json",
        )

        # The stream is lazy: draining it runs the (stubbed) model call.
        assert response.status_code == status.HTTP_200_OK
        events = _events(response)
        assert captured, f"the model was never called: {events}"
        assert captured["context"] == {
            "text_kind": "code",
            "section_key": "requests",
            "open_markers": ["Is this final?"],
        }

    @pytest.mark.django_db
    def test_a_non_member_cannot_ask(self, session_client):
        from plane.db.models import User

        outsider = User.objects.create(
            email="outsider@example.com", username="outsider", first_name="Out", last_name="sider"
        )
        session_client.force_authenticate(user=outsider)

        response = session_client.post(
            reverse("copilot-selection-suggestions", kwargs={"slug": "no-such-workspace"}),
            {"selection": "x"},
            format="json",
        )

        assert response.status_code in (status.HTTP_403_FORBIDDEN, status.HTTP_404_NOT_FOUND)


@pytest.mark.contract
class TestSelectionPicksEndpoint:
    @pytest.mark.django_db
    def test_a_pick_stores_the_kind_and_context_only(self, session_client, create_user, workspace):
        from plane.db.models import CopilotSelectionPick

        session_client.force_authenticate(user=create_user)

        response = session_client.post(
            reverse("copilot-selection-picks", kwargs={"slug": workspace.slug}),
            {"kind": "edit", "text_kind": "table_cell", "section_key": "requests", "label": "secret words"},
            format="json",
        )

        assert response.status_code == status.HTTP_201_CREATED
        pick = CopilotSelectionPick.objects.get(user=create_user)
        assert (pick.kind, pick.text_kind, pick.section_key) == ("edit", "table_cell", "requests")
        # Nothing a person wrote is kept: there is no text column to hold it.
        assert "secret words" not in json.dumps(pick.__dict__, default=str)

    @pytest.mark.django_db
    def test_an_unknown_kind_is_refused(self, session_client, create_user, workspace):
        session_client.force_authenticate(user=create_user)

        response = session_client.post(
            reverse("copilot-selection-picks", kwargs={"slug": workspace.slug}),
            {"kind": "story"},
            format="json",
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST
