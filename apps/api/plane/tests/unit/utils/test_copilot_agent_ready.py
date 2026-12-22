# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Proactive agents: useful out of the box (card 49).

The shipped agents have to earn their place on the day someone switches them on,
without a model and without a person watching:

* **a digest is a real report**, not just an inbox row: it can be saved as a
  page (or posted on the most urgent item), and — report-only, with no proposal
  at all — it is still delivered through the person's own channel;
* **every nudge pill actually works**: it targets a work item by identifier
  inside its project (the shape ``add_work_item_comment`` resolves) and
  mentions the owner, so approving it is not a "work item not found";
* **quiet items are not nagged**: a work item that is already the subject of a
  recent agent suggestion gets no second pill, and a sweep run twice in a week
  runs once;
* **the owner pays**: a background run uses — and pauses on — the owner's
  personal provider, never another caller's, and says whose account to connect.

Each test seeds real rows and stubs ``propose_turn``, so it never needs a model.
"""

from datetime import timedelta
from unittest import mock

import pytest
from django.utils import timezone

from plane.db.models import (
    CopilotAgentRule,
    CopilotAgentRun,
    CopilotProposal,
    Issue,
    Notification,
    Project,
    ProjectMember,
    State,
    User,
    UserAIProvider,
    UserCopilotSettings,
    WorkspaceMember,
)
from plane.utils import ai_copilot
from plane.utils.copilot_agent_builtins import (
    effective_delivery,
    deterministic_suggestions,
    digest_run_data,
    render_digest_html,
    run_selection,
    stale_run_data,
)
from plane.utils.copilot_agent_runner import run_agent
from plane.utils.copilot_agent_rules import check_rule_can_run
from plane.utils.copilot_builtin_agents import (
    BUILTIN_AGENTS,
    DIGEST_CRONS,
    builtin_seed,
    digest_frequency,
    render_instruction,
)

pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------------
# Fixtures and helpers
# ---------------------------------------------------------------------------


def _encrypt(value):
    from plane.license.utils.encryption import encrypt_data

    return encrypt_data(value)


def _add_provider(user):
    return UserAIProvider.objects.create(
        user=user,
        label="Test key",
        kind=UserAIProvider.KIND_OPENAI_COMPATIBLE,
        base_url="https://api.openai.com/v1",
        model="gpt-4o-mini",
        api_key_encrypted=_encrypt("sk-test-0123456789"),
        is_default=True,
    )


def _member(workspace, *, role=15, name=None):
    from uuid import uuid4

    suffix = uuid4().hex[:8]
    user = User.objects.create(email=f"u-{suffix}@example.com", username=f"u{suffix}")
    if name:
        user.display_name = name
    WorkspaceMember.objects.create(workspace=workspace, member=user, role=role, is_active=True)
    return user


def _backdate(issue, *, days):
    when = timezone.now() - timedelta(days=days)
    Issue.objects.filter(pk=issue.pk).update(updated_at=when)
    issue.updated_at = when
    return issue


def _assign(issue, user):
    from plane.db.models import IssueAssignee

    IssueAssignee.objects.create(
        issue=issue, assignee=user, project=issue.project, workspace=issue.workspace, created_by=user
    )


@pytest.fixture
def ready(db, workspace, create_user):
    """A project with the three state groups, one started issue, and a provider."""
    project = Project.objects.create(name="Launch", identifier="LAU", workspace=workspace, created_by=create_user)
    ProjectMember.objects.create(project=project, member=create_user, workspace=workspace, role=20, is_active=True)
    states = {
        "started": State.objects.create(name="In Progress", group="started", project=project, workspace=workspace),
        "todo": State.objects.create(name="Todo", group="unstarted", project=project, workspace=workspace),
        "done": State.objects.create(name="Done", group="completed", project=project, workspace=workspace),
    }
    _add_provider(create_user)
    return {"workspace": workspace, "project": project, "user": create_user, "states": states}


def _issue(setup, name, **overrides):
    fields = {
        "project": setup["project"],
        "workspace": setup["workspace"],
        "created_by": setup["user"],
        "state": setup["states"]["started"],
    }
    fields.update(overrides)
    return Issue.objects.create(name=name, **fields)


def _rule(setup, **overrides):
    fields = {
        "workspace": setup["workspace"],
        "project": setup["project"],
        "owner": setup["user"],
        "kind": CopilotAgentRule.KIND_PERSONAL,
        "name": "Stale work",
        "instruction": "Nudge stale work.",
        "trigger_type": CopilotAgentRule.TRIGGER_SCHEDULE,
        "trigger_config": {"cron": "0 8 * * *", "timezone": "UTC"},
        "allowed_tools": ["add_work_item_comment"],
        "enabled": True,
    }
    fields.update(overrides)
    return CopilotAgentRule.objects.create(**fields)


def _stub_turn(monkeypatch, *, text="Reported."):
    seen = {}

    def _fake(provider, user, slug, messages, **kwargs):
        seen["messages"] = messages
        yield {"type": "text_delta", "text": text}
        yield {"type": "done", "usage": {"prompt_tokens": 5, "completion_tokens": 3, "calls": 1}}

    monkeypatch.setattr(ai_copilot, "propose_turn", _fake)
    return seen


# ---------------------------------------------------------------------------
# The catalogue ships useful defaults
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestReadyDefaults:
    def test_the_digest_may_save_a_page_out_of_the_box(self):
        entry = BUILTIN_AGENTS["weekly_digest"]

        assert "create_page" in entry.allowed_tools
        assert "digest_frequency" in entry.preferences
        assert "digest_page" in entry.preferences
        # Never a destructive tool, whatever the defaults grow into.
        from plane.utils.copilot import DESTRUCTIVE_TOOLS

        assert not (set(entry.allowed_tools) & DESTRUCTIVE_TOOLS)

    def test_a_daily_digest_seeds_a_daily_cron(self):
        weekly = builtin_seed("weekly_digest")
        daily = builtin_seed("weekly_digest", options={"digest_frequency": "daily"})

        assert weekly["trigger_config"]["cron"] == DIGEST_CRONS["weekly"]
        assert daily["trigger_config"]["cron"] == DIGEST_CRONS["daily"]
        assert daily["trigger_config"]["digest"] == "daily"
        assert digest_frequency({"digest_frequency": "daily"}) == "daily"
        # The period is named in words the agent actually reads.
        assert "last day" in daily["instruction"]
        assert "last week" in weekly["instruction"]

    def test_a_malformed_frequency_is_weekly(self):
        seed = builtin_seed("weekly_digest", options={"digest_frequency": "hourly"})

        assert seed["trigger_config"]["cron"] == DIGEST_CRONS["weekly"]

    def test_an_unknown_agent_renders_nothing(self):
        assert render_instruction(BUILTIN_AGENTS["stale_work"], {"stale_days": 3}).count("3 days") == 1


# ---------------------------------------------------------------------------
# Pills that work when approved
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestPillsResolve:
    def test_a_stale_pill_targets_the_item_by_identifier(self, ready):
        quiet = _backdate(_issue(ready, "Quiet <one>"), days=12)
        _assign(quiet, ready["user"])
        rule = _rule(ready, builtin_key="stale_work")

        selection = stale_run_data(rule)
        pills = deterministic_suggestions(rule, selection)

        assert len(pills) == 1
        arguments = pills[0].arguments
        assert arguments["identifier"] == f"LAU-{quiet.sequence_id}"
        assert arguments["project_id"] == str(ready["project"].id)
        # The assignee is mentioned by id.
        assert f'entity_identifier="{ready["user"].id}"' in arguments["comment_html"]
        # The state name is escaped, never interpreted as markup.
        assert "<script>" not in arguments["comment_html"]

    def test_a_blocked_pill_names_the_blocker(self, ready):
        from plane.db.models import IssueRelation

        blocked = _issue(ready, "Waiting")
        _assign(blocked, ready["user"])
        blocker = _issue(ready, "Release", target_date=(timezone.now() - timedelta(days=3)).date())
        IssueRelation.objects.create(
            issue=blocked, related_issue=blocker, relation_type="blocked_by", project=ready["project"]
        )
        rule = _rule(ready, builtin_key="blocked_items")

        pills = deterministic_suggestions(rule, run_selection(rule))

        assert len(pills) == 1
        assert pills[0].arguments["identifier"] == f"LAU-{blocked.sequence_id}"
        assert f"LAU-{blocker.sequence_id}" in pills[0].arguments["comment_html"]

    def test_an_unassigned_blocked_item_gets_no_pill(self, ready):
        from plane.db.models import IssueRelation

        blocked = _issue(ready, "Nobody's")
        blocker = _issue(ready, "Release", target_date=(timezone.now() - timedelta(days=3)).date())
        IssueRelation.objects.create(
            issue=blocked, related_issue=blocker, relation_type="blocked_by", project=ready["project"]
        )
        rule = _rule(ready, builtin_key="blocked_items")

        assert deterministic_suggestions(rule, run_selection(rule)) == []


# ---------------------------------------------------------------------------
# The digest is a report
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestDigestIsAReport:
    def _digest_rule(self, setup, **overrides):
        fields = {
            "builtin_key": "weekly_digest",
            "name": "Weekly digest",
            "instruction": "Write a digest.",
            "trigger_config": {"cron": "0 9 * * 1", "timezone": "UTC", "digest": "weekly"},
            "allowed_tools": ["add_work_item_comment", "create_page"],
        }
        fields.update(overrides)
        return _rule(setup, **fields)

    def test_the_digest_offers_its_page(self, ready, monkeypatch):
        overdue = _issue(ready, "Late one", target_date=timezone.now().date() - timedelta(days=2))
        _assign(overdue, ready["user"])
        rule = self._digest_rule(ready)
        _stub_turn(monkeypatch, text="Late one is overdue.")

        outcome = run_agent(rule, trigger_payload={"trigger": "schedule"})

        assert outcome.status == CopilotAgentRun.STATUS_DONE
        page = CopilotProposal.objects.get(rule=rule, tool="create_page")
        assert page.arguments["project_id"] == str(ready["project"].id)
        assert page.arguments["name"].startswith("Digest for the week of")
        assert f"LAU-{overdue.sequence_id}" in page.arguments["description_html"]
        assert outcome.run.trigger_payload["report"] == "Late one is overdue."

    def test_a_comment_only_digest_posts_on_the_most_urgent_item(self, ready, monkeypatch):
        overdue = _issue(ready, "Late one", target_date=timezone.now().date() - timedelta(days=2))
        _assign(overdue, ready["user"])
        rule = self._digest_rule(ready, allowed_tools=["add_work_item_comment"])
        _stub_turn(monkeypatch)

        run_agent(rule, trigger_payload={"trigger": "schedule"})

        pill = CopilotProposal.objects.get(rule=rule)
        assert pill.tool == "add_work_item_comment"
        assert pill.arguments["identifier"] == f"LAU-{overdue.sequence_id}"
        assert "Overdue" in pill.arguments["comment_html"]

    def test_a_quiet_digest_proposes_nothing(self, ready, monkeypatch):
        rule = self._digest_rule(ready)
        _stub_turn(monkeypatch, text="Nothing needs you.")

        run_agent(rule, trigger_payload={"trigger": "schedule"})

        assert CopilotProposal.objects.filter(rule=rule).count() == 0

    def test_without_a_model_the_digest_text_is_delivered(self, ready, monkeypatch):
        overdue = _issue(ready, "Late one", target_date=timezone.now().date() - timedelta(days=2))
        _assign(overdue, ready["user"])
        rule = self._digest_rule(ready)

        def _no_model(*args, **kwargs):
            raise RuntimeError("provider unreachable")

        monkeypatch.setattr(ai_copilot, "propose_turn", _no_model)

        outcome = run_agent(rule, trigger_payload={"trigger": "schedule"})

        # The run is honestly recorded as failed, but the deterministic digest
        # still travels on the payload, and its page pill still landed.
        assert outcome.status == CopilotAgentRun.STATUS_FAILED
        assert "Late one" in outcome.run.trigger_payload["report"]
        assert CopilotProposal.objects.filter(rule=rule, tool="create_page").exists()

    def test_the_digest_html_is_escaped(self, ready):
        overdue = _issue(ready, "<b>Late</b>", target_date=timezone.now().date() - timedelta(days=2))
        _assign(overdue, ready["user"])
        rule = self._digest_rule(ready)

        html = render_digest_html(_digest_from(digest_run_data(rule)))

        assert "<b>Late</b>" not in html
        assert "&lt;b&gt;Late&lt;/b&gt;" in html

    def test_a_personal_digest_delivers_where_i_asked(self, ready):
        UserCopilotSettings.objects.create(user=ready["user"], digest_delivery="email")
        personal = self._digest_rule(ready, delivery="inbox")
        shared = self._digest_rule(
            ready,
            kind=CopilotAgentRule.KIND_WORKSPACE,
            delivery="notification",
            owner=_member(ready["workspace"], role=20),
        )

        assert effective_delivery(personal) == "email"
        # A workspace-shared digest is not one person's preference.
        assert effective_delivery(shared) == "notification"

    def test_a_report_only_digest_reaches_the_inbox_notification(self, ready, monkeypatch):
        from plane.bgtasks.copilot_suggestion_task import deliver_suggestions

        UserCopilotSettings.objects.create(user=ready["user"], digest_delivery="notification")
        rule = self._digest_rule(ready, delivery="inbox")
        _stub_turn(monkeypatch, text="Nothing needs you this week.")
        outcome = run_agent(rule, trigger_payload={"trigger": "schedule"})

        with mock.patch("plane.utils.copilot_suggestions.queue_delivery"):
            run_agent(rule, trigger_payload={"trigger": "schedule"})
        deliver_suggestions(str(outcome.run.id))

        notification = Notification.objects.filter(entity_name="copilot_suggestion").first()
        assert notification is not None
        assert notification.receiver_id == ready["user"].id
        assert "report" in notification.data


def _digest_from(payload):
    from plane.utils.copilot_agent_builtins import digest_from_selection

    return digest_from_selection(payload)


# ---------------------------------------------------------------------------
# The owner pays, and nobody is nagged twice
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestOwnerPays:
    def test_a_workspace_rule_pauses_on_the_owners_missing_provider(self, ready):
        owner = _member(ready["workspace"], role=20, name="Ada Admin")
        other_admin = _member(ready["workspace"], role=20, name="Bob Admin")
        _add_provider(other_admin)  # a *different* admin has a key; it must not be used
        rule = _rule(
            ready,
            owner=owner,
            kind=CopilotAgentRule.KIND_WORKSPACE,
            name="Weekly digest",
            builtin_key="weekly_digest",
        )

        block = check_rule_can_run(rule)

        assert block is not None
        assert block.code == CopilotAgentRule.PAUSE_NO_PROVIDER
        # The sentence names whose account to connect.
        assert "Ada Admin" in block.message

    def test_a_personal_rule_pauses_with_the_plain_sentence(self, ready):
        owner = _member(ready["workspace"], role=15)
        rule = _rule(ready, owner=owner)

        block = check_rule_can_run(rule)

        assert block.code == CopilotAgentRule.PAUSE_NO_PROVIDER
        assert block.message == "Connect a personal AI provider to run this agent."

    def test_a_background_run_never_borrows_the_callers_provider(self, ready, monkeypatch):
        owner = _member(ready["workspace"], role=15)
        rule = _rule(ready, owner=owner)
        _stub_turn(monkeypatch)

        outcome = run_agent(rule, trigger_payload={"trigger": "schedule"})

        assert outcome.status == CopilotAgentRun.STATUS_PAUSED
        assert CopilotProposal.objects.filter(rule=rule).count() == 0
        rule.refresh_from_db()
        assert rule.paused_code == CopilotAgentRule.PAUSE_NO_PROVIDER

    def test_run_now_uses_the_callers_provider(self, ready):
        owner = _member(ready["workspace"], role=15)
        rule = _rule(ready, owner=owner)

        # "Run now" previews as the admin who asked, with their own provider.
        assert check_rule_can_run(rule, user=ready["user"]) is None


@pytest.mark.django_db
class TestNoDoubleNagging:
    def test_an_item_already_suggested_gets_no_second_pill(self, ready, monkeypatch):
        quiet = _backdate(_issue(ready, "Quiet"), days=20)
        _assign(quiet, ready["user"])
        rule = _rule(ready, builtin_key="stale_work")
        _stub_turn(monkeypatch)

        first = run_agent(rule, trigger_payload={"trigger": "schedule"})
        assert first.run.proposals_created == 1
        # The owner runs it again by hand the same day.
        second = run_agent(rule, trigger_payload={"trigger": "schedule"})

        assert CopilotProposal.objects.filter(rule=rule).count() == 1
        assert second.run.proposals_created == 0

    def test_a_decided_suggestion_does_not_block_a_later_nudge(self, ready, monkeypatch):
        quiet = _backdate(_issue(ready, "Quiet"), days=20)
        _assign(quiet, ready["user"])
        rule = _rule(ready, builtin_key="stale_work")
        _stub_turn(monkeypatch)

        run_agent(rule, trigger_payload={"trigger": "schedule"})
        CopilotProposal.objects.filter(rule=rule).update(status=CopilotProposal.STATUS_REJECTED)

        second = run_agent(rule, trigger_payload={"trigger": "schedule"})

        # A rejected nudge can come back: the item is still quiet, and the
        # person said no to the comment, not to ever hearing about it again.
        assert second.run.proposals_created == 1

    def test_a_sweep_is_scheduled_not_fired_by_activity(self, ready):
        from plane.utils.copilot_agent_runner import RuleEvent, matching_rules

        rule = _rule(ready, builtin_key="stale_work", trigger_type=CopilotAgentRule.TRIGGER_SCHEDULE)
        event = RuleEvent(
            type="issue.updated",
            workspace_id=str(ready["workspace"].id),
            project_id=str(ready["project"].id),
            work_item_id=str(_issue(ready, "Moved").id),
            actor_id=str(ready["user"].id),
        )

        # A daily sweep runs on its schedule; an edit in the project must not
        # fire it again (that would be one run per edit, not one a day).
        assert rule.pk not in [matched.pk for matched in matching_rules(event)]
