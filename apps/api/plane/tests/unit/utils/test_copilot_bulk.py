# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""All-or-nothing bulk writes and scope-drift detection.

Two guarantees the mass-edit tools promise: a bulk change either fully applies or
does not apply at all (a forced failure on item 7 of 10 leaves all 10 untouched),
and a scope-based write is re-checked at execution so a stale preview that no
longer matches the live count asks again instead of silently applying.
"""

import pytest
from django.core.exceptions import ValidationError

from plane.db.models import Issue, Project, ProjectMember, State
from plane.utils import ai_copilot
from plane.utils.copilot._helpers import _issue_identifier
from plane.utils.copilot.bulk import bulk_apply, scope_drift, scope_snapshot
from plane.utils.copilot.tools.work_items import _execute_update_work_items


@pytest.fixture
def project(workspace, create_user):
    project = Project.objects.create(name="Bulk", identifier="BULK", workspace=workspace)
    ProjectMember.objects.create(workspace=workspace, project=project, member=create_user, role=20, is_active=True)
    return project


def _state(project, name="Backlog", group="backlog"):
    return State.objects.create(name=name, project=project, workspace=project.workspace, group=group, color="#6b7280")


def _issues(project, create_user, state, count, priority="low"):
    return [
        Issue.objects.create(
            project=project,
            workspace=project.workspace,
            name=f"Item {index}",
            state=state,
            priority=priority,
            created_by=create_user,
        )
        for index in range(count)
    ]


@pytest.mark.django_db
class TestBulkApplyAtomicity:
    def test_failure_on_item_7_of_10_leaves_all_10_untouched(self, project, create_user):
        """The first failure rolls the whole batch back, and names the failing item."""
        state = _state(project)
        issues = _issues(project, create_user, state, 10, priority="low")
        failing = issues[6]

        def write(issue):
            if issue.id == failing.id:
                raise RuntimeError("forced failure")
            issue.priority = "high"
            issue.save()

        result = bulk_apply(issues, write, _issue_identifier, "update")

        assert result is not None
        assert result.get("rolled_back") is True
        assert _issue_identifier(failing) in result["error"]
        assert "forced failure" in result["error"]
        for issue in issues:
            issue.refresh_from_db()
            assert issue.priority == "low"

    def test_success_applies_every_item(self, project, create_user):
        state = _state(project)
        issues = _issues(project, create_user, state, 3, priority="low")

        def write(issue):
            issue.priority = "high"
            issue.save()

        assert bulk_apply(issues, write, _issue_identifier, "update") is None
        for issue in issues:
            issue.refresh_from_db()
            assert issue.priority == "high"


@pytest.mark.django_db
class TestUpdateWorkItemsIsAtomic:
    def test_update_work_items_rolls_back_all_on_a_forced_mid_failure(self, project, create_user, monkeypatch):
        """A write tool that fails on the 7th item leaves every item untouched."""
        state = _state(project)
        issues = _issues(project, create_user, state, 10, priority="low")

        original_save = Issue.save

        def failing_save(self, *args, **kwargs):
            if self.sequence_id == 7:
                raise RuntimeError("forced failure")
            return original_save(self, *args, **kwargs)

        monkeypatch.setattr(Issue, "save", failing_save)

        result = _execute_update_work_items(
            create_user,
            project.workspace.slug,
            {"project_id": str(project.id), "identifiers": [str(issue.id) for issue in issues], "priority": "high"},
            project,
            str(project.id),
        )

        assert result.get("error")
        assert result.get("rolled_back") is True
        assert "forced failure" in result["error"]
        for issue in issues:
            issue.refresh_from_db()
            assert issue.priority == "low"


@pytest.mark.django_db
class TestScopeDrift:
    def test_drift_detected_when_the_scope_grows(self, project, create_user):
        state = _state(project)
        _issues(project, create_user, state, 3, priority="low")
        args = {"project_id": str(project.id), "scope": {"priority": "low"}}

        snapshot = scope_snapshot(create_user, project.workspace.slug, args)
        assert snapshot is not None
        assert snapshot["count"] == 3
        assert len(snapshot["ids"]) == 3

        # A fourth item joining the scope after the preview is drift.
        _issues(project, create_user, state, 1, priority="low")
        drift = scope_drift(create_user, project.workspace.slug, args, snapshot)

        assert drift is not None
        assert drift["scope_drift"] is True
        assert drift["expected"] == 3
        assert drift["actual"] == 4
        assert "approve again" in drift["message"].lower()

    def test_no_drift_when_the_scope_is_unchanged(self, project, create_user):
        state = _state(project)
        _issues(project, create_user, state, 3, priority="low")
        args = {"project_id": str(project.id), "scope": {"priority": "low"}}

        snapshot = scope_snapshot(create_user, project.workspace.slug, args)
        assert scope_drift(create_user, project.workspace.slug, args, snapshot) is None

    def test_no_snapshot_without_a_scope(self, project, create_user):
        args = {"project_id": str(project.id), "identifiers": ["a", "b"]}
        assert scope_snapshot(create_user, project.workspace.slug, args) is None


@pytest.mark.django_db
class TestScopeDriftWiring:
    """The decide_proposal path stores the scope at proposal time and re-checks it."""

    def test_create_proposal_records_the_scope_snapshot(self, project, create_user):
        state = _state(project)
        _issues(project, create_user, state, 3, priority="low")

        proposal = ai_copilot.create_proposal(
            create_user,
            project.workspace.slug,
            "update_work_items",
            {"project_id": str(project.id), "scope": {"priority": "low"}, "priority": "high"},
        )

        assert proposal is not None
        assert proposal.preview_diff.get("scope", {}).get("count") == 3

    def test_decide_proposal_refuses_a_scope_that_grew_since_the_card(self, project, create_user, monkeypatch):
        state = _state(project)
        _issues(project, create_user, state, 3, priority="low")
        proposal = ai_copilot.create_proposal(
            create_user,
            project.workspace.slug,
            "update_work_items",
            {"project_id": str(project.id), "scope": {"priority": "low"}, "priority": "high"},
        )

        # A fourth item joins the same scope after the card was shown.
        _issues(project, create_user, state, 1, priority="low")

        calls = []
        monkeypatch.setattr(ai_copilot, "execute_action", lambda *a, **k: calls.append(1) or {"ok": True})

        decided = ai_copilot.decide_proposal(
            create_user,
            project.workspace,
            str(proposal.id),
            {"id": str(proposal.id), "approved": True},
        )

        assert decided["status"] == "failed"
        assert decided["result"]["scope_drift"] is True
        assert decided["result"]["expected"] == 3
        assert decided["result"]["actual"] == 4
        assert calls == []


@pytest.mark.django_db
class TestProposalSurvivesAPreviewFailure:
    """A preview that raises must never abort the proposal: the card still appears.

    The preview is a convenience layered on top of the approval card, so a
    ValidationError from a bad argument, a row that vanished, or any other
    surprise falls back to a plain summary instead of killing the whole turn
    with "The copilot stopped unexpectedly".
    """

    def test_preview_diff_raising_still_creates_the_proposal(self, project, create_user, monkeypatch):
        def exploding_preview(*args, **kwargs):
            raise ValidationError("badly formed hexadecimal UUID string")

        monkeypatch.setattr("plane.utils.copilot_diff.preview_diff", exploding_preview)

        proposal = ai_copilot.create_proposal(
            create_user,
            project.workspace.slug,
            "update_work_items",
            {"project_id": str(project.id), "identifiers": ["BULK-1"], "priority": "high"},
        )

        assert proposal is not None
        assert proposal.tool == "update_work_items"
        assert proposal.preview_diff == {}

    def test_scope_snapshot_raising_still_keeps_the_preview(self, project, create_user, monkeypatch):
        """The scope is optional: its failure leaves the diff and the card intact."""
        state = _state(project)
        _issues(project, create_user, state, 2, priority="low")

        def exploding_scope(*args, **kwargs):
            raise RuntimeError("scope blew up")

        monkeypatch.setattr("plane.utils.copilot.bulk.scope_snapshot", exploding_scope)

        proposal = ai_copilot.create_proposal(
            create_user,
            project.workspace.slug,
            "update_work_items",
            {"project_id": str(project.id), "scope": {"priority": "low"}, "priority": "high"},
        )

        assert proposal is not None
        assert proposal.preview_diff.get("count") == 2
        assert "scope" not in proposal.preview_diff
