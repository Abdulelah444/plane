# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Copilot: project configuration, cross-project moves and export status.

Three gaps this pins down:

* ``update_project`` now edits what the project settings screen edits — the
  identifier (with the app's own validation and error codes), the timezone, the
  active estimate scale, the feature switches, the default state/assignee, the
  project lead and the emoji/icon — with an admin check, a readable diff and an
  undo, and it says on the card that an identifier change renumbers every item.
* ``move_work_items_to_project`` moves items between projects (no route in the
  app does), renumbering them in the target and resolving the links the target
  cannot carry, with a card that lists every old → new identifier and an undo
  that moves everything back.
* ``list_exports`` / ``get_export`` report an export's progress, failure reason
  and whether its download is still live.
"""

import uuid

import pytest
from django.utils import timezone

from plane.db.models import (
    Cycle,
    CycleIssue,
    Estimate,
    ExporterHistory,
    Issue,
    IssueAssignee,
    IssueLabel,
    IssueSequence,
    Label,
    Project,
    ProjectIdentifier,
    ProjectMember,
    State,
    User,
    WorkspaceMember,
)
from plane.utils.ai_copilot import (
    ALL_TOOLS,
    MUTATING_TOOLS,
    READ_TOOLS,
    describe_action,
    execute_action,
    run_read_tool,
)
from plane.utils.copilot_diff import preview_diff
from plane.utils.copilot_undo import apply_plan, build_plan, capture


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def admin(workspace, create_user):
    return create_user


@pytest.fixture
def member(workspace):
    user = User.objects.create(email="proj-member@example.com", username=f"proj-member-{uuid.uuid4().hex[:6]}")
    WorkspaceMember.objects.create(workspace=workspace, member=user, role=15, is_active=True)
    return user


@pytest.fixture
def project(workspace, admin):
    project = Project.objects.create(name="Source", identifier="SRC", workspace=workspace)
    ProjectMember.objects.create(workspace=workspace, project=project, member=admin, role=20, is_active=True)
    return project


@pytest.fixture
def other_project(workspace, admin):
    project = Project.objects.create(name="Other", identifier="OTHR", workspace=workspace)
    ProjectMember.objects.create(workspace=workspace, project=project, member=admin, role=20, is_active=True)
    return project


def _state(project, name="Todo", group="unstarted", the_default=False):
    existing = State.objects.filter(project=project, name=name, deleted_at__isnull=True).first()
    if existing is not None:
        return existing
    return State.objects.create(
        name=name,
        color="#000",
        project=project,
        workspace=project.workspace,
        sequence=1,
        group=group,
        default=the_default,
    )


def _item(project, name="Task", state=None, **kwargs):
    return Issue.objects.create(
        project=project, workspace=project.workspace, name=name, state=state or _state(project, f"S-{name}"), **kwargs
    )


# ---------------------------------------------------------------------------
# 1. update_project: the admin-only configuration fields
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestRegistry:
    def test_the_new_tools_are_registered_in_their_tiers(self):
        assert "move_work_items_to_project" in MUTATING_TOOLS
        assert "update_project" in MUTATING_TOOLS
        for tool in ("list_exports", "get_export"):
            assert tool in READ_TOOLS
            assert tool in ALL_TOOLS


@pytest.mark.contract
class TestUpdateProjectConfig:
    @pytest.mark.django_db
    def test_a_member_is_refused_an_identifier_change(self, workspace, project, member):
        ProjectMember.objects.create(workspace=workspace, project=project, member=member, role=15, is_active=True)
        result = execute_action(
            member, workspace.slug, "update_project", {"project_id": str(project.id), "identifier": "NEWID"}
        )
        assert "error" in result, result
        project.refresh_from_db()
        assert project.identifier == "SRC"

    @pytest.mark.django_db
    def test_a_member_is_refused_an_estimate_change(self, workspace, project, member):
        ProjectMember.objects.create(workspace=workspace, project=project, member=member, role=15, is_active=True)
        estimate = Estimate.objects.create(project=project, workspace=project.workspace, name="Points", type="points")
        result = execute_action(
            member, workspace.slug, "update_project", {"project_id": str(project.id), "estimate_id": str(estimate.id)}
        )
        assert "error" in result, result
        project.refresh_from_db()
        assert project.estimate_id is None

    @pytest.mark.django_db
    def test_an_identifier_clash_surfaces_the_apps_message(self, workspace, project, other_project, admin):
        result = execute_action(
            admin, workspace.slug, "update_project", {"project_id": str(project.id), "identifier": "OTHR"}
        )
        assert "error" in result, result
        assert "PROJECT_IDENTIFIER_ALREADY_EXIST" in str(result)

    @pytest.mark.django_db
    def test_an_identifier_with_special_characters_is_refused_with_the_apps_message(self, workspace, project, admin):
        result = execute_action(
            admin, workspace.slug, "update_project", {"project_id": str(project.id), "identifier": "BAD!ID"}
        )
        assert "error" in result, result
        assert "PROJECT_IDENTIFIER_CANNOT_CONTAIN_SPECIAL_CHARACTERS" in str(result)

    @pytest.mark.django_db
    def test_the_identifier_change_renumbers_every_item_and_says_so(self, workspace, project, admin):
        first = _item(project, "One")
        second = _item(project, "Two")
        ProjectIdentifier.objects.create(name="SRC", project=project, workspace=project.workspace)

        update_args = {"project_id": str(project.id), "identifier": "newp"}
        card = describe_action(admin, workspace.slug, "update_project", update_args)
        assert "SRC → NEWP" in card, card
        assert "every work item's identifier changes" in card

        diff = preview_diff(admin, workspace.slug, "update_project", update_args)
        fields = {row["field"]: row for row in diff["items"][0]["fields"]}
        assert fields["identifier"] == {"field": "identifier", "before": "SRC", "after": "NEWP"}
        assert fields["work items renumbered"]["after"] == "2"

        before = capture(admin, workspace.slug, "update_project", update_args)
        result = execute_action(admin, workspace.slug, "update_project", update_args)
        assert "error" not in result, result
        assert result["identifier"] == "NEWP"
        assert result["renamed_identifier"]["work_items"] == 2

        project.refresh_from_db()
        assert project.identifier == "NEWP"
        assert ProjectIdentifier.objects.get(project=project).name == "NEWP"
        first.refresh_from_db()
        second.refresh_from_db()
        # The number stays; only the project prefix changes.
        assert [first.sequence_id, second.sequence_id] == [1, 2]

        plan = build_plan("update_project", update_args, before, result)
        assert plan["undoable"] is True
        undone = apply_plan(admin, workspace.slug, plan)
        assert "error" not in undone, undone
        project.refresh_from_db()
        assert project.identifier == "SRC"

    @pytest.mark.django_db
    @pytest.mark.parametrize("ref_kind", ["identifier", "lowercase_identifier"])
    def test_the_identifier_as_project_id_does_not_crash_the_preview(self, workspace, project, admin, ref_kind):
        """The model passes "SRC", not the UUID; the before/after rows must still appear.

        ``_project_preview`` looked the project up with a bare
        ``filter(pk=ref)``, so an identifier raised
        ``ValidationError: ['"SRC" is not a valid UUID.']`` and — because
        ``create_proposal`` does not catch it — killed the turn.
        """
        _item(project, "One")
        ref = project.identifier if ref_kind == "identifier" else project.identifier.lower()
        update_args = {"project_id": ref, "identifier": "newp"}

        diff = preview_diff(admin, workspace.slug, "update_project", update_args)

        assert diff["tool"] == "update_project"
        fields = {row["field"]: row for row in diff["items"][0]["fields"]}
        assert fields["identifier"] == {"field": "identifier", "before": "SRC", "after": "NEWP"}
        assert fields["work items renumbered"]["after"] == "1"

        result = execute_action(admin, workspace.slug, "update_project", update_args)
        assert "error" not in result, result
        project.refresh_from_db()
        assert project.identifier == "NEWP"

    @pytest.mark.django_db
    def test_an_unknown_project_id_returns_an_empty_preview(self, workspace, project, admin):
        assert preview_diff(admin, workspace.slug, "update_project", {"project_id": "NOPE", "name": "X"}) == {}

    @pytest.mark.django_db
    def test_configuration_fields_are_applied(self, workspace, project, admin):
        todo = _state(project, "Todo", the_default=True)
        estimate = Estimate.objects.create(project=project, workspace=project.workspace, name="Points", type="points")

        result = execute_action(
            admin,
            workspace.slug,
            "update_project",
            {
                "project_id": str(project.id),
                "timezone": "Europe/London",
                "estimate_id": str(estimate.id),
                "module_view": True,
                "cycle_view": True,
                "page_view": False,
                "intake_view": True,
                "is_time_tracking_enabled": True,
                "default_state_id": str(todo.id),
                "default_assignee_id": str(admin.id),
                "project_lead_id": str(admin.id),
                "emoji": "🚀",
            },
        )
        assert "error" not in result, result
        project.refresh_from_db()
        assert project.timezone == "Europe/London"
        assert project.estimate_id == estimate.id
        assert project.module_view is True
        assert project.cycle_view is True
        assert project.page_view is False
        assert project.intake_view is True
        assert project.is_time_tracking_enabled is True
        assert project.default_state_id == todo.id
        assert project.default_assignee_id == admin.id
        assert project.project_lead_id == admin.id
        assert project.emoji == "🚀"

    @pytest.mark.django_db
    def test_a_state_from_another_project_is_refused(self, workspace, project, other_project, admin):
        foreign = _state(other_project, "Elsewhere")
        result = execute_action(
            admin,
            workspace.slug,
            "update_project",
            {"project_id": str(project.id), "default_state_id": str(foreign.id)},
        )
        assert "error" in result, result

    @pytest.mark.django_db
    def test_an_unknown_timezone_is_refused(self, workspace, project, admin):
        result = execute_action(
            admin, workspace.slug, "update_project", {"project_id": str(project.id), "timezone": "Mars/Olympus"}
        )
        assert "error" in result, result

    @pytest.mark.django_db
    def test_a_project_admin_without_workspace_admin_can_edit(self, workspace, project, member):
        ProjectMember.objects.create(workspace=workspace, project=project, member=member, role=20, is_active=True)
        result = execute_action(
            member, workspace.slug, "update_project", {"project_id": str(project.id), "timezone": "Asia/Tokyo"}
        )
        assert "error" not in result, result
        project.refresh_from_db()
        assert project.timezone == "Asia/Tokyo"


# ---------------------------------------------------------------------------
# 2. move_work_items_to_project
# ---------------------------------------------------------------------------


@pytest.mark.contract
class TestMoveWorkItemsToProject:
    @pytest.mark.django_db
    def test_items_move_renumber_and_keep_their_content(self, workspace, project, other_project, admin):
        source_state = _state(project, "Todo")
        _state(other_project, "Backlog", the_default=True)
        item = _item(project, "Tenancy plan", state=source_state, description_html="<p>Body</p>", priority="high")

        card = describe_action(
            admin,
            workspace.slug,
            "move_work_items_to_project",
            {"project_id": str(project.id), "target_project_id": "OTHR", "identifiers": ["SRC-1"]},
        )
        assert "SRC" in card and "OTHR" in card and "1 work item" in card

        diff = preview_diff(
            admin,
            workspace.slug,
            "move_work_items_to_project",
            {"project_id": str(project.id), "target_project_id": "OTHR", "identifiers": ["SRC-1"]},
        )
        assert diff["items"][0]["fields"][0] == {"field": "identifier", "before": "SRC-1", "after": "OTHR-1"}

        result = execute_action(
            admin,
            workspace.slug,
            "move_work_items_to_project",
            {"project_id": str(project.id), "target_project_id": "OTHR", "identifiers": ["SRC-1"]},
        )
        assert "error" not in result, result
        assert result["count"] == 1
        assert result["moved"][0]["from"] == "SRC-1"
        assert result["moved"][0]["to"] == "OTHR-1"

        item.refresh_from_db()
        assert item.project_id == other_project.id
        assert item.sequence_id == 1
        assert item.name == "Tenancy plan"
        assert item.description_html == "<p>Body</p>"
        assert item.priority == "high"
        # The item lands in the target's default state.
        assert item.state.project_id == other_project.id
        assert IssueSequence.objects.filter(issue=item, project=other_project, sequence=1).exists()

    @pytest.mark.django_db
    def test_renumbering_continues_after_the_targets_last_item(self, workspace, project, other_project, admin):
        _state(other_project, "Backlog", the_default=True)
        for index in range(3):
            _item(other_project, f"Existing {index}")
        item = _item(project, "Mover", state=_state(project, "T"))

        result = execute_action(
            admin,
            workspace.slug,
            "move_work_items_to_project",
            {"project_id": str(project.id), "target_project_id": str(other_project.id), "identifiers": [str(item.id)]},
        )
        assert "error" not in result, result
        item.refresh_from_db()
        assert item.sequence_id == 4

    @pytest.mark.django_db
    def test_links_the_target_cannot_carry_are_dropped_with_a_warning(self, workspace, project, other_project, admin):
        _state(other_project, "Backlog", the_default=True)
        shared_label = Label.objects.create(project=other_project, workspace=workspace, name="Bug", color="#f00")
        Label.objects.create(project=project, workspace=workspace, name="Bug", color="#f00")
        Label.objects.create(project=project, workspace=workspace, name="OnlyHere", color="#0f0")
        cycle_here = Cycle.objects.create(project=project, workspace=workspace, name="Sprint 1", owned_by=admin)
        item = _item(project, "Linked", state=_state(project, "T"))

        here_label = Label.objects.filter(project=project, name="Bug").first()
        only_here = Label.objects.filter(project=project, name="OnlyHere").first()
        IssueLabel.objects.create(issue=item, label=here_label, project=project, workspace=workspace)
        IssueLabel.objects.create(issue=item, label=only_here, project=project, workspace=workspace)
        CycleIssue.objects.create(cycle=cycle_here, issue=item, project=project, workspace=workspace)
        IssueAssignee.objects.create(assignee=admin, issue=item, project=project, workspace=workspace)
        outsider = User.objects.create(email="outsider-move@example.com", username=f"outsider-{uuid.uuid4().hex[:6]}")
        IssueAssignee.objects.create(assignee=outsider, issue=item, project=project, workspace=workspace)

        diff = preview_diff(
            admin,
            workspace.slug,
            "move_work_items_to_project",
            {"project_id": str(project.id), "target_project_id": str(other_project.id), "identifiers": [str(item.id)]},
        )
        assert any("label" in row["after"] for row in diff["items"][0]["fields"])
        assert any("cycle" in row["after"] for row in diff["items"][0]["fields"])

        result = execute_action(
            admin,
            workspace.slug,
            "move_work_items_to_project",
            {"project_id": str(project.id), "target_project_id": str(other_project.id), "identifiers": [str(item.id)]},
        )
        assert "error" not in result, result
        assert result["dropped"]["labels"] == [{"issue": "SRC-1", "label": "OnlyHere"}]
        assert result["dropped"]["cycles"] == [{"issue": "SRC-1", "cycle": "Sprint 1"}]
        assert len(result["dropped"]["assignees"]) == 1

        item.refresh_from_db()
        # The same-named label carried over to the target's own row.
        assert list(
            IssueLabel.objects.filter(issue=item, deleted_at__isnull=True).values_list("label_id", flat=True)
        ) == [shared_label.id]
        assert list(
            IssueAssignee.objects.filter(issue=item, deleted_at__isnull=True).values_list("assignee_id", flat=True)
        ) == [admin.id]

    @pytest.mark.django_db
    def test_the_user_must_be_a_member_of_both_projects(self, workspace, project, other_project, admin, member):
        ProjectMember.objects.create(workspace=workspace, project=project, member=member, role=20, is_active=True)
        item = _item(project, "Mine", state=_state(project, "T"))
        # Member of the source but not of the target.
        result = execute_action(
            member,
            workspace.slug,
            "move_work_items_to_project",
            {"project_id": str(project.id), "target_project_id": str(other_project.id), "identifiers": [str(item.id)]},
        )
        assert "error" in result, result
        item.refresh_from_db()
        assert item.project_id == project.id

    @pytest.mark.django_db
    def test_a_scope_selects_the_items(self, workspace, project, other_project, admin):
        _state(other_project, "Backlog", the_default=True)
        bug = Label.objects.create(project=project, workspace=workspace, name="bug", color="#f00")
        one = _item(project, "Bug one", state=_state(project, "T"))
        two = _item(project, "Bug two", state=_state(project, "T"))
        _item(project, "Clean", state=_state(project, "T"))
        for issue in (one, two):
            IssueLabel.objects.create(issue=issue, label=bug, project=project, workspace=workspace)

        result = execute_action(
            admin,
            workspace.slug,
            "move_work_items_to_project",
            {
                "project_id": str(project.id),
                "target_project_id": str(other_project.id),
                "scope": {"label_ids": [str(bug.id)]},
            },
        )
        assert "error" not in result, result
        assert result["count"] == 2
        assert Issue.objects.filter(project=other_project).count() == 2
        assert Issue.objects.filter(project=project).count() == 1

    @pytest.mark.django_db
    def test_undo_moves_everything_back(self, workspace, project, other_project, admin):
        _state(other_project, "Backlog", the_default=True)
        label = Label.objects.create(project=project, workspace=workspace, name="Bug", color="#f00")
        item = _item(project, "Come back", state=_state(project, "T"))
        IssueLabel.objects.create(issue=item, label=label, project=project, workspace=workspace)
        original_sequence = item.sequence_id
        original_state = item.state_id

        args = {
            "project_id": str(project.id),
            "target_project_id": str(other_project.id),
            "identifiers": [str(item.id)],
        }
        before = capture(admin, workspace.slug, "move_work_items_to_project", args)
        result = execute_action(admin, workspace.slug, "move_work_items_to_project", args)
        assert "error" not in result, result
        after = capture(
            admin, workspace.slug, "move_work_items_to_project", {**args, "_moved_entries": result["resolved"]}
        )
        assert after["items"][0]["project_id"] == str(other_project.id)
        assert after["items"][0]["identifier"] == "OTHR-1"

        plan = build_plan("move_work_items_to_project", args, before, result)
        assert plan["undoable"] is True
        undone = apply_plan(admin, workspace.slug, plan)
        assert "error" not in undone, undone

        item.refresh_from_db()
        assert item.project_id == project.id
        assert item.sequence_id == original_sequence
        assert item.state_id == original_state
        assert list(
            IssueLabel.objects.filter(issue=item, deleted_at__isnull=True).values_list("label_id", flat=True)
        ) == [label.id]

    @pytest.mark.django_db
    def test_moving_into_the_same_project_is_refused(self, workspace, project, admin):
        item = _item(project, "Same", state=_state(project, "T"))
        result = execute_action(
            admin,
            workspace.slug,
            "move_work_items_to_project",
            {"project_id": str(project.id), "target_project_id": str(project.id), "identifiers": [str(item.id)]},
        )
        assert "error" in result, result


@pytest.mark.contract
class TestMoveUndoThroughTheProposalFlow:
    @pytest.mark.django_db
    def test_an_applied_move_can_be_undone(self, workspace, project, other_project, admin, monkeypatch):
        from plane.db.models import CopilotProposal, CopilotSession
        from plane.utils import ai_copilot

        _state(other_project, "Backlog", the_default=True)
        item = _item(project, "Round trip", state=_state(project, "T"))
        session = CopilotSession.objects.create(workspace=workspace, user=admin)
        proposal = CopilotProposal.objects.create(
            session=session,
            user=admin,
            workspace=workspace,
            tool="move_work_items_to_project",
            arguments={
                "project_id": str(project.id),
                "target_project_id": str(other_project.id),
                "identifiers": [str(item.id)],
            },
            expires_at=timezone.now() + ai_copilot.PROPOSAL_TTL,
        )
        # The undo endpoint re-captures the state to diff; that read resolves the
        # source's identifiers again, so carry the moved items the way the
        # apply step does.
        original_capture = ai_copilot.capture

        def _resolving_capture(user, slug, tool, args):
            if tool == "move_work_items_to_project":
                args = ai_copilot.after_snapshot_args(tool, args, proposal.result or {})
            return original_capture(user, slug, tool, args)

        monkeypatch.setattr(ai_copilot, "capture", _resolving_capture)

        decided = ai_copilot.decide_proposal(
            admin, workspace, str(proposal.id), {"id": str(proposal.id), "approved": True}
        )
        assert decided["status"] == "applied", decided
        item.refresh_from_db()
        assert item.project_id == other_project.id

        proposal.refresh_from_db()
        assert proposal.undo_plan.get("undoable") is True
        # The before/after snapshots describe the same item, in two projects.
        assert proposal.before_snapshot["items"][0]["project_id"] == str(project.id)
        assert proposal.after_snapshot["items"][0]["project_id"] == str(other_project.id)

        undone = ai_copilot.undo_proposal(admin, workspace, str(proposal.id))
        assert undone["status"] == "undone", undone
        item.refresh_from_db()
        assert item.project_id == project.id
        assert item.sequence_id == 1


# ---------------------------------------------------------------------------
# 3. Export status
# ---------------------------------------------------------------------------


def _export(workspace, user, **kwargs):
    return ExporterHistory.objects.create(
        workspace=workspace,
        project=[],
        initiated_by=user,
        provider="csv",
        type="issue_exports",
        **kwargs,
    )


@pytest.mark.contract
class TestExportStatus:
    @pytest.mark.django_db
    def test_list_exports_reports_progress_and_reason(self, workspace, admin):
        done = _export(workspace, admin, name="ready.csv", status="completed", url="https://example.com/a.csv")
        failed = _export(workspace, admin, name="broken.csv", status="failed", reason="Storage unavailable")

        result = run_read_tool(admin, workspace.slug, "list_exports", {})
        assert "error" not in result, result
        rows = {row["id"]: row for row in result["exports"]}
        assert rows[str(done.id)]["status"] == "completed"
        assert rows[str(done.id)]["download_available"] is True
        assert rows[str(failed.id)]["status"] == "failed"
        assert rows[str(failed.id)]["reason"] == "Storage unavailable"
        # A signed download URL never reaches the chat.
        assert "url" not in rows[str(done.id)]

    @pytest.mark.django_db
    def test_get_export_explains_the_state(self, workspace, admin):
        failed = _export(workspace, admin, name="broken.csv", status="failed", reason="Storage unavailable")
        result = run_read_tool(admin, workspace.slug, "get_export", {"export_id": str(failed.id)})
        assert "error" not in result, result
        assert result["summary"] == "broken.csv failed: Storage unavailable"

    @pytest.mark.django_db
    def test_a_member_only_sees_their_own_exports(self, workspace, admin, member):
        _export(workspace, admin, name="admin.csv")
        mine = _export(workspace, member, name="mine.csv")
        result = run_read_tool(member, workspace.slug, "list_exports", {})
        assert [row["id"] for row in result["exports"]] == [str(mine.id)]
        assert result["scope"] == "mine"

    @pytest.mark.django_db
    def test_an_admin_sees_the_workspaces_exports(self, workspace, admin, member):
        _export(workspace, admin, name="admin.csv")
        _export(workspace, member, name="mine.csv")
        result = run_read_tool(admin, workspace.slug, "list_exports", {})
        assert result["count"] == 2
        assert result["scope"] == "workspace"

    @pytest.mark.django_db
    def test_a_status_filter(self, workspace, admin):
        _export(workspace, admin, name="a.csv", status="completed")
        _export(workspace, admin, name="b.csv", status="failed")
        result = run_read_tool(admin, workspace.slug, "list_exports", {"status": "failed"})
        assert [row["name"] for row in result["exports"]] == ["b.csv"]

    @pytest.mark.django_db
    def test_an_expired_link_is_called_out(self, workspace, admin):
        export = _export(workspace, admin, name="old.csv", status="completed", url="https://example.com/old.csv")
        ExporterHistory.objects.filter(pk=export.id).update(created_at=timezone.now() - timezone.timedelta(days=30))
        result = run_read_tool(admin, workspace.slug, "get_export", {"export_id": str(export.id)})
        assert result["link_expired"] is True
        assert result["download_available"] is False
