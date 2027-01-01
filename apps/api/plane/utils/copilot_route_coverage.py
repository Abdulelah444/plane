# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Route coverage for the Copilot.

K2's guarantee: every API route in ``plane.app.urls`` is accounted for. A route
either *backs* something the Copilot can reach, or it is *excluded* with a
written reason. There is no silent middle ground, so a new route added without
touch this file fails the route-coverage test.

Two tables, keyed by URL ``name``:

* ``REGISTERED_ROUTES`` — routes the Copilot can reach. A value is either
  ``"copilot"`` (the Copilot's own HTTP surface) or ``"entity:<key>"`` where
  ``<key>`` is one of ``copilot_registry.REGISTRY``'s keys. An entity-backed
  route covers the read side (the four general tools — ``describe``, ``list``,
  ``get``, ``search``) and, for writable entities, the write side (the area
  tools in ``ai_copilot``), so the Copilot's declared reach is exactly the
  registry plus its own endpoints.
* ``EXCLUDED_ROUTES`` — routes the Copilot deliberately does *not* touch, each
  with the reason. The mandated categories come first (per-user cycle/display
  preferences, intake, favourites, analytics,
  API tokens, sessions, account and sign-in settings, instance admin), then the
  infrastructure the Copilot
  bypasses by design (raw file assets, global search, timezones, unsplash, the
  legacy AI assistant, workspace membership and per-user UI preferences).
"""

from __future__ import annotations

# ---------------------------------------------------------------------------
# Registered: the Copilot's own endpoints and every entity-backed route.
# ---------------------------------------------------------------------------

REGISTERED_ROUTES: dict[str, str] = {
    # The Copilot's own surface (ai.py). These are the endpoints the chat and
    # the settings screen call; they are the Copilot, not data it acts on.
    "user-ai-status": "copilot",
    "user-ai-providers": "copilot",
    "user-ai-provider": "copilot",
    "user-ai-provider-models": "copilot",
    "user-ai-provider-test": "copilot",
    "workspace-ai-settings": "copilot",
    "workspace-search-by-meaning-download": "copilot",
    "workspace-search-by-meaning-remove": "copilot",
    "workspace-search-by-meaning-remote": "copilot",
    "workspace-search-by-meaning-test": "copilot",
    "project-ai-settings": "copilot",
    "project-ai-sections-generate": "copilot",
    "project-ai-sections-regenerate": "copilot",
    "copilot-session": "copilot",
    "copilot-sessions": "copilot",
    "copilot-session-detail": "copilot",
    "copilot-session-export": "copilot",
    "copilot-feedback": "copilot",
    "copilot-feedback-list": "copilot",
    "copilot-change-history": "copilot",
    "copilot-stream": "copilot",
    "copilot-inline-edit": "copilot",
    "copilot-selection-suggestions": "copilot",
    "copilot-selection-picks": "copilot",
    "copilot-work-item-suggestions": "copilot",
    "copilot-resume": "copilot",
    # One pending ``insert_visual`` proposal for the app's own Place action: the
    # visual the user saw and just approved by placing it (server-fixed tool).
    "copilot-proposal-create": "copilot",
    "copilot-proposal-repropose": "copilot",
    "copilot-proposal-undo": "copilot",
    "copilot-proposal-redo": "copilot",
    "copilot-plan-undo": "copilot",
    "copilot-attachments": "copilot",
    "copilot-turn-events": "copilot",
    "copilot-turn-cancel": "copilot",
    "copilot-agents": "copilot",
    "copilot-agent-detail": "copilot",
    "copilot-agent-runs": "copilot",
    "copilot-agent-settings": "copilot",
    "copilot-agent-approvers": "copilot",
    # Card 52's settings surface: the built-in catalogue, adding one, the
    # caller's own "My agents" switches, and a project admin's agent switches.
    # Card 51: what the agents did and cost, per rule (the monitoring screen).
    "copilot-agent-monitoring": "copilot",
    "copilot-agent-builtins": "copilot",
    "copilot-agent-builtin-add": "copilot",
    "copilot-agent-mine": "copilot",
    "project-agent-settings": "copilot",
    "copilot-suggestions": "copilot",
    "copilot-suggestion-decide": "copilot",
    "user-copilot-settings": "copilot",
    "copilot-user-memory": "copilot",
    "copilot-user-memory-clear": "copilot",
    "copilot-user-memory-detail": "copilot",
    # An interactive document's read-only API (plan 2e): the token a preview
    # frame acts with, and the one count route it needs. The frame's token is
    # accepted by plane.middleware.preview_token for GET/HEAD on the allowlist in
    # plane.utils.preview_token only — these two routes are the mint and the read.
    "project-vault-file-preview-token": "copilot",
    "copilot-preview-work-items-aggregate": "entity:work_item",
    # Work items.
    "project-issue": "entity:work_item",
    "project-issues-paginated": "entity:work_item",
    "project-issue-detail": "entity:work_item",
    "issue-detail-identifier": "entity:work_item",
    "issue-meta": "entity:work_item",
    "sub-issues": "entity:work_item",
    "issue-versions": "entity:work_item",
    # ``work-item-versions`` is the description-version route (``WorkItemDescriptionVersionEndpoint``)
    # and is served by the ``list_work_item_description_versions`` tool, which reads
    # ``IssueDescriptionVersion`` (description payload, saved_at, owned_by), and by
    # ``restore_work_item_description``, which writes one of those versions back.
    "work-item-versions": "entity:work_item",
    "project-issue-history": "entity:work_item",
    "project-issue-dates": "entity:work_item",
    "issue-relation": "entity:work_item",
    "project-issue-links": "entity:work_item",
    "project-issue-attachments": "entity:work_item",
    "project-issue-reactions": "entity:work_item",
    "project-issue-subscribers": "entity:work_item",
    "project-issue-archive": "entity:work_item",
    "project-issue-archive-unarchive": "entity:work_item",
    "deleted-issues": "entity:work_item",
    "bulk-archive-issues": "entity:work_item",
    "project-issues-bulk": "entity:work_item",
    "project-issue-search": "entity:work_item",
    "workspace-user-profile-issues": "entity:work_item",
    # Comments.
    "project-issue-comment": "entity:comment",
    "issue-comment-marks": "entity:comment",
    "issue-comment-thread-resolve": "entity:comment",
    "issue-description-comment-marks": "entity:comment",
    "issue-description-comments": "entity:comment",
    "issue-description-comment": "entity:comment",
    "issue-description-comment-thread-resolve": "entity:comment",
    "issue-description-comment-thread-delete": "entity:comment",
    "issue-description-comment-copilot": "entity:comment",
    "project-issue-comment-reactions": "entity:comment",
    # Modules.
    "project-modules": "entity:module",
    "module-archive-unarchive": "entity:module",
    "project-module-issues": "entity:module",
    "project-issue-module-links": "entity:module",
    "issue-module": "entity:module",
    "module-page": "entity:module",
    "workspace-modules": "entity:module",
    # Cycles.
    "project-cycle": "entity:cycle",
    "project-cycle-date": "entity:cycle",
    "cycle-archive-unarchive": "entity:cycle",
    "project-issue-cycle": "entity:cycle",
    "transfer-issues": "entity:cycle",
    "workspace-cycles": "entity:cycle",
    # Intake / inbox triage.
    "intake": "entity:intake_item",
    "intake-issue": "entity:intake_item",
    # Saved views.
    "project-view": "entity:view",
    "global-view": "entity:view",
    "global-view-issues": "entity:view",
    # Pages.
    "project-pages": "entity:page",
    "project-pages-summary": "entity:page",
    "page-versions": "entity:page",
    "page-description": "entity:page",
    "page-comments": "entity:page",
    "page-comment": "entity:page",
    "page-comment-reactions": "entity:page",
    "page-comments-unread": "entity:page",
    "page-comment-marks": "entity:page",
    "page-comment-thread-resolve": "entity:page",
    "page-comment-thread-delete": "entity:page",
    "page-comment-copilot": "entity:page",
    "page-duplicate": "entity:page",
    "page-live-access": "entity:page",
    "project-pages-access": "entity:page",
    "project-pages-lock-unlock": "entity:page",
    "project-page-archive-unarchive": "entity:page",
    # Stickies, quick links and drafts.
    "workspace-sticky": "entity:sticky",
    "workspace-quick-links": "entity:quick_link",
    "workspace-draft-issues": "entity:draft",
    "workspace-drafts-issues": "entity:draft",
    # Notifications.
    "notifications": "entity:notification",
    "unread-notifications": "entity:notification",
    "mark-all-read-notifications": "entity:notification",
    # Projects.
    "project": "entity:project",
    "project-archive-unarchive": "entity:project",
    "project-identifiers": "entity:project",
    "project-member-invite": "entity:project",
    # Members.
    "workspace-member": "entity:member",
    "workspace-member-details": "entity:member",
    "workspace-member-roles": "entity:member",
    "workspace-member-views-details": "entity:member",
    "project-member": "entity:member",
    "project-member-view": "entity:member",
    "user-project-roles": "entity:member",
    # Exports.
    "export-issues": "entity:export",
    # Webhooks.
    "webhooks": "entity:webhook",
    # Vault files.
    "project-vault-files": "entity:vault_file",
    "project-vault-file": "entity:vault_file",
    "project-vault-file-content": "entity:vault_file",
    "project-vault-folders": "entity:vault_file",
    "project-vault-folder": "entity:vault_file",
    "project-vault-upload": "entity:vault_file",
    "project-vault-download": "entity:vault_file",
    "project-vault-batch": "entity:vault_file",
    "project-vault-reorder": "entity:vault_file",
    "project-vault-trash": "entity:vault_file",
    "project-vault-trash-action": "entity:vault_file",
    "project-vault-activity": "entity:vault_file",
    "project-vault-download-zip": "entity:vault_file",
    "project-vault-file-document": "entity:vault_file",
    "project-vault-file-duplicate": "entity:vault_file",
    "project-vault-folder-duplicate": "entity:vault_file",
    # Document templates and template generation, reached through the template
    # tools (apply_template, fill_empty_sections, create_document_from_template,
    # regenerate/edit/flags — see ``entity_write_tools("template")`` and
    # ``TestTemplateRoutesFollowTheTools``).
    "project-templates": "entity:template",
    "project-template": "entity:template",
    "project-template-duplicate": "entity:template",
    "project-template-generate": "entity:template",
    "template-generations": "entity:template",
    "template-generation": "entity:template",
    "template-generation-list": "entity:template",
    "template-generation-target-list": "entity:template",
    "template-generation-resolve": "entity:template",
    "template-generation-flags": "entity:template",
    "template-generation-section-regenerate": "entity:template",
    "template-generation-dependants-regenerate": "entity:template",
    "template-generation-stop": "entity:template",
    "template-generation-stream": "entity:template",
    # Project settings — labels, states and estimates. These are writable
    # reference entities: the read side is covered by the registry's general
    # tools, and the write side by the label/state/estimate-point area tools.
    "workspace-labels": "entity:label",
    "project-issue-labels": "entity:label",
    "project-bulk-labels": "entity:label",
    "workspace-state": "entity:state",
    "project-states": "entity:state",
    "project-state": "entity:state",
    "workspace-estimate": "entity:estimate",
    "estimate-points": "entity:estimate",
    "bulk-create-estimate-points": "entity:estimate",
    "project-estimate-points": "entity:estimate",
}

# ---------------------------------------------------------------------------
# Excluded: routes the Copilot deliberately never touches, and why.
# ---------------------------------------------------------------------------

EXCLUDED_ROUTES: dict[str, str] = {
    # Per-user cycle display properties — the Copilot reaches cycles through the
    # cycle entity, but never writes a user's personal display preferences.
    "cycle-user-filters": "Per-user cycle and module display properties, not the Copilot's data surface.",
    # Intake / inbox (the legacy inbox aliases and the triage state endpoint stay
    # out of scope; the Copilot reads and triages intake items via its own entity).
    "inbox": "Legacy inbox aliases; the Copilot reaches intake items through the intake_item entity.",
    "inbox-issue": "Legacy inbox aliases; the Copilot reaches intake items through the intake_item entity.",
    "intake-state": "Intake states are not managed by the Copilot.",
    "intake-work-item-versions": "Intake and inbox submissions are not managed by the Copilot.",
    # Favourites.
    "user-favorite-cycle": "Favourites are per-user UI shortcuts, not workspace data.",
    "user-favorite-module": "Favourites are per-user UI shortcuts, not workspace data.",
    "user-favorite-pages": "Favourites are per-user UI shortcuts, not workspace data.",
    "user-favorite-view": "Favourites are per-user UI shortcuts, not workspace data.",
    "project-favorite": "Favourites are per-user UI shortcuts, not workspace data.",
    "workspace-user-favorites": "Favourites are per-user UI shortcuts, not workspace data.",
    "workspace-user-favorites-groups": "Favourites are per-user UI shortcuts, not workspace data.",
    # Analytics.
    "advance-analytics": "Analytics and dashboards are not the Copilot's data surface.",
    "advance-analytics-chart": "Analytics and dashboards are not the Copilot's data surface.",
    "advance-analytics-stats": "Analytics and dashboards are not the Copilot's data surface.",
    "analytic-view": "Analytics and dashboards are not the Copilot's data surface.",
    "default-analytics": "Analytics and dashboards are not the Copilot's data surface.",
    "export-analytics": "Analytics and dashboards are not the Copilot's data surface.",
    "plane-analytics": "Analytics and dashboards are not the Copilot's data surface.",
    "project-advance-analytics": "Analytics and dashboards are not the Copilot's data surface.",
    "project-advance-analytics-chart": "Analytics and dashboards are not the Copilot's data surface.",
    "project-advance-analytics-stats": "Analytics and dashboards are not the Copilot's data surface.",
    "project-analytics": "Analytics and dashboards are not the Copilot's data surface.",
    "saved-analytic-view": "Analytics and dashboards are not the Copilot's data surface.",
    "completed-graph": "Analytics and dashboards are not the Copilot's data surface.",
    "user-activity-graph": "Analytics and dashboards are not the Copilot's data surface.",
    "workspace-user-stats": "Analytics and dashboards are not the Copilot's data surface.",
    "user-workspace-dashboard": "Analytics and dashboards are not the Copilot's data surface.",
    # API tokens.
    "api-tokens": "API tokens are credentials and are never exposed to the Copilot.",
    "api-tokens-details": "API tokens are credentials and are never exposed to the Copilot.",
    # Sessions and sign-in lifecycle.
    "user-session": "Sessions are account infrastructure (sign-in lifecycle), never the Copilot's.",
    # Account / sign-in settings and instance admin.
    "accounts": "Account and sign-in settings, never the Copilot's data surface.",
    "users": "Account and sign-in settings and instance admin, never the Copilot's data surface.",
    "user-email-update": "Account and sign-in settings, never the Copilot's data surface.",
    "user-email-verify-code": "Account and sign-in settings, never the Copilot's data surface.",
    "user-onboard": "Account and sign-in settings, never the Copilot's data surface.",
    "user-tour": "Account settings (onboarding tour), never the Copilot's data surface.",
    "user-notification-preferences": "Account settings (notification preferences), never the Copilot's data surface.",
    "user-workspace": "Cross-workspace account membership, never the Copilot's data surface.",
    # Raw file assets — the Copilot reaches files through the vault entity instead.
    "asset-check": "Raw file assets; the Copilot reaches files via the vault entity.",
    "asset-restore": "Raw file assets; the Copilot reaches files via the vault entity.",
    "bulk-asset-update": "Raw file assets; the Copilot reaches files via the vault entity.",
    "duplicate-assets": "Raw file assets; the Copilot reaches files via the vault entity.",
    "file-assets": "Raw file assets; the Copilot reaches files via the vault entity.",
    "file-assets-restore": "Raw file assets; the Copilot reaches files via the vault entity.",
    "project-asset-download": "Raw file assets; the Copilot reaches files via the vault entity.",
    "static-file-asset": "Raw file assets; the Copilot reaches files via the vault entity.",
    "user-file-assets": "Raw file assets; the Copilot reaches files via the vault entity.",
    "workspace-asset-download": "Raw file assets; the Copilot reaches files via the vault entity.",
    "workspace-file-assets": "Raw file assets; the Copilot reaches files via the vault entity.",
    # Search and other infra the Copilot supersedes or bypasses.
    "importer": "The legacy AI-assistant importer, a separate feature from the Copilot.",
    "unsplash": "Unsplash image search, unrelated to the Copilot.",
    "global-search": "Global search aggregation endpoint; the Copilot searches through its own `search` tool.",
    "entity-search": "Entity search aggregation endpoint; the Copilot searches through its own `search` tool.",
    "timezone-list": "Timezone reference data, unrelated to the Copilot.",
    # Workspace membership and per-user UI preferences.
    "leave-workspace-members": "Workspace membership management, never the Copilot's data surface.",
    "workspace": "Workspace management (create, rename, delete a workspace), never the Copilot's data surface.",
    "workspace-invitations": "Workspace invitations, never the Copilot's data surface.",
    "workspace-join": "Workspace invitations, never the Copilot's data surface.",
    "project-join": "Project invitations, never the Copilot's data surface.",
    "user-project-invitations": "Project invitations, never the Copilot's data surface.",
    "user-workspace-invitations": "Workspace invitations, never the Copilot's data surface.",
    "project-deploy-board": "Deploy board integrations, never the Copilot's data surface.",
    "workspace-availability": "Workspace slug availability check, never the Copilot's data surface.",
    "workspace-home-preference": "Per-user UI preference, never the Copilot's data surface.",
    "workspace-overview-stats": "Per-user home dashboard stats, never the Copilot's data surface.",
    "workspace-issues-distribution": "Per-user home dashboard stats, never the Copilot's data surface.",
    "workspace-ai-summary": "Per-user home dashboard widget (AI day-summary), never the Copilot's data surface.",
    "project-activity": "Home dashboard widget (aggregated project feed) data, never the Copilot's data surface.",
    "workspace-recent-visits": "Per-user UI preference (recent visits), never the Copilot's data surface.",
    "workspace-resume": "Per-user home dashboard widget (Resume list), never the Copilot's data surface.",
    "workspace-pinned-items": "Per-user UI preference (pinned items), never the Copilot's data surface.",
    "workspace-pinned-items-toggle": "Per-user UI preference (pinned items), never the Copilot's data surface.",
    "workspace-themes": "Per-user UI preference (themes), never the Copilot's data surface.",
    "workspace-user-filters": "Per-user UI preference (filters), never the Copilot's data surface.",
    "workspace-user-preference": "Per-user UI preference (sidebar), never the Copilot's data surface.",
    "workspace-project-details": "Per-user UI preference (last visited workspace), never the Copilot's data surface.",
    "project-member-preference": "Per-user UI preference (project display), never the Copilot's data surface.",
    "project-issue-display-properties": "Per-user UI preference (issue display), never the Copilot's data surface.",
    "user-activities": "The user's activity feed, never the Copilot's data surface.",
    "workspace-user-activity": "A member's activity feed, never the Copilot's data surface.",
    "export-workspace-user-activity": "Exporting a member's activity feed, never the Copilot's data surface.",
    "workspace-user-profile-page": "Aggregated member profile page, never the Copilot's data surface.",
}

# The categories the spec says the exclusion list must cover. The coverage test
# asserts each has at least one route excluded for that reason.
MANDATED_EXCLUSION_KEYWORDS: tuple[str, ...] = (
    "cycle",
    "intake",
    "favourite",
    "analytic",
    "token",
    "session",
    "account",
    "instance",
)


def coverage_for(name: str) -> tuple[str | None, str | None]:
    """The two-table answer for one route name: ``(registered_value, reason)``.

    Exactly one of the two is set; the other is ``None``.
    """
    if name in REGISTERED_ROUTES:
        return REGISTERED_ROUTES[name], None
    if name in EXCLUDED_ROUTES:
        return None, EXCLUDED_ROUTES[name]
    return None, None
