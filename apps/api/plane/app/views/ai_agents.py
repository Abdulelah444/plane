# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The proactive-agent API: rules, their runs, and the approval policy.

* ``CopilotAgentRulesEndpoint`` — list every rule the caller may see and create
  one. A workspace admin creates workspace rules; a member (or admin) creates
  personal rules. Every operation passes through the permission helpers in
  ``plane.utils.copilot_agent_rules``, so the API and the run loop agree on who
  may do what.
* ``CopilotAgentRuleDetailEndpoint`` — read, edit, switch on/off and delete one
  rule.
* ``CopilotAgentRuleRunsEndpoint`` — one rule's run history (the "what did this
  agent do" list).
* ``CopilotAgentSettingsEndpoint`` — the workspace admin's approval policy for
  agent suggestions ("admins only" or "admins and members").

All routes are workspace-scoped. Nothing here starts a run: the run loop and its
scheduler land in the next card, and this card's stored caps (``enabled``,
``daily_token_budget``, ``max_runs_per_hour``) are what that loop enforces.
"""

from django.utils import timezone
from rest_framework import status
from rest_framework.response import Response

from plane.app.permissions import ROLE, allow_permission
from plane.app.serializers import CopilotAgentRuleSerializer, CopilotAgentRunSerializer
from plane.db.models import CopilotAgentRule, CopilotAgentRun, CopilotProposal, User, Workspace
from plane.utils.copilot_agent_runner import AGENTS_ENABLED_KEY, agents_enabled
from plane.utils.copilot_agent_rules import (
    APPROVAL_POLICIES,
    MEMBERS_RULES_KEY,
    approval_policy,
    can_approve_agent_suggestions,
    can_create_personal_rules,
    can_edit_rule,
    can_manage_kind,
    check_rule_can_run,
    effective_copilot_settings,
    is_workspace_admin,
    is_workspace_member,
    members_may_create_personal_rules,
    pause_rule,
    project_is_allowed,
    resume_rule,
    user_agents_settings,
    visible_rules,
)
from plane.utils.copilot_builtin_agents import (
    BUILTIN_AGENTS,
    BUILTIN_AVAILABILITY_KEY,
    DIGEST_DELIVERY_KEY,
    DIGEST_FREQUENCIES,
    DIGEST_TIME_KEY,
    PROJECT_AGENTS_KEY,
    builtin_seed,
    disabled_builtins,
    project_agent_settings,
    project_agents_enabled,
    project_disabled_builtins,
)
from plane.utils.copilot_agent_safety import (
    AGENT_MAX_CONSECUTIVE_FAILURES_KEY,
    AGENT_WORKSPACE_BUDGET_KEY,
    agent_budget,
    agent_tokens_today,
    max_consecutive_failures,
)
from plane.utils.copilot_embedding import SEARCH_BY_MEANING_KEY, search_by_meaning_enabled
from plane.utils.copilot.step_titles import STEP_TITLES_KEY, forget_titles_enabled as step_titles_forget
from plane.utils.version_history import (
    VERSION_HISTORY_LIMIT_KEY,
    history_limit,
    history_limits,
    instance_dedup_window,
    instance_history_limit,
)
from plane.utils.copilot_plan import (
    DEFAULT_MAX_ITEMS_PER_CHANGE,
    DEFAULT_PLAN_THRESHOLD_CARDS,
    DEFAULT_PLAN_THRESHOLD_ITEMS,
    max_items_per_change,
    plan_threshold_cards,
    plan_threshold_items,
)
from plane.utils.copilot_project_settings import (
    PROJECT_COPILOT_KEY,
    PROJECT_INDEX_KEY,
    project_copilot_enabled,
    project_indexed,
)
from plane.utils.copilot_surfaces import (
    COPILOT_SURFACES,
    SURFACE_EXPLANATIONS,
    SURFACES_KEY,
    workspace_surface_overrides,
)
from plane.utils.copilot_usage import (
    USER_TOKEN_BUDGET_KEY,
    WORKSPACE_TOKEN_BUDGET_KEY,
    user_token_budget,
    workspace_token_budget,
)
from plane.utils.exception_logger import log_exception

from .base import BaseAPIView

# Bounds on an admin's agent settings, so a client cannot store a meaningless
# number ("0 tokens a day" or a trillion) that reads as "broken".
MAX_AGENT_DAILY_TOKENS = 100_000_000
MAX_CONSECUTIVE_FAILURES = 50

# Distinguishes "the field was not sent" from "the field was sent as null".
_UNSET = object()


class _ProbeRule:
    """A rule-shaped stand-in for reading a *workspace-level* default.

    ``max_consecutive_failures`` prefers a rule's own override; with no rule at
    hand, this carries an empty trigger config so the workspace value answers.
    """

    trigger_config: dict = {}

    def __init__(self, workspace):
        self.workspace = workspace


def _workspace(slug):
    return Workspace.objects.filter(slug=slug).first()


def _refresh_next_run(rule):
    """Recompute a rule's stored due time after it is saved.

    A schedule rule gets its next due time from its (possibly just edited) cron
    so the every-minute beat task has something to read immediately, and a rule
    whose trigger is no longer a schedule drops the stale one. Best-effort: a
    bad cron leaves ``next_run_at`` empty (the rule then simply does not fire)
    rather than failing the save.
    """
    from plane.utils.copilot_agent_runner import advance_schedule

    if rule.trigger_type != CopilotAgentRule.TRIGGER_SCHEDULE:
        if rule.next_run_at is not None:
            CopilotAgentRule.objects.filter(pk=rule.pk).update(next_run_at=None)
            rule.next_run_at = None
        return
    try:
        advance_schedule(rule)
    except Exception as exc:  # noqa: BLE001
        log_exception(exc)


def _run_context(rules):
    """Serializer context that batches the per-rule run check and last run.

    ``can_run`` costs a provider lookup plus three budget queries per rule, so
    a list of rules would otherwise re-run them in the serializer; the view
    computes each once here. Each rule's newest run is fetched in one query and
    handed to the serializer, so the card can show "last ran …".
    """
    rule_list = list(rules)
    last_runs: dict[str, CopilotAgentRun] = {}
    if rule_list:
        for run in CopilotAgentRun.objects.filter(rule__in=rule_list).order_by("-created_at"):
            last_runs.setdefault(str(run.rule_id), run)
    return {
        "run_blocks": {str(rule.id): check_rule_can_run(rule) for rule in rule_list},
        "last_runs": last_runs,
    }


class CopilotAgentRulesEndpoint(BaseAPIView):
    """List the rules the caller may see, and create a rule.

    ``kind`` in the body decides what is created: ``workspace`` (admins only)
    or ``personal`` (any member). Never trusting a client-supplied kind would
    be safer still, but the two kinds share one collection, so the kind is the
    explicit choice the form makes and ``can_manage_kind`` is the gate.
    """

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER], level="WORKSPACE")
    def get(self, request, slug):
        workspace = _workspace(slug)
        if workspace is None:
            return Response({"error": "Workspace not found"}, status=status.HTTP_404_NOT_FOUND)

        queryset = visible_rules(request.user, workspace).select_related("owner", "project")
        kind = request.query_params.get("kind")
        if kind in (CopilotAgentRule.KIND_WORKSPACE, CopilotAgentRule.KIND_PERSONAL):
            queryset = queryset.filter(kind=kind)
        project_id = request.query_params.get("project")
        if project_id:
            queryset = queryset.filter(project_id=project_id)
        if request.query_params.get("enabled") in ("true", "false"):
            queryset = queryset.filter(enabled=request.query_params.get("enabled") == "true")

        rules = list(queryset)
        context = {"request": request, "workspace": workspace, **_run_context(rules)}
        serializer = CopilotAgentRuleSerializer(rules, many=True, context=context)
        return Response(
            {
                "rules": serializer.data,
                # What this caller may do, so the UI never offers a control the
                # API would refuse. ``can_create_personal`` is false when an
                # admin switched members' personal rules off (admins keep it).
                "permissions": {
                    "can_create_workspace": can_manage_kind(request.user, workspace, CopilotAgentRule.KIND_WORKSPACE),
                    "can_create_personal": can_create_personal_rules(request.user, workspace),
                    "members_can_create_rules": members_may_create_personal_rules(workspace),
                },
            },
            status=status.HTTP_200_OK,
        )

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER], level="WORKSPACE")
    def post(self, request, slug):
        workspace = _workspace(slug)
        if workspace is None:
            return Response({"error": "Workspace not found"}, status=status.HTTP_404_NOT_FOUND)

        kind = request.data.get("kind") or CopilotAgentRule.KIND_PERSONAL
        if kind not in (CopilotAgentRule.KIND_WORKSPACE, CopilotAgentRule.KIND_PERSONAL):
            return Response({"error": "kind must be 'workspace' or 'personal'"}, status=status.HTTP_400_BAD_REQUEST)
        if not can_manage_kind(request.user, workspace, kind):
            if kind == CopilotAgentRule.KIND_PERSONAL and not agents_enabled(workspace):
                message = "Proactive agents are switched off for this workspace."
            elif kind == CopilotAgentRule.KIND_PERSONAL and not members_may_create_personal_rules(workspace):
                message = "A workspace admin has switched off personal agents for members."
            else:
                message = (
                    "Only workspace admins can create workspace rules."
                    if kind == CopilotAgentRule.KIND_WORKSPACE
                    else "You cannot create a rule in this workspace."
                )
            return Response({"error": message, "code": "forbidden"}, status=status.HTTP_403_FORBIDDEN)

        serializer = CopilotAgentRuleSerializer(data=request.data, context={"request": request, "workspace": workspace})
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        project = serializer.validated_data.get("project")
        if not project_is_allowed(request.user, workspace, project):
            return Response(
                {"project_id": "You cannot turn on an agent for a project you cannot access."},
                status=status.HTTP_403_FORBIDDEN,
            )

        rule = serializer.save(workspace=workspace, owner=request.user, kind=kind)
        # A saved rule with a no-provider pause is refused at creation saved
        # *not* paused: the pause is transient state, checked on every trigger.
        rule.paused_code = ""
        rule.paused_reason = ""
        rule.save(update_fields=["paused_code", "paused_reason", "updated_at"])
        _refresh_next_run(rule)

        response_context = {"request": request, "workspace": workspace, **_run_context([rule])}
        return Response(
            CopilotAgentRuleSerializer(rule, context=response_context).data,
            status=status.HTTP_201_CREATED,
        )


class CopilotAgentRuleDetailEndpoint(BaseAPIView):
    """Read, edit, switch on/off and delete one rule."""

    def _rule(self, request, slug, rule_id):
        workspace = _workspace(slug)
        if workspace is None:
            return None, None, Response({"error": "Workspace not found"}, status=status.HTTP_404_NOT_FOUND)
        # Scoped by visibility rather than by can_edit: a member must not even
        # learn that another owner's rule exists (a 403 would confirm the id).
        rule = visible_rules(request.user, workspace).filter(pk=rule_id).select_related("owner", "project").first()
        if rule is None:
            return None, None, Response({"error": "Rule not found"}, status=status.HTTP_404_NOT_FOUND)
        return workspace, rule, None

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER], level="WORKSPACE")
    def get(self, request, slug, rule_id):
        workspace, rule, error = self._rule(request, slug, rule_id)
        if error:
            return error
        context = {"request": request, "workspace": workspace, **_run_context([rule])}
        return Response(CopilotAgentRuleSerializer(rule, context=context).data, status=status.HTTP_200_OK)

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER], level="WORKSPACE")
    def patch(self, request, slug, rule_id):
        workspace, rule, error = self._rule(request, slug, rule_id)
        if error:
            return error
        if not can_edit_rule(request.user, workspace, rule):
            return Response({"error": "Only an admin can edit a workspace rule."}, status=status.HTTP_403_FORBIDDEN)

        # The kind, owner and workspace are fixed for a rule's life: moving a
        # personal rule into the shared list (or the reverse) would silently
        # change who can see it. Delete and create instead. ``pause`` is the
        # card's one Pause/Resume action, so the reason and the switch change
        # together; ``enabled`` stays a plain field for API clients.
        payload = {
            key: value for key, value in request.data.items() if key not in ("kind", "owner", "workspace", "pause")
        }
        pause = request.data.get("pause")
        if pause is not None and not isinstance(pause, bool):
            return Response({"error": "pause must be true or false"}, status=status.HTTP_400_BAD_REQUEST)

        # Raising a project's own switch is a project admin's call; narrowing an
        # existing rule is its owner's (or a workspace admin's).
        if "project_id" in payload and rule.kind == CopilotAgentRule.KIND_PERSONAL:
            from plane.utils.copilot_agent_rules import is_project_admin

            target = payload.get("project_id")
            project = rule.project if target is None else None
            if target is not None:
                from plane.db.models import Project

                project = Project.objects.filter(pk=target, workspace=workspace).first()
            if project is not None and not is_project_admin(request.user, workspace, project):
                return Response(
                    {"project_id": "Only a project admin can turn an agent on for this project."},
                    status=status.HTTP_403_FORBIDDEN,
                )

        serializer = CopilotAgentRuleSerializer(
            rule, data=payload, partial=True, context={"request": request, "workspace": workspace}
        )
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        project = serializer.validated_data.get("project", rule.project)
        if not project_is_allowed(request.user, workspace, project):
            return Response(
                {"project_id": "You cannot turn on an agent for a project you cannot access."},
                status=status.HTTP_403_FORBIDDEN,
            )

        serializer.save()
        _refresh_next_run(rule)
        if pause is True:
            pause_rule(rule, "Paused by hand.")
        elif pause is False:
            resume_rule(rule, request.user)
        else:
            # Re-checking the rule's pause: an edit clears a stale pause, and the
            # response reflects the live reason so the card is never out of date.
            from plane.utils.copilot_agent_rules import apply_pause

            apply_pause(rule, check_rule_can_run(rule))
        context = {"request": request, "workspace": workspace, **_run_context([rule])}
        return Response(CopilotAgentRuleSerializer(rule, context=context).data, status=status.HTTP_200_OK)

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER], level="WORKSPACE")
    def post(self, request, slug, rule_id):
        """Run the agent once as a test ("Run now"): what would it suggest?

        Nothing the test proposes is kept, so nobody has to approve it and the
        inbox never sees it. The run itself is recorded, so the card's history
        shows the test. A rule the workspace or the project has switched off
        reports why it cannot run instead of pretending to.
        """
        return self._run_now(request, slug, rule_id)

    def _run_now(self, request, slug, rule_id):
        """Preview what a rule would suggest right now, without saving anything.

        "Run now" is a test button: it runs the agent as the *caller* — their
        provider, their budget, their permissions — so testing someone else's
        rule never spends their tokens or carries anything out as them. Whatever
        the run proposes is deleted before the response goes out, and the run
        itself is recorded so the card's history shows the test, so the inbox and
        the change history never see it. A rule that cannot run reports why.
        """
        from plane.utils.copilot_agent_runner import run_agent

        workspace, rule, error = self._rule(request, slug, rule_id)
        if error:
            return error
        if not is_workspace_member(request.user, workspace):
            return Response({"error": "You cannot run this agent."}, status=status.HTTP_403_FORBIDDEN)

        block = check_rule_can_run(rule, user=request.user)
        if block is not None and block.kind != "manual":
            # A manual Pause only stops the background loop; a test is still
            # useful to check the instruction before switching it on.
            return Response(
                {"error": block.message, "code": "blocked", "blocked_code": block.code},
                status=status.HTTP_409_CONFLICT,
            )

        outcome = run_agent(rule, events=[], trigger_payload={"trigger": "run_now"}, actor=request.user)
        preview = []
        if outcome.run is not None:
            from django.db import transaction

            from plane.app.serializers import CopilotSuggestionSerializer

            preview = CopilotSuggestionSerializer(
                list(CopilotProposal.objects.filter(run=outcome.run)),
                many=True,
                context={"request": None, "workspace": workspace, "can_decide": False, "snoozed": {}},
            ).data
            # The test is a preview: its proposals are deleted *after* the run's
            # own transaction commits (deleting inside it would be rolled back
            # with the atomic block), so the inbox and the change history never
            # see them and nobody has to approve a test.
            transaction.on_commit(lambda run_id=outcome.run.pk: CopilotProposal.objects.filter(run_id=run_id).delete())
        context = {"request": request, "workspace": workspace, **_run_context([rule])}
        return Response(
            {
                "status": outcome.status,
                "report": outcome.text,
                "suggestions": preview,
                "blocked_reason": outcome.block.message if outcome.block else "",
                "run": CopilotAgentRunSerializer(outcome.run).data if outcome.run else None,
                "rule": CopilotAgentRuleSerializer(rule, context=context).data,
            },
            status=status.HTTP_200_OK,
        )

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER], level="WORKSPACE")
    def delete(self, request, slug, rule_id):
        workspace, rule, error = self._rule(request, slug, rule_id)
        if error:
            return error
        if not can_edit_rule(request.user, workspace, rule):
            return Response({"error": "Only an admin can delete a workspace rule."}, status=status.HTTP_403_FORBIDDEN)
        rule.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class CopilotAgentRuleRunsEndpoint(BaseAPIView):
    """One rule's run history, newest first, paged."""

    DEFAULT_PAGE_SIZE = 20
    MAX_PAGE_SIZE = 100

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER], level="WORKSPACE")
    def get(self, request, slug, rule_id):
        workspace = _workspace(slug)
        if workspace is None:
            return Response({"error": "Workspace not found"}, status=status.HTTP_404_NOT_FOUND)
        rule = visible_rules(request.user, workspace).filter(pk=rule_id).first()
        if rule is None:
            return Response({"error": "Rule not found"}, status=status.HTTP_404_NOT_FOUND)

        try:
            page = max(1, int(request.query_params.get("page", 1)))
            page_size = min(
                self.MAX_PAGE_SIZE, max(1, int(request.query_params.get("page_size", self.DEFAULT_PAGE_SIZE)))
            )
        except (TypeError, ValueError):
            return Response({"error": "page and page_size must be whole numbers"}, status=status.HTTP_400_BAD_REQUEST)

        queryset = CopilotAgentRun.objects.filter(rule=rule).select_related("rule")
        status_filter = request.query_params.get("status")
        if status_filter:
            queryset = queryset.filter(status=status_filter)

        total = queryset.count()
        start = (page - 1) * page_size
        runs = list(queryset.order_by("-created_at")[start : start + page_size])
        return Response(
            {
                "rule_id": str(rule.id),
                "runs": CopilotAgentRunSerializer(runs, many=True).data,
                "total": total,
                "page": page,
                "page_size": page_size,
                "has_more": start + len(runs) < total,
            },
            status=status.HTTP_200_OK,
        )


def _suggestion_row(proposal, user, workspace) -> dict:
    """Respond with one suggestion row after an action (the row updates in place)."""
    from plane.app.serializers import CopilotSuggestionSerializer
    from plane.utils.copilot_suggestions import can_decide_suggestion, snoozed_map

    context = {
        "request": None,
        "workspace": workspace,
        "can_decide": can_decide_suggestion(user, workspace, proposal),
        "snoozed": snoozed_map(user, [proposal]),
    }
    return CopilotSuggestionSerializer(proposal, context=context).data


class CopilotSuggestionsEndpoint(BaseAPIView):
    """The suggestion inbox: the writes proactive agents proposed, and their count.

    ``GET`` lists the caller's suggestions, newest first, paged. ``status=open``
    (the default) shows the live, undecided ones; ``status=done`` the ones a
    person (or the clock) resolved; ``status=all`` both. Filters: ``rule`` (one
    agent), ``tool`` and ``project``. Each row is a proposal card with its rule,
    why it fired and its diff (see ``CopilotSuggestionSerializer``).

    ``GET ?count=1`` answers just the badge number, cheap enough to poll from
    the launcher. The response always includes ``permissions``, so a member
    under "admins only" is shown "waiting for an admin" instead of an Approve
    button the API would refuse.
    """

    DEFAULT_PAGE_SIZE = 20
    MAX_PAGE_SIZE = 100

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER], level="WORKSPACE")
    def get(self, request, slug):
        from plane.utils.copilot_suggestions import (
            SUGGESTION_DONE_STATUSES,
            SUGGESTION_OPEN_STATUSES,
            inbox_permissions,
            pending_suggestion_counts,
            snoozed_map,
            visible_suggestions,
        )

        workspace = _workspace(slug)
        if workspace is None:
            return Response({"error": "Workspace not found"}, status=status.HTTP_404_NOT_FOUND)

        permissions = inbox_permissions(request.user, workspace)
        if request.query_params.get("count") in ("1", "true"):
            return Response(
                {"count": pending_suggestion_counts(request.user, workspace), "permissions": permissions},
                status=status.HTTP_200_OK,
            )

        try:
            page = max(1, int(request.query_params.get("page", 1)))
            page_size = min(
                self.MAX_PAGE_SIZE, max(1, int(request.query_params.get("page_size", self.DEFAULT_PAGE_SIZE)))
            )
        except (TypeError, ValueError):
            return Response({"error": "page and page_size must be whole numbers"}, status=status.HTTP_400_BAD_REQUEST)

        queryset = visible_suggestions(request.user, workspace)
        view = request.query_params.get("status") or "open"
        if view == "open":
            # An open suggestion that has passed its window is expired in fact,
            # not just late: it is shown as done so nobody tries to approve it.
            queryset = queryset.exclude(expires_at__lte=timezone.now()).filter(status__in=SUGGESTION_OPEN_STATUSES)
        elif view == "done":
            queryset = queryset.filter(status__in=SUGGESTION_DONE_STATUSES)
        # ``all`` keeps the whole history.

        rule_id = request.query_params.get("rule")
        if rule_id:
            queryset = queryset.filter(rule_id=rule_id)
        tool = request.query_params.get("tool")
        if tool:
            queryset = queryset.filter(tool=tool)
        project_id = request.query_params.get("project")
        if project_id:
            queryset = queryset.filter(rule__project_id=project_id)

        queryset = queryset.select_related("rule", "run", "user", "workspace")
        total = queryset.count()
        start = (page - 1) * page_size
        rows = list(queryset.order_by("-created_at")[start : start + page_size])

        context = {
            "request": request,
            "workspace": workspace,
            "can_decide": permissions["can_approve"],
            "snoozed": snoozed_map(request.user, rows),
        }
        from plane.app.serializers import CopilotSuggestionSerializer

        return Response(
            {
                "suggestions": CopilotSuggestionSerializer(rows, many=True, context=context).data,
                "total": total,
                "page": page,
                "page_size": page_size,
                "has_more": start + len(rows) < total,
                "permissions": permissions,
                "count": pending_suggestion_counts(request.user, workspace),
            },
            status=status.HTTP_200_OK,
        )


class CopilotSuggestionDecideEndpoint(BaseAPIView):
    """Approve, reject or snooze one agent suggestion from the inbox.

    The suggestion is a pending proposal; a decision goes through the same
    ``decide_proposal`` the chat's resume endpoint uses (card 14), so it is
    locked, idempotent, expiry-checked and undoable exactly like a card approved
    in the panel — the change then appears in the change history (card 26) with
    Undo (card 22). What differs is the gate in front: approving carries out an
    agent's write, so only a user the workspace's ``agent_approval_policy``
    allows may do it (admins always; members only under "admins and members"),
    and the write runs as that user with their own permissions.

    Two actions change nothing on the proposal: ``snooze`` (put the card away
    for this caller only — its decisions are per-person) and ``unsnooze``.
    ``pause_rule`` is a shortcut for the "Pause this rule" button: it switches
    the rule off and records that a person did it.
    """

    SNOOZE_ACTIONS = ("snooze", "unsnooze", "pause_rule")

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER], level="WORKSPACE")
    def post(self, request, slug, proposal_id):
        from plane.utils.ai_copilot import decide_proposal, disabled_tools_for
        from plane.utils.copilot_suggestions import (
            can_decide_suggestion,
            snooze_suggestion,
            unsnooze_suggestion,
        )

        workspace = _workspace(slug)
        if workspace is None:
            return Response({"error": "Workspace not found"}, status=status.HTTP_404_NOT_FOUND)

        proposal = (
            CopilotProposal.objects.filter(pk=proposal_id, workspace=workspace, source="rule", rule__isnull=False)
            .select_related("rule", "run", "user", "workspace")
            .first()
        )
        if proposal is None:
            return Response({"error": "Suggestion not found"}, status=status.HTTP_404_NOT_FOUND)

        action = request.data.get("action")
        if action not in ("approve", "reject", *self.SNOOZE_ACTIONS):
            return Response(
                {"error": f"action must be one of: approve, reject, {', '.join(self.SNOOZE_ACTIONS)}"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Snooze is per person and changes nothing: anyone who can see the row
        # may put it away, even when they cannot decide it.
        if action in ("snooze", "unsnooze"):
            if action == "unsnooze":
                unsnooze_suggestion(request.user, proposal)
            else:
                minutes = request.data.get("minutes")
                if minutes is not None and not isinstance(minutes, int):
                    return Response({"error": "minutes must be a whole number"}, status=status.HTTP_400_BAD_REQUEST)
                snooze_suggestion(request.user, proposal, minutes)
            return Response(
                {"suggestion": _suggestion_row(proposal, request.user, workspace)}, status=status.HTTP_200_OK
            )

        if not can_decide_suggestion(request.user, workspace, proposal):
            if proposal.status != CopilotProposal.STATUS_PENDING:
                message = "This suggestion has already been decided."
            elif not can_approve_agent_suggestions(request.user, workspace):
                message = "Only a workspace admin can approve agent suggestions."
            else:
                message = "You cannot decide this suggestion."
            return Response({"error": message, "code": "forbidden"}, status=status.HTTP_403_FORBIDDEN)

        if action == "pause_rule":
            rule = proposal.rule
            if rule is not None and rule.enabled:
                if not can_edit_rule(request.user, workspace, rule):
                    return Response(
                        {"error": "Only an admin can pause a workspace rule."}, status=status.HTTP_403_FORBIDDEN
                    )
                rule.enabled = False
                rule.paused_code = CopilotAgentRule.PAUSE_DISABLED
                rule.paused_reason = "Paused from the suggestion inbox."
                rule.next_run_at = None
                rule.save(update_fields=["enabled", "paused_code", "paused_reason", "next_run_at", "updated_at"])
            return Response(
                {"suggestion": _suggestion_row(proposal, request.user, workspace), "rule_paused": True},
                status=status.HTTP_200_OK,
            )

        # Approve executes the write as this user; reject records the ruling and
        # never executes. Both go through the shared, locked, idempotent path.
        outcome: dict = {"id": str(proposal.id)}
        if action == "approve":
            outcome["approved"] = True
            edits = request.data.get("arguments")
            if isinstance(edits, dict):
                outcome["arguments"] = edits
        else:
            outcome["rejected"] = True
            note = request.data.get("note")
            if isinstance(note, str) and note.strip():
                outcome["note"] = note.strip()[:1000]

        result = decide_proposal(request.user, workspace, str(proposal.id), outcome, disabled_tools_for(workspace))
        proposal.refresh_from_db()
        return Response(
            {
                "suggestion": _suggestion_row(proposal, request.user, workspace),
                "decision": {
                    "status": result.get("status"),
                    "error": result.get("error"),
                    "undoable": result.get("undoable") is True,
                },
            },
            status=status.HTTP_200_OK,
        )


class CopilotAgentApproversEndpoint(BaseAPIView):
    """Who may approve this rule's suggestions, as a plain list for the UI.

    "Waiting for an admin" is only useful if you can see who the admins are, and
    a rule owner choosing a delivery option wants to know who will be nudged.
    Reading is open to every member; the list is names, not permissions.
    """

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER], level="WORKSPACE")
    def get(self, request, slug):
        from plane.utils.copilot_suggestions import suggestion_recipients

        workspace = _workspace(slug)
        if workspace is None:
            return Response({"error": "Workspace not found"}, status=status.HTTP_404_NOT_FOUND)
        ids = suggestion_recipients(workspace, None)
        from plane.app.serializers.user import UserLiteSerializer

        users = User.objects.filter(pk__in=ids, is_active=True).order_by("first_name", "email")
        return Response(
            {
                "approvers": UserLiteSerializer(users, many=True).data,
                "can_approve": can_approve_agent_suggestions(request.user, workspace),
            },
            status=status.HTTP_200_OK,
        )


class CopilotAgentSettingsEndpoint(BaseAPIView):
    """The workspace admin's decision on who may approve agent suggestions.

    Reading is open to every member (the suggestion inbox needs to know whether
    the caller may approve). Writing is admin-only: it changes what every member
    can carry out on shared data.

    The policy is stored on ``Workspace.ai_settings`` under
    ``agent_approval_policy``. Only the policy key is touched, so a settings
    write here never wipes the tool switches, budgets or search-by-meaning
    setting.
    """

    def _payload(self, workspace):
        off = set(disabled_builtins(workspace))
        return {
            "agent_approval_policy": approval_policy(workspace),
            "policies": list(APPROVAL_POLICIES),
            "agents_enabled": agents_enabled(workspace),
            "members_can_create_rules": members_may_create_personal_rules(workspace),
            # Card 51's spend rails: the workspace's daily agent token ceiling
            # (null = only the copilot budget applies) and how many failed runs
            # in a row pause a rule (0 = never).
            "agent_daily_tokens": agent_budget(workspace),
            # (The rule argument carries no trigger config, so this is the
            # workspace-level default every rule without its own limit uses.)
            "agent_max_consecutive_failures": max_consecutive_failures(_ProbeRule(workspace)),
            "max_agent_daily_tokens": MAX_AGENT_DAILY_TOKENS,
            "max_consecutive_failures_limit": MAX_CONSECUTIVE_FAILURES,
            "agents_tokens_today": agent_tokens_today(workspace),
            # Which shipped agents an admin offers in this workspace, with the
            # one-line plain explanation the settings screen shows next to each.
            "builtins": [
                {
                    "key": entry.key,
                    "label": entry.label,
                    "description": entry.description,
                    "enabled": entry.key not in off,
                }
                for entry in BUILTIN_AGENTS.values()
            ],
            # The workspace's allow switches for the inline surfaces. Only the
            # surfaces an admin has actually saved appear here, so a screen can
            # show "not set" as "the person's own setting applies".
            "surfaces": workspace_surface_overrides(workspace),
            "surface_explanations": dict(SURFACE_EXPLANATIONS),
            "safety": {
                "plan_threshold_cards": plan_threshold_cards(workspace),
                "plan_threshold_items": plan_threshold_items(workspace),
                "max_items_per_change": max_items_per_change(workspace),
                "defaults": {
                    "plan_threshold_cards": DEFAULT_PLAN_THRESHOLD_CARDS,
                    "plan_threshold_items": DEFAULT_PLAN_THRESHOLD_ITEMS,
                    "max_items_per_change": DEFAULT_MAX_ITEMS_PER_CHANGE,
                },
            },
            "search_by_meaning": search_by_meaning_enabled(workspace),
            # Whether the copilot may ask the model for a short title on each
            # step. Off unless an admin turns it on (see step_titles).
            "llm_step_titles": (workspace.ai_settings or {}).get(STEP_TITLES_KEY) is True,
            # How much description history a work item (or page) keeps. The
            # instance sets a default from the environment; a workspace admin
            # may keep more or fewer for their own workspace. The dedup window
            # is an instance-level save-path decision, shown read-only so an
            # admin can see what it is.
            "version_history": {
                "limit": history_limit(workspace),
                "instance_limit": instance_history_limit(),
                "dedup_window_seconds": instance_dedup_window(),
                "range": history_limits(),
            },
            "budgets": {
                "workspace_token_budget": workspace_token_budget(workspace),
                "user_token_budget": user_token_budget(workspace),
            },
        }

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER], level="WORKSPACE")
    def get(self, request, slug):
        workspace = _workspace(slug)
        if workspace is None:
            return Response({"error": "Workspace not found"}, status=status.HTTP_404_NOT_FOUND)
        project = None
        project_id = request.query_params.get("project")
        if project_id:
            from plane.db.models import Project

            project = Project.objects.filter(pk=project_id, workspace=workspace).first()
            if project is None:
                return Response({"error": "Project not found"}, status=status.HTTP_404_NOT_FOUND)
        payload = self._payload(workspace)
        from plane.utils.copilot_agent_rules import is_project_admin

        payload["effective"] = effective_copilot_settings(
            request.user,
            workspace,
            project,
            can_manage_project_agents=is_project_admin(request.user, workspace, project),
        )
        return Response(payload, status=status.HTTP_200_OK)

    @allow_permission([ROLE.ADMIN], level="WORKSPACE")
    def patch(self, request, slug):
        from plane.utils.copilot_agent_rules import APPROVAL_POLICY_KEY

        workspace = _workspace(slug)
        if workspace is None:
            return Response({"error": "Workspace not found"}, status=status.HTTP_404_NOT_FOUND)

        updates = {}
        agent_budget = _UNSET
        if "agent_daily_tokens" in request.data:
            raw = request.data.get("agent_daily_tokens")
            if raw is not None:
                if isinstance(raw, bool) or not isinstance(raw, int):
                    return Response(
                        {"error": "agent_daily_tokens must be a whole number of tokens, or null for no limit"},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                if raw < 1 or raw > MAX_AGENT_DAILY_TOKENS:
                    return Response(
                        {"error": f"agent_daily_tokens must be between 1 and {MAX_AGENT_DAILY_TOKENS}"},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
            # ``None`` clears the ceiling (only the workspace copilot budget
            # then applies); the key is removed rather than stored as null.
            agent_budget = raw
        if "agent_max_consecutive_failures" in request.data:
            raw = request.data.get("agent_max_consecutive_failures")
            if isinstance(raw, bool) or not isinstance(raw, int) or not (0 <= raw <= MAX_CONSECUTIVE_FAILURES):
                return Response(
                    {"error": f"agent_max_consecutive_failures must be between 0 and {MAX_CONSECUTIVE_FAILURES}"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            updates[AGENT_MAX_CONSECUTIVE_FAILURES_KEY] = raw
        if "agent_approval_policy" in request.data:
            value = request.data.get("agent_approval_policy")
            if value not in APPROVAL_POLICIES:
                return Response(
                    {"error": f"agent_approval_policy must be one of: {', '.join(APPROVAL_POLICIES)}"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            updates[APPROVAL_POLICY_KEY] = value
        if "agents_enabled" in request.data:
            enabled = request.data.get("agents_enabled")
            if not isinstance(enabled, bool):
                return Response({"error": "agents_enabled must be true or false"}, status=status.HTTP_400_BAD_REQUEST)
            updates[AGENTS_ENABLED_KEY] = enabled
        if "members_can_create_rules" in request.data:
            allowed = request.data.get("members_can_create_rules")
            if not isinstance(allowed, bool):
                return Response(
                    {"error": "members_can_create_rules must be true or false"}, status=status.HTTP_400_BAD_REQUEST
                )
            updates[MEMBERS_RULES_KEY] = allowed
        if "builtins" in request.data:
            # The full list of built-ins the workspace offers. Unknown keys are
            # refused rather than silently stored, so a typo cannot hide an
            # agent for everyone.
            offered = request.data.get("builtins")
            if not isinstance(offered, list) or not all(isinstance(key, str) for key in offered):
                return Response({"error": "builtins must be a list of keys"}, status=status.HTTP_400_BAD_REQUEST)
            unknown = [key for key in offered if key not in BUILTIN_AGENTS]
            if unknown:
                return Response(
                    {"error": f"Unknown built-in(s): {', '.join(unknown)}"}, status=status.HTTP_400_BAD_REQUEST
                )
            updates[BUILTIN_AVAILABILITY_KEY] = sorted(set(BUILTIN_AGENTS) - set(offered))
        if "surfaces" in request.data:
            # The admin allow switch per inline surface, merged (never replaced)
            # so a PATCH of one surface never drops another's saved value.
            sent = request.data.get("surfaces")
            if not isinstance(sent, dict):
                return Response(
                    {"error": "surfaces must be an object of surface: true/false"}, status=status.HTTP_400_BAD_REQUEST
                )
            known = {surface for surface, _w, _p in COPILOT_SURFACES}
            unknown = sorted(set(sent) - known)
            if unknown:
                return Response(
                    {"error": f"Unknown surface(s): {', '.join(unknown)}"}, status=status.HTTP_400_BAD_REQUEST
                )
            bad = [key for key, value in sent.items() if not isinstance(value, bool)]
            if bad:
                return Response(
                    {"error": f"Each surface must be true or false: {', '.join(bad)}"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            updates[SURFACES_KEY] = {**workspace_surface_overrides(workspace), **sent}
        if "safety" in request.data:
            sent = request.data.get("safety")
            if not isinstance(sent, dict):
                return Response({"error": "safety must be an object"}, status=status.HTTP_400_BAD_REQUEST)
            limits = {
                "plan_threshold_cards": (1, 100),
                "plan_threshold_items": (1, 100_000),
                "max_items_per_change": (1, 100_000),
            }
            for key, (low, high) in limits.items():
                if key not in sent:
                    continue
                value = sent.get(key)
                if isinstance(value, bool) or not isinstance(value, int) or not (low <= value <= high):
                    return Response(
                        {"error": f"{key} must be a whole number between {low} and {high}"},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                updates[key] = value
        if "search_by_meaning" in request.data:
            value = request.data.get("search_by_meaning")
            if not isinstance(value, bool):
                return Response(
                    {"error": "search_by_meaning must be true or false"}, status=status.HTTP_400_BAD_REQUEST
                )
            updates[SEARCH_BY_MEANING_KEY] = value
        if "llm_step_titles" in request.data:
            value = request.data.get("llm_step_titles")
            if not isinstance(value, bool):
                return Response(
                    {"error": "llm_step_titles must be true or false"}, status=status.HTTP_400_BAD_REQUEST
                )
            updates[STEP_TITLES_KEY] = value
        if "version_history" in request.data:
            sent = request.data.get("version_history")
            if not isinstance(sent, dict):
                return Response({"error": "version_history must be an object"}, status=status.HTTP_400_BAD_REQUEST)
            if "limit" in sent:
                bounds = history_limits()
                raw = sent.get("limit")
                if raw is None:
                    # Clearing the box puts the workspace back on the instance
                    # default rather than storing a number that only happens to
                    # match it today.
                    updates[VERSION_HISTORY_LIMIT_KEY] = None
                elif (
                    isinstance(raw, bool)
                    or not isinstance(raw, int)
                    or not (bounds["min"] <= raw <= bounds["max"])
                ):
                    return Response(
                        {
                            "error": (
                                "version_history.limit must be a whole number between "
                                f"{bounds['min']} and {bounds['max']}"
                            )
                        },
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                else:
                    updates[VERSION_HISTORY_LIMIT_KEY] = raw
            unknown = sorted(set(sent) - {"limit"})
            if unknown:
                return Response(
                    {"error": f"version_history only accepts limit; unknown: {', '.join(unknown)}"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
        if "budgets" in request.data:
            sent = request.data.get("budgets")
            if not isinstance(sent, dict):
                return Response({"error": "budgets must be an object"}, status=status.HTTP_400_BAD_REQUEST)
            for key in (WORKSPACE_TOKEN_BUDGET_KEY, USER_TOKEN_BUDGET_KEY):
                if key not in sent:
                    continue
                value = sent.get(key)
                # ``None`` clears the cap (unlimited), so the key is removed
                # rather than stored as null.
                if value is None:
                    updates[key] = None
                    continue
                if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                    return Response(
                        {"error": f"{key} must be a whole number of tokens, or null for no limit"},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                updates[key] = value
        if not updates and agent_budget is _UNSET:
            return Response(
                {
                    "error": "Send agent_approval_policy, agents_enabled, members_can_create_rules, builtins, "
                    "agent_daily_tokens, agent_max_consecutive_failures, surfaces, safety, search_by_meaning, "
                    "llm_step_titles, version_history or budgets."
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            settings = {**(workspace.ai_settings or {})}
            # A cleared budget is stored as "no key", not as null, so every
            # reader treats it the same as never having been set.
            cleared = [key for key, value in updates.items() if value is None]
            settings.update({key: value for key, value in updates.items() if value is not None})
            for key in cleared:
                settings.pop(key, None)
            if agent_budget is _UNSET:
                pass
            elif agent_budget is None:
                settings.pop(AGENT_WORKSPACE_BUDGET_KEY, None)
            else:
                settings[AGENT_WORKSPACE_BUDGET_KEY] = agent_budget
            workspace.ai_settings = settings
            workspace.save(update_fields=["ai_settings", "updated_at"])
        except Exception as exc:  # noqa: BLE001 - a settings write failure is a 500, logged
            log_exception(exc)
            return Response({"error": "The setting could not be saved."}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

        # The step-title switch is read once a turn and remembered for a short
        # while; forget the old answer so this save applies to the very next step.
        if STEP_TITLES_KEY in updates:
            step_titles_forget(workspace)

        # A kill switch is only kept if it is a switch: the stored value is what
        # every rule's next trigger reads, so an admin flipping it off pauses
        # every rule's next run. Switching it off also *stops* the runs already
        # queued or in flight (card 51), so a backlog cannot keep spending after
        # the switch was thrown.
        stopped = 0
        if updates.get(AGENTS_ENABLED_KEY) is False:
            from plane.utils.copilot_agent_safety import stop_rule_runs

            for rule in CopilotAgentRule.objects.filter(workspace=workspace, deleted_at__isnull=True):
                try:
                    stopped += stop_rule_runs(rule)
                except Exception as exc:  # noqa: BLE001 - one rule must not stop the switch
                    log_exception(exc)
        payload = self._payload(workspace)
        if updates.get(AGENTS_ENABLED_KEY) is False:
            payload["runs_stopped"] = stopped
        return Response(payload, status=status.HTTP_200_OK)


class CopilotAgentBuiltinsEndpoint(BaseAPIView):
    """The shipped agents this caller may add, and whether they can run here.

    Reading is open to every member: the personal "My agents" screen lists the
    catalogue so a person can switch a suggest-only agent on for themselves.
    The workspace listing and the project switch decide what is *available*; the
    person's own switch decides what is *on* for them.
    """

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER], level="WORKSPACE")
    def get(self, request, slug):
        from plane.db.models import Project
        from plane.utils.copilot_agent_rules import is_project_admin

        workspace = _workspace(slug)
        if workspace is None:
            return Response({"error": "Workspace not found"}, status=status.HTTP_404_NOT_FOUND)
        project = None
        project_id = request.query_params.get("project")
        if project_id:
            project = Project.objects.filter(pk=project_id, workspace=workspace).first()
            if project is None:
                return Response({"error": "Project not found"}, status=status.HTTP_404_NOT_FOUND)
        effective = effective_copilot_settings(
            request.user,
            workspace,
            project,
            can_manage_project_agents=is_project_admin(request.user, workspace, project),
        )
        return Response(effective, status=status.HTTP_200_OK)


class CopilotAgentAddBuiltinEndpoint(BaseAPIView):
    """Add a shipped agent to the caller (a personal rule) or the workspace.

    A built-in is seeded into a normal rule row, so it can then be tuned and
    deleted like any other. Only an admin may add one to the workspace; anyone
    who may create personal rules may switch one on for themselves.
    """

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER], level="WORKSPACE")
    def post(self, request, slug):
        from plane.db.models import Project
        from plane.utils.copilot_agent_rules import can_create_personal_rules, is_project_admin

        workspace = _workspace(slug)
        if workspace is None:
            return Response({"error": "Workspace not found"}, status=status.HTTP_404_NOT_FOUND)

        key = request.data.get("builtin_key")
        if key not in BUILTIN_AGENTS:
            return Response({"error": "Unknown built-in agent"}, status=status.HTTP_400_BAD_REQUEST)
        kind = request.data.get("kind") or CopilotAgentRule.KIND_PERSONAL
        if kind == CopilotAgentRule.KIND_WORKSPACE:
            if not is_workspace_admin(request.user, workspace):
                return Response(
                    {"error": "Only workspace admins can turn an agent on for the workspace."},
                    status=status.HTTP_403_FORBIDDEN,
                )
        elif not can_create_personal_rules(request.user, workspace):
            return Response({"error": "You cannot turn this agent on here."}, status=status.HTTP_403_FORBIDDEN)

        project = None
        project_id = request.data.get("project_id")
        if project_id:
            project = Project.objects.filter(pk=project_id, workspace=workspace).first()
            if project is None:
                return Response({"error": "Project not found"}, status=status.HTTP_404_NOT_FOUND)
            from plane.utils.copilot_agent_rules import is_project_admin

            if not is_project_admin(request.user, workspace, project):
                return Response(
                    {"project_id": "Only a project admin can turn an agent on for this project."},
                    status=status.HTTP_403_FORBIDDEN,
                )
        if not project_is_allowed(request.user, workspace, project):
            return Response(
                {"project_id": "You cannot turn on an agent for a project you cannot access."},
                status=status.HTTP_403_FORBIDDEN,
            )

        # One live rule per (workspace, owner, built-in): adding it twice opens
        # the existing one instead of making a second that fires at the same time.
        existing = CopilotAgentRule.objects.filter(
            workspace=workspace,
            owner=request.user,
            builtin_key=key,
            kind=kind,
            deleted_at__isnull=True,
        ).first()
        if existing is not None:
            context = {"request": request, "workspace": workspace, **_run_context([existing])}
            return Response(CopilotAgentRuleSerializer(existing, context=context).data, status=status.HTTP_200_OK)

        options = {
            name: request.data.get(name)
            for name in ("stale_days", "digest_frequency", "digest_page")
            if request.data.get(name)
        }
        if options.get("digest_frequency") not in (None, *DIGEST_FREQUENCIES):
            return Response(
                {"digest_frequency": f"Choose one of: {', '.join(DIGEST_FREQUENCIES)}."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if request.data.get("stale_days") is not None:
            from plane.utils.copilot_builtin_agents import MAX_STALE_DAYS, MIN_STALE_DAYS, clean_stale_days

            if clean_stale_days(request.data.get("stale_days")) is None:
                return Response(
                    {"stale_days": (f"Choose a whole number of days between {MIN_STALE_DAYS} and {MAX_STALE_DAYS}.")},
                    status=status.HTTP_400_BAD_REQUEST,
                )
        seed = builtin_seed(key, project=project, options=options, timezone=request.user.user_timezone)
        rule = CopilotAgentRule.objects.create(
            workspace=workspace,
            owner=request.user,
            kind=kind,
            project=project,
            **seed,
        )
        _refresh_next_run(rule)
        context = {"request": request, "workspace": workspace, **_run_context([rule])}
        return Response(
            CopilotAgentRuleSerializer(rule, context=context).data,
            status=status.HTTP_201_CREATED,
        )


class CopilotUserAgentsSettingsEndpoint(BaseAPIView):
    """My agents: the caller's own switches, which never reach anyone else.

    The on/off switch, the digest time and the delivery channel live on
    ``UserCopilotSettings``, so they follow the person between devices. Reading
    and writing are always the caller's own row: there is no route that lets one
    person change another's.
    """

    def _payload(self, request, workspace):
        payload = user_agents_settings(request.user)
        # The caller's own preference, plus whether this workspace allows agents
        # at all — so "on for me" never reads as "running" when an admin has
        # switched agents off for everyone.
        payload["workspace_agents_enabled"] = agents_enabled(workspace) if workspace is not None else True
        return payload

    # Personal, so not gated on a workspace role: there is no shared data to
    # protect, and the row is always the caller's own. An unknown slug simply
    # reports "no workspace to allow agents for".
    def get(self, request, slug):
        return Response(self._payload(request, _workspace(slug)), status=status.HTTP_200_OK)

    def patch(self, request, slug):
        from plane.app.serializers import UserCopilotSettingsSerializer
        from plane.db.models import UserCopilotSettings

        # Never creating a row for someone who only read the screen: the row is
        # written the first time they actually change a switch.
        row, _ = UserCopilotSettings.objects.get_or_create(user=request.user)
        payload = {
            key: request.data[key]
            for key in ("agents_enabled", DIGEST_TIME_KEY, DIGEST_DELIVERY_KEY)
            if key in request.data
        }
        if not payload:
            return Response(
                {"error": "Send agents_enabled, digest_time or digest_delivery."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        serializer = UserCopilotSettingsSerializer(row, data=payload, partial=True)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        serializer.save()
        return Response(self._payload(request, _workspace(slug)), status=status.HTTP_200_OK)


class CopilotAgentMonitoringEndpoint(BaseAPIView):
    """What the workspace's agents did, and cost, over the last few days.

    The admin's answer to "what are these agents spending, and are they any
    good": per rule, runs, successes, failures, tokens, and the suggestion
    acceptance rate (accepted / rejected), with the noisiest rejected rules
    first — plus what paused itself and why, and today's share of the
    workspace's agent budget. A member reads their own rules (and the workspace
    rules they can see); an admin reads every workspace rule.
    """

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER], level="WORKSPACE")
    def get(self, request, slug):
        from plane.utils.copilot_agent_safety import DEFAULT_MONITOR_DAYS, MAX_MONITOR_DAYS, agent_monitor

        workspace = _workspace(slug)
        if workspace is None:
            return Response({"error": "Workspace not found"}, status=status.HTTP_404_NOT_FOUND)
        days = request.query_params.get("days")
        if days is not None:
            try:
                days = int(days)
            except (TypeError, ValueError):
                return Response({"error": "days must be a whole number"}, status=status.HTTP_400_BAD_REQUEST)
            if days < 1 or days > MAX_MONITOR_DAYS:
                return Response(
                    {"error": f"days must be between 1 and {MAX_MONITOR_DAYS}"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
        return Response(
            agent_monitor(request.user, workspace, days=days if days is not None else DEFAULT_MONITOR_DAYS),
            status=status.HTTP_200_OK,
        )


class ProjectAgentSettingsEndpoint(BaseAPIView):
    """A project admin's switches for agents in one project.

    A project can only *narrow* what the workspace allows: it turns agents on or
    off for its own project and switches individual built-ins off there. Turning
    them on in a project never opens what the workspace closed, because the
    resolver checks the workspace level first.

    Reading is open to project members (the project settings screen and the
    "My agents" screen both need it); writing is a project admin's call, and a
    workspace admin counts as one.
    """

    def _project(self, workspace, project_id):
        from plane.db.models import Project

        return Project.objects.filter(pk=project_id, workspace=workspace).first()

    def _payload(self, request, workspace, project):
        from plane.utils.copilot_agent_rules import is_project_admin

        return effective_copilot_settings(
            request.user,
            workspace,
            project,
            can_manage_project_agents=is_project_admin(request.user, workspace, project),
        )

    def _thresholds(self, project):
        """The triage/duplicate-guard thresholds a project sets for itself."""
        from plane.utils.copilot_agent_builtins import DEFAULT_STALE_DAYS, MAX_STALE_DAYS, MIN_STALE_DAYS, stale_days
        from plane.utils.copilot_agent_triage import (
            DEFAULT_SIMILARITY_CUTOFF,
            DEFAULT_TRIAGE_FIELDS,
            TRIAGE_FIELD_CHOICES,
            similarity_cutoff,
            triage_fields,
        )

        return {
            "similarity_cutoff": similarity_cutoff(project),
            "triage_fields": triage_fields(project),
            # How many quiet days make started work stale: the project's own
            # threshold (7 when it has never set one), shown beside the
            # duplicate cut-off so a project admin sets both on one screen.
            "stale_days": stale_days(project),
            "defaults": {
                "similarity_cutoff": DEFAULT_SIMILARITY_CUTOFF,
                "triage_fields": list(DEFAULT_TRIAGE_FIELDS),
                "stale_days": DEFAULT_STALE_DAYS,
            },
            "triage_field_choices": list(TRIAGE_FIELD_CHOICES),
            "stale_days_range": {"min": MIN_STALE_DAYS, "max": MAX_STALE_DAYS},
        }

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER], level="WORKSPACE")
    def get(self, request, slug, project_id):
        workspace = _workspace(slug)
        if workspace is None:
            return Response({"error": "Workspace not found"}, status=status.HTTP_404_NOT_FOUND)
        project = self._project(workspace, project_id)
        if project is None:
            return Response({"error": "Project not found"}, status=status.HTTP_404_NOT_FOUND)
        return Response(
            {
                "effective": self._payload(request, workspace, project),
                **project_agent_settings(project),
                "enabled": project_agents_enabled(project),
                "disabled": project_disabled_builtins(project),
                "thresholds": self._thresholds(project),
                # The project admin's two copilot switches. Both only narrow:
                # neither can open what the workspace closed.
                "copilot_enabled": project_copilot_enabled(project),
                "indexed": project_indexed(project),
            },
            status=status.HTTP_200_OK,
        )

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER], level="WORKSPACE")
    def patch(self, request, slug, project_id):
        from plane.utils.copilot_agent_rules import is_project_admin

        workspace = _workspace(slug)
        if workspace is None:
            return Response({"error": "Workspace not found"}, status=status.HTTP_404_NOT_FOUND)
        project = self._project(workspace, project_id)
        if project is None:
            return Response({"error": "Project not found"}, status=status.HTTP_404_NOT_FOUND)
        if not is_project_admin(request.user, workspace, project):
            return Response(
                {"error": "Only a project admin can change this project's agents."},
                status=status.HTTP_403_FORBIDDEN,
            )

        updates: dict = {}
        copilot_enabled = _UNSET
        indexed = _UNSET
        if "copilot_enabled" in request.data:
            value = request.data.get("copilot_enabled")
            if not isinstance(value, bool):
                return Response({"error": "copilot_enabled must be true or false"}, status=status.HTTP_400_BAD_REQUEST)
            copilot_enabled = value
        if "indexed" in request.data:
            value = request.data.get("indexed")
            if not isinstance(value, bool):
                return Response({"error": "indexed must be true or false"}, status=status.HTTP_400_BAD_REQUEST)
            indexed = value
        if "enabled" in request.data:
            enabled = request.data.get("enabled")
            if not isinstance(enabled, bool):
                return Response({"error": "enabled must be true or false"}, status=status.HTTP_400_BAD_REQUEST)
            updates["enabled"] = enabled
        if "disabled" in request.data:
            disabled = request.data.get("disabled")
            if not isinstance(disabled, list) or not all(isinstance(key, str) for key in disabled):
                return Response({"error": "disabled must be a list of keys"}, status=status.HTTP_400_BAD_REQUEST)
            unknown = [key for key in disabled if key not in BUILTIN_AGENTS]
            if unknown:
                return Response(
                    {"error": f"Unknown built-in(s): {', '.join(unknown)}"}, status=status.HTTP_400_BAD_REQUEST
                )
            updates["disabled"] = sorted(set(disabled))
        if "similarity_cutoff" in request.data:
            from plane.utils.copilot_agent_triage import MAX_SIMILARITY_CUTOFF, MIN_SIMILARITY_CUTOFF

            raw = request.data.get("similarity_cutoff")
            if isinstance(raw, bool) or not isinstance(raw, (int, float)):
                return Response(
                    {"error": "similarity_cutoff must be a number between 0 and 1"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if not (MIN_SIMILARITY_CUTOFF <= float(raw) <= MAX_SIMILARITY_CUTOFF):
                return Response(
                    {"error": "similarity_cutoff must be between 0 and 1"}, status=status.HTTP_400_BAD_REQUEST
                )
            updates["similarity_cutoff"] = round(float(raw), 4)
        if "triage_fields" in request.data:
            from plane.utils.copilot_agent_triage import TRIAGE_FIELD_CHOICES

            fields = request.data.get("triage_fields")
            if not isinstance(fields, list) or not all(isinstance(field, str) for field in fields):
                return Response(
                    {"error": "triage_fields must be a list of field names"}, status=status.HTTP_400_BAD_REQUEST
                )
            unknown = [field for field in fields if field not in TRIAGE_FIELD_CHOICES]
            if unknown:
                return Response(
                    {"error": f"Unknown field(s): {', '.join(unknown)}"}, status=status.HTTP_400_BAD_REQUEST
                )
            updates["triage_fields"] = sorted(set(fields))
        if "stale_days" in request.data:
            from plane.utils.copilot_builtin_agents import MAX_STALE_DAYS, MIN_STALE_DAYS, clean_stale_days

            raw = request.data.get("stale_days")
            if raw is None:
                # Clearing the field puts the project back on the shipped
                # default rather than storing "zero days": the setting is
                # dropped, so ``stale_days()`` answers 7 again.
                stale_days_update = None
            else:
                stale_days_update = clean_stale_days(raw)
                if stale_days_update is None:
                    return Response(
                        {
                            "error": (
                                f"stale_days must be a whole number of days between "
                                f"{MIN_STALE_DAYS} and {MAX_STALE_DAYS}"
                            )
                        },
                        status=status.HTTP_400_BAD_REQUEST,
                    )
            updates["stale_days"] = stale_days_update
        if not updates and copilot_enabled is _UNSET and indexed is _UNSET:
            return Response(
                {
                    "error": "Send enabled, disabled, similarity_cutoff, triage_fields, stale_days, "
                    "copilot_enabled or indexed."
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        settings = {**(project.ai_settings or {})}
        agents = {**project_agent_settings(project), **updates}
        # A cleared threshold is stored as "unset", not as null.
        for key in [key for key, value in agents.items() if value is None]:
            agents.pop(key, None)
        settings[PROJECT_AGENTS_KEY] = agents
        # The two copilot switches live beside the agent block, not inside it.
        if copilot_enabled is not _UNSET:
            settings[PROJECT_COPILOT_KEY] = {"enabled": copilot_enabled}
        if indexed is not _UNSET:
            settings[PROJECT_INDEX_KEY] = {"enabled": indexed}
        project.ai_settings = settings
        project.save(update_fields=["ai_settings", "updated_at"])
        return Response(
            {
                "effective": self._payload(request, workspace, project),
                "enabled": project_agents_enabled(project),
                "disabled": project_disabled_builtins(project),
                "thresholds": self._thresholds(project),
                "copilot_enabled": project_copilot_enabled(project),
                "indexed": project_indexed(project),
            },
            status=status.HTTP_200_OK,
        )
