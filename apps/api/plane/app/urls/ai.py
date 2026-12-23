# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from django.urls import path

from plane.app.views import (
    CopilotAgentAddBuiltinEndpoint,
    CopilotAgentApproversEndpoint,
    CopilotAgentBuiltinsEndpoint,
    CopilotAgentMonitoringEndpoint,
    CopilotAgentRuleDetailEndpoint,
    CopilotAgentRuleRunsEndpoint,
    CopilotAgentRulesEndpoint,
    CopilotAgentSettingsEndpoint,
    CopilotUserAgentsSettingsEndpoint,
    ProjectAgentSettingsEndpoint,
    CopilotAttachmentEndpoint,
    CopilotChangeHistoryEndpoint,
    CopilotFeedbackListEndpoint,
    CopilotFeedbackSubmitEndpoint,
    CopilotInlineEditEndpoint,
    CopilotPlanUndoEndpoint,
    CopilotProposalCreateEndpoint,
    CopilotProposalRedoEndpoint,
    CopilotProposalReproposeEndpoint,
    CopilotProposalUndoEndpoint,
    CopilotResumeEndpoint,
    CopilotSelectionPicksEndpoint,
    CopilotSelectionSuggestionsEndpoint,
    CopilotStreamEndpoint,
    CopilotSuggestionDecideEndpoint,
    CopilotSuggestionsEndpoint,
    CopilotTurnCancelEndpoint,
    CopilotTurnEventsEndpoint,
    CopilotUserMemoryClearEndpoint,
    CopilotUserMemoryEndpoint,
    CopilotWorkItemSuggestionsEndpoint,
    ProjectAISettingsEndpoint,
    ProjectSectionGenerateEndpoint,
    ProjectSectionRegenerateEndpoint,
    UserAIProviderEndpoint,
    UserAIProviderModelsEndpoint,
    UserAIProviderTestEndpoint,
    UserAIStatusEndpoint,
    UserCopilotSettingsEndpoint,
    CopilotSessionDetailEndpoint,
    CopilotSessionEndpoint,
    CopilotSessionExportEndpoint,
    CopilotSessionListEndpoint,
    WorkspaceAISettingsEndpoint,
    WorkspaceSearchByMeaningDownloadEndpoint,
    WorkspaceSearchByMeaningRemoteEndpoint,
    WorkspaceSearchByMeaningRemoveEndpoint,
    WorkspaceSearchByMeaningTestEndpoint,
)

urlpatterns = [
    # Whether AI is usable for the current user (per-user, so not cached like
    # the instance endpoint).
    path(
        "users/me/ai-status/",
        UserAIStatusEndpoint.as_view(),
        name="user-ai-status",
    ),
    # Per-user AI providers
    path(
        "users/me/ai-providers/",
        UserAIProviderEndpoint.as_view(),
        name="user-ai-providers",
    ),
    path(
        "users/me/ai-providers/<uuid:provider_id>/",
        UserAIProviderEndpoint.as_view(),
        name="user-ai-provider",
    ),
    # Model discovery and a real completion test for the settings screen
    path(
        "users/me/ai-providers/models/",
        UserAIProviderModelsEndpoint.as_view(),
        name="user-ai-provider-models",
    ),
    path(
        "users/me/ai-providers/test/",
        UserAIProviderTestEndpoint.as_view(),
        name="user-ai-provider-test",
    ),
    # Per-user Copilot window mode / dock side
    path(
        "users/me/copilot-settings/",
        UserCopilotSettingsEndpoint.as_view(),
        name="user-copilot-settings",
    ),
    # Workspace copilot tool permissions
    path(
        "workspaces/<str:slug>/ai/settings/",
        WorkspaceAISettingsEndpoint.as_view(),
        name="workspace-ai-settings",
    ),
    # Search by meaning: shared embedding model registry + per-workspace switch.
    path(
        "workspaces/<str:slug>/ai/search-by-meaning/download/",
        WorkspaceSearchByMeaningDownloadEndpoint.as_view(),
        name="workspace-search-by-meaning-download",
    ),
    path(
        "workspaces/<str:slug>/ai/search-by-meaning/remove/",
        WorkspaceSearchByMeaningRemoveEndpoint.as_view(),
        name="workspace-search-by-meaning-remove",
    ),
    path(
        "workspaces/<str:slug>/ai/search-by-meaning/remote/",
        WorkspaceSearchByMeaningRemoteEndpoint.as_view(),
        name="workspace-search-by-meaning-remote",
    ),
    path(
        "workspaces/<str:slug>/ai/search-by-meaning/test/",
        WorkspaceSearchByMeaningTestEndpoint.as_view(),
        name="workspace-search-by-meaning-test",
    ),
    # Project copilot settings (section templates)
    path(
        "workspaces/<str:slug>/projects/<uuid:project_id>/ai/settings/",
        ProjectAISettingsEndpoint.as_view(),
        name="project-ai-settings",
    ),
    # Section generation from a source document
    path(
        "workspaces/<str:slug>/projects/<uuid:project_id>/ai/sections/generate/",
        ProjectSectionGenerateEndpoint.as_view(),
        name="project-ai-sections-generate",
    ),
    # Per-section regenerate (polish a section's current body from its prompt)
    path(
        "workspaces/<str:slug>/projects/<uuid:project_id>/ai/sections/regenerate/",
        ProjectSectionRegenerateEndpoint.as_view(),
        name="project-ai-sections-regenerate",
    ),
    # Copilot conversation persistence
    path(
        "workspaces/<str:slug>/ai/copilot/session/",
        CopilotSessionEndpoint.as_view(),
        name="copilot-session",
    ),
    # The user's personal copilot memories, and the "clear all" affordance.
    path(
        "workspaces/<str:slug>/ai/copilot/memory/",
        CopilotUserMemoryEndpoint.as_view(),
        name="copilot-user-memory",
    ),
    path(
        "workspaces/<str:slug>/ai/copilot/memory/clear/",
        CopilotUserMemoryClearEndpoint.as_view(),
        name="copilot-user-memory-clear",
    ),
    path(
        "workspaces/<str:slug>/ai/copilot/memory/<uuid:memory_id>/",
        CopilotUserMemoryEndpoint.as_view(),
        name="copilot-user-memory-detail",
    ),
    # Thumbs up/down feedback on an assistant message, and the workspace admins'
    # list of every rating (the quality signal for "measure before shipping").
    path(
        "workspaces/<str:slug>/ai/copilot/feedback/",
        CopilotFeedbackSubmitEndpoint.as_view(),
        name="copilot-feedback",
    ),
    path(
        "workspaces/<str:slug>/ai/copilot/feedback/list/",
        CopilotFeedbackListEndpoint.as_view(),
        name="copilot-feedback-list",
    ),
    # The workspace's applied copilot changes, with filters and pagination, for
    # the change-history screen (settings -> AI -> History).
    path(
        "workspaces/<str:slug>/ai/copilot/changes/",
        CopilotChangeHistoryEndpoint.as_view(),
        name="copilot-change-history",
    ),
    # Copilot chat history: list past chats and start a new one.
    path(
        "workspaces/<str:slug>/ai/copilot/sessions/",
        CopilotSessionListEndpoint.as_view(),
        name="copilot-sessions",
    ),
    # One persisted chat: read, archive, or reopen (switch) it.
    path(
        "workspaces/<str:slug>/ai/copilot/sessions/<uuid:session_id>/",
        CopilotSessionDetailEndpoint.as_view(),
        name="copilot-session-detail",
    ),
    # One chat as a plain, pasteable Markdown transcript (download / copy).
    path(
        "workspaces/<str:slug>/ai/copilot/sessions/<uuid:session_id>/export/",
        CopilotSessionExportEndpoint.as_view(),
        name="copilot-session-export",
    ),
    # Copilot conversation
    path(
        "workspaces/<str:slug>/ai/copilot/stream/",
        CopilotStreamEndpoint.as_view(),
        name="copilot-stream",
    ),
    # Inline edits for the editor (``/ai`` slash command, selection menu,
    # "Continue writing").
    path(
        "workspaces/<str:slug>/ai/copilot/inline-edit/",
        CopilotInlineEditEndpoint.as_view(),
        name="copilot-inline-edit",
    ),
    # What to do with the selected text: instant + inferred suggestions for the
    # editor's selection dropdown, streamed as they arrive.
    path(
        "workspaces/<str:slug>/ai/copilot/selection-suggestions/",
        CopilotSelectionSuggestionsEndpoint.as_view(),
        name="copilot-selection-suggestions",
    ),
    # Which kind of suggestion was picked (the light learning behind the ranking).
    path(
        "workspaces/<str:slug>/ai/copilot/selection-picks/",
        CopilotSelectionPicksEndpoint.as_view(),
        name="copilot-selection-picks",
    ),
    # Suggested labels / assignee / priority / module for the work-item create
    # form: a read-only, tool-free suggestion; nothing is written.
    path(
        "workspaces/<str:slug>/projects/<uuid:project_id>/ai/copilot/work-item-suggestions/",
        CopilotWorkItemSuggestionsEndpoint.as_view(),
        name="copilot-work-item-suggestions",
    ),
    # One background turn: resume its event stream and stop it.
    path(
        "workspaces/<str:slug>/ai/copilot/turns/<uuid:turn_id>/events/",
        CopilotTurnEventsEndpoint.as_view(),
        name="copilot-turn-events",
    ),
    path(
        "workspaces/<str:slug>/ai/copilot/turns/<uuid:turn_id>/cancel/",
        CopilotTurnCancelEndpoint.as_view(),
        name="copilot-turn-cancel",
    ),
    path(
        "workspaces/<str:slug>/ai/copilot/resume/",
        CopilotResumeEndpoint.as_view(),
        name="copilot-resume",
    ),
    # One pending proposal for a write the app itself asks for on the user's
    # click (a visual placed from the chat); the tool is fixed server-side.
    path(
        "workspaces/<str:slug>/ai/copilot/proposals/",
        CopilotProposalCreateEndpoint.as_view(),
        name="copilot-proposal-create",
    ),
    # Re-present an expired proposal as a fresh pending one (new server id).
    path(
        "workspaces/<str:slug>/ai/copilot/proposals/<uuid:proposal_id>/repropose/",
        CopilotProposalReproposeEndpoint.as_view(),
        name="copilot-proposal-repropose",
    ),
    # Undo / redo an applied change, any time, from the change history.
    path(
        "workspaces/<str:slug>/ai/copilot/proposals/<uuid:proposal_id>/undo/",
        CopilotProposalUndoEndpoint.as_view(),
        name="copilot-proposal-undo",
    ),
    path(
        "workspaces/<str:slug>/ai/copilot/proposals/<uuid:proposal_id>/redo/",
        CopilotProposalRedoEndpoint.as_view(),
        name="copilot-proposal-redo",
    ),
    # Undo every applied step of a grouped plan, in reverse order.
    path(
        "workspaces/<str:slug>/ai/copilot/plans/<uuid:plan_id>/undo/",
        CopilotPlanUndoEndpoint.as_view(),
        name="copilot-plan-undo",
    ),
    path(
        "workspaces/<str:slug>/ai/copilot/attachments/",
        CopilotAttachmentEndpoint.as_view(),
        name="copilot-attachments",
    ),
    # Proactive agents: the rules a caller may see and create, one rule's edits,
    # its run history, and the admin's policy for who may approve suggestions.
    # ``agents/settings/`` comes before the rule routes so a future looser rule
    # pattern can never shadow it.
    path(
        "workspaces/<str:slug>/ai/copilot/agents/",
        CopilotAgentRulesEndpoint.as_view(),
        name="copilot-agents",
    ),
    path(
        "workspaces/<str:slug>/ai/copilot/agents/settings/",
        CopilotAgentSettingsEndpoint.as_view(),
        name="copilot-agent-settings",
    ),
    # The shipped agents ("built-ins"): what this caller could add and whether
    # each would run here, plus the add route that seeds one into a rule.
    path(
        "workspaces/<str:slug>/ai/copilot/agents/builtins/",
        CopilotAgentBuiltinsEndpoint.as_view(),
        name="copilot-agent-builtins",
    ),
    path(
        "workspaces/<str:slug>/ai/copilot/agents/builtins/add/",
        CopilotAgentAddBuiltinEndpoint.as_view(),
        name="copilot-agent-builtin-add",
    ),
    # What the agents did and cost: runs, failures, tokens and the suggestion
    # acceptance rate per rule (the admin's monitoring screen, card 51).
    path(
        "workspaces/<str:slug>/ai/copilot/agents/monitoring/",
        CopilotAgentMonitoringEndpoint.as_view(),
        name="copilot-agent-monitoring",
    ),
    # "My agents": the caller's own suggest-only switch, digest time and channel.
    path(
        "workspaces/<str:slug>/ai/copilot/agents/mine/",
        CopilotUserAgentsSettingsEndpoint.as_view(),
        name="copilot-agent-mine",
    ),
    # A project admin's own switches: which agents run in this project.
    path(
        "workspaces/<str:slug>/projects/<uuid:project_id>/ai/agents/",
        ProjectAgentSettingsEndpoint.as_view(),
        name="project-agent-settings",
    ),
    path(
        "workspaces/<str:slug>/ai/copilot/agents/<uuid:rule_id>/",
        CopilotAgentRuleDetailEndpoint.as_view(),
        name="copilot-agent-detail",
    ),
    path(
        "workspaces/<str:slug>/ai/copilot/agents/<uuid:rule_id>/runs/",
        CopilotAgentRuleRunsEndpoint.as_view(),
        name="copilot-agent-runs",
    ),
    # The people who may approve agents' suggestions (admins always, members
    # under the workspace policy) — the inbox's "waiting for an admin" list.
    path(
        "workspaces/<str:slug>/ai/copilot/agents/approvers/",
        CopilotAgentApproversEndpoint.as_view(),
        name="copilot-agent-approvers",
    ),
    # The suggestion inbox: the writes agents proposed, and their open count.
    # ``suggestions/<id>/decide/`` runs one decision through the same resume
    # path a chat card uses (approve, reject) plus the inbox's own snooze and
    # "pause this rule".
    path(
        "workspaces/<str:slug>/ai/copilot/suggestions/",
        CopilotSuggestionsEndpoint.as_view(),
        name="copilot-suggestions",
    ),
    path(
        "workspaces/<str:slug>/ai/copilot/suggestions/<uuid:proposal_id>/decide/",
        CopilotSuggestionDecideEndpoint.as_view(),
        name="copilot-suggestion-decide",
    ),
]
