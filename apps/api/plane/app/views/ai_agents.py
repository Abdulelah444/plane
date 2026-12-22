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

from rest_framework import status
from rest_framework.response import Response

from plane.app.permissions import ROLE, allow_permission
from plane.app.serializers import CopilotAgentRuleSerializer, CopilotAgentRunSerializer
from plane.db.models import CopilotAgentRule, CopilotAgentRun, Workspace
from plane.utils.copilot_agent_runner import AGENTS_ENABLED_KEY, agents_enabled
from plane.utils.copilot_agent_rules import (
    APPROVAL_POLICIES,
    approval_policy,
    can_edit_rule,
    can_manage_kind,
    check_rule_can_run,
    project_is_allowed,
    visible_rules,
)
from plane.utils.exception_logger import log_exception

from .base import BaseAPIView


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
                # API would refuse.
                "permissions": {
                    "can_create_workspace": can_manage_kind(request.user, workspace, CopilotAgentRule.KIND_WORKSPACE),
                    "can_create_personal": can_manage_kind(request.user, workspace, CopilotAgentRule.KIND_PERSONAL),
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
            return Response(
                {
                    "error": "Only workspace admins can create workspace rules."
                    if kind == CopilotAgentRule.KIND_WORKSPACE
                    else "You cannot create a rule in this workspace.",
                    "code": "forbidden",
                },
                status=status.HTTP_403_FORBIDDEN,
            )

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
        # change who can see it. Delete and create instead.
        payload = {key: value for key, value in request.data.items() if key not in ("kind", "owner", "workspace")}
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
        # Re-checking the rule's pause: switching it on clears a stale pause, and
        # the response reflects the live reason so the card is never out of date.
        from plane.utils.copilot_agent_rules import apply_pause

        apply_pause(rule, check_rule_can_run(rule))
        context = {"request": request, "workspace": workspace, **_run_context([rule])}
        return Response(CopilotAgentRuleSerializer(rule, context=context).data, status=status.HTTP_200_OK)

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
        return {
            "agent_approval_policy": approval_policy(workspace),
            "policies": list(APPROVAL_POLICIES),
            "agents_enabled": agents_enabled(workspace),
        }

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER], level="WORKSPACE")
    def get(self, request, slug):
        workspace = _workspace(slug)
        if workspace is None:
            return Response({"error": "Workspace not found"}, status=status.HTTP_404_NOT_FOUND)
        return Response(self._payload(workspace), status=status.HTTP_200_OK)

    @allow_permission([ROLE.ADMIN], level="WORKSPACE")
    def patch(self, request, slug):
        from plane.utils.copilot_agent_rules import APPROVAL_POLICY_KEY

        workspace = _workspace(slug)
        if workspace is None:
            return Response({"error": "Workspace not found"}, status=status.HTTP_404_NOT_FOUND)

        updates = {}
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
        if not updates:
            return Response(
                {"error": "Send agent_approval_policy or agents_enabled."}, status=status.HTTP_400_BAD_REQUEST
            )

        try:
            settings = {**(workspace.ai_settings or {})}
            settings.update(updates)
            workspace.ai_settings = settings
            workspace.save(update_fields=["ai_settings", "updated_at"])
        except Exception as exc:  # noqa: BLE001 - a settings write failure is a 500, logged
            log_exception(exc)
            return Response({"error": "The setting could not be saved."}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

        return Response(self._payload(workspace), status=status.HTTP_200_OK)
