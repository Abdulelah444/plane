# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Plan cards: group a large multi-step turn into one approval.

The grouping decision (``should_group``), the item counter (``count_items``) and
the hard cap (``over_cap``) are pure functions of the proposed actions and the
workspace's thresholds, so they are unit-tested without a database. The plan
execution (``decide_plan``) and undo (``undo_plan``) are tested against the
database, pinning the three acceptance guarantees: a threshold triggers a plan,
a partial untick executes only the ticked steps, and the hard cap rejects with a
clear message.
"""

from datetime import timedelta
from uuid import uuid4

import pytest
from django.utils import timezone

from plane.db.models import CopilotPlan, CopilotProposal, CopilotSession
from plane.utils import ai_copilot
from plane.utils import copilot_plan


def _workspace_with_settings(workspace, **settings):
    workspace.ai_settings = {**(workspace.ai_settings or {}), **settings}
    workspace.save(update_fields=["ai_settings", "updated_at"])
    return workspace


def _make_proposal(user, workspace, *, tool="create_work_item", arguments=None, plan=None):
    session = CopilotSession.objects.filter(user=user, workspace=workspace, is_archived=False).first()
    if session is None:
        session = CopilotSession.objects.create(workspace=workspace, user=user)
    return CopilotProposal.objects.create(
        session=session,
        user=user,
        workspace=workspace,
        tool=tool,
        arguments=arguments if arguments is not None else {"name": "Original", "project_id": str(uuid4())},
        plan=plan,
        expires_at=timezone.now() + ai_copilot.PROPOSAL_TTL,
    )


class TestCountItems:
    def test_single_item_write_counts_one(self):
        assert copilot_plan.count_items("create_work_item", {"name": "X"}) == 1

    def test_items_list_counts_its_length(self):
        assert copilot_plan.count_items("create_work_items", {"items": [{"name": "A"}, {"name": "B"}]}) == 2

    def test_identifiers_list_counts_its_length(self):
        assert copilot_plan.count_items("update_work_items", {"identifiers": ["A", "B", "C"]}) == 3

    def test_non_dict_args_count_one(self):
        assert copilot_plan.count_items("create_work_item", None) == 1


class TestShouldGroup:
    def _actions(self, n, items_per_action=1):
        return [
            {"tool": "create_work_item", "arguments": {"items": [{"name": f"X{i}"} for _ in range(items_per_action)]}}
            for i in range(n)
        ]

    def test_single_card_never_groups(self, workspace):
        assert copilot_plan.should_group(workspace, self._actions(1)) is False

    def test_card_threshold_triggers_a_plan(self, workspace):
        _workspace_with_settings(workspace, plan_threshold_cards=3)
        assert copilot_plan.should_group(workspace, self._actions(3)) is True
        assert copilot_plan.should_group(workspace, self._actions(2)) is False

    def test_item_threshold_triggers_a_plan_with_few_cards(self, workspace):
        _workspace_with_settings(workspace, plan_threshold_cards=3, plan_threshold_items=20)
        # Two cards, but 30 items total: grouped by the item threshold.
        actions = self._actions(2, items_per_action=15)
        assert copilot_plan.should_group(workspace, actions) is True

    def test_default_thresholds(self, workspace):
        # Defaults: 3 cards or 20 items.
        assert copilot_plan.should_group(workspace, self._actions(3)) is True
        assert copilot_plan.should_group(workspace, self._actions(2, items_per_action=10)) is True


class TestOverCap:
    def test_under_cap_passes(self, workspace):
        _workspace_with_settings(workspace, max_items_per_change=500)
        assert copilot_plan.over_cap(workspace, "create_work_items", {"items": [{"name": "A"}] * 10}) is None

    def test_over_cap_rejects_with_a_clear_message(self, workspace):
        _workspace_with_settings(workspace, max_items_per_change=5)
        message = copilot_plan.over_cap(workspace, "create_work_items", {"items": [{"name": "A"}] * 6})
        assert message is not None
        assert "6 items" in message
        assert "limit of 5" in message

    def test_default_cap_is_500(self, workspace):
        assert copilot_plan.over_cap(workspace, "create_work_items", {"items": [{"name": "A"}] * 500}) is None
        assert copilot_plan.over_cap(workspace, "create_work_items", {"items": [{"name": "A"}] * 501}) is not None


@pytest.mark.django_db
class TestDecidePlan:
    def _plan(self, user, workspace, proposals):
        session = proposals[0].session
        plan = CopilotPlan.objects.create(
            session=session,
            user=user,
            workspace=workspace,
            step_ids=[str(p.id) for p in proposals],
            total={"items": len(proposals), "steps": len(proposals)},
            expires_at=timezone.now() + ai_copilot.PROPOSAL_TTL,
        )
        for p in proposals:
            p.plan = plan
            p.save(update_fields=["plan", "updated_at"])
        return plan

    def test_partial_untick_executes_only_ticked_steps(self, workspace, create_user, monkeypatch):
        """A plan with one unticked step runs only the ticked steps, in order."""
        p1 = _make_proposal(create_user, workspace, tool="create_work_item", arguments={"name": "A"})
        p2 = _make_proposal(create_user, workspace, tool="create_work_item", arguments={"name": "B"})
        p3 = _make_proposal(create_user, workspace, tool="create_work_item", arguments={"name": "C"})
        plan = self._plan(create_user, workspace, [p1, p2, p3])

        executed = []

        def fake_execute(user, slug, tool, args):
            executed.append(args.get("name"))
            return {"id": "x", "identifier": "W-1"}

        monkeypatch.setattr(ai_copilot, "execute_action", fake_execute)

        decision = {
            "plan_id": str(plan.id),
            "outcomes": [
                {"id": str(p1.id), "approved": True},
                {"id": str(p2.id), "skipped": True},  # unticked
                {"id": str(p3.id), "approved": True},
            ],
        }
        result = ai_copilot.decide_plan(create_user, workspace, str(plan.id), decision)

        assert result["status"] == "applied"
        assert executed == ["A", "C"]
        statuses = {r["id"]: r["status"] for r in result["results"]}
        assert statuses[str(p1.id)] == "applied"
        assert statuses[str(p2.id)] == "skipped"
        assert statuses[str(p3.id)] == "applied"

    def test_stops_at_first_failing_step(self, workspace, create_user, monkeypatch):
        """A failing step stops the run; later steps are left un-applied."""
        p1 = _make_proposal(create_user, workspace, tool="create_work_item", arguments={"name": "A"})
        p2 = _make_proposal(create_user, workspace, tool="create_work_item", arguments={"name": "B"})
        p3 = _make_proposal(create_user, workspace, tool="create_work_item", arguments={"name": "C"})
        plan = self._plan(create_user, workspace, [p1, p2, p3])

        executed = []

        def fake_execute(user, slug, tool, args):
            executed.append(args.get("name"))
            if args.get("name") == "B":
                return {"error": "boom"}
            return {"id": "x", "identifier": "W-1"}

        monkeypatch.setattr(ai_copilot, "execute_action", fake_execute)

        decision = {
            "plan_id": str(plan.id),
            "outcomes": [
                {"id": str(p1.id), "approved": True},
                {"id": str(p2.id), "approved": True},
                {"id": str(p3.id), "approved": True},
            ],
        }
        result = ai_copilot.decide_plan(create_user, workspace, str(plan.id), decision)

        assert result["status"] == "failed"
        assert result["failed_at"] == 1
        assert executed == ["A", "B"]  # C never ran
        plan.refresh_from_db()
        assert plan.status == CopilotPlan.STATUS_FAILED

    def test_double_approve_replays_without_rerunning(self, workspace, create_user, monkeypatch):
        p1 = _make_proposal(create_user, workspace, tool="create_work_item", arguments={"name": "A"})
        plan = self._plan(create_user, workspace, [p1])

        calls = []

        def fake_execute(user, slug, tool, args):
            calls.append(args.get("name"))
            return {"id": "x", "identifier": "W-1"}

        monkeypatch.setattr(ai_copilot, "execute_action", fake_execute)

        decision = {"plan_id": str(plan.id), "outcomes": [{"id": str(p1.id), "approved": True}]}
        first = ai_copilot.decide_plan(create_user, workspace, str(plan.id), decision)
        second = ai_copilot.decide_plan(create_user, workspace, str(plan.id), decision)

        assert first["status"] == "applied"
        assert second["status"] == "applied"
        assert second.get("replayed") is True
        assert len(calls) == 1

    def test_expired_plan_cannot_be_approved(self, workspace, create_user, monkeypatch):
        p1 = _make_proposal(create_user, workspace, tool="create_work_item", arguments={"name": "A"})
        plan = self._plan(create_user, workspace, [p1])
        plan.expires_at = timezone.now() - timedelta(seconds=1)
        plan.save(update_fields=["expires_at", "updated_at"])

        calls = []
        monkeypatch.setattr(ai_copilot, "execute_action", lambda *a, **k: calls.append(1) or {"ok": True})

        decision = {"plan_id": str(plan.id), "outcomes": [{"id": str(p1.id), "approved": True}]}
        result = ai_copilot.decide_plan(create_user, workspace, str(plan.id), decision)

        assert result["status"] == "expired"
        assert calls == []


@pytest.mark.django_db
class TestUndoPlan:
    def test_undo_covers_the_whole_plan_in_reverse(self, workspace, create_user, monkeypatch):
        p1 = _make_proposal(create_user, workspace, tool="create_work_item", arguments={"name": "A"})
        p2 = _make_proposal(create_user, workspace, tool="create_work_item", arguments={"name": "B"})
        plan = CopilotPlan.objects.create(
            session=p1.session,
            user=create_user,
            workspace=workspace,
            step_ids=[str(p1.id), str(p2.id)],
            total={"items": 2, "steps": 2},
            expires_at=timezone.now() + ai_copilot.PROPOSAL_TTL,
        )
        for p in (p1, p2):
            p.plan = plan
            p.status = CopilotProposal.STATUS_APPLIED
            p.undo_plan = {"undoable": True, "steps": [{"op": "noop"}]}
            p.save(update_fields=["plan", "status", "undo_plan", "updated_at"])

        undone = []

        def fake_undo(user, workspace, proposal_id, mode="default"):
            undone.append(proposal_id)
            return {"status": "undone"}

        monkeypatch.setattr(ai_copilot, "undo_proposal", fake_undo)

        result = ai_copilot.undo_plan(create_user, workspace, str(plan.id))

        assert result["status"] == "undone"
        assert result["undone"] == 2
        # Reverse order: p2 first, then p1.
        assert undone == [str(p2.id), str(p1.id)]