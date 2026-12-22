# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The inline-surface switches a copilot answer honours.

Every surface that changes how a copilot answer looks, or where inline AI
writes for you, has two switches on ``UserCopilotSettings``: a workspace-admin
allow switch (``<surface>_workspace_enabled``) and the signed-in person's own
switch (``<surface>_enabled``). A surface is on only when both allow it, and a
field that was never set defaults ON (the default for a new user).

An admin may also record the allow switch on ``Workspace.ai_settings`` under
:data:`SURFACES_KEY` (``{"comments": false, ...}``). That value wins when it is
present, so an admin can close a surface for the whole workspace without
writing every member's row; the per-user column stays as the fallback for
workspaces whose admin has not saved that key yet. Either way the resolver
judges one "workspace allows this" answer, and a person's own switch can only
narrow it.

The list lives here, not in the view, because the serializer, the settings
endpoint, the resolver and the tests all read the same set: adding a surface is
one entry and the API reports it automatically.
"""

from __future__ import annotations

from plane.db.models import UserCopilotSettings

#: The key under ``Workspace.ai_settings`` holding the admin allow switches.
SURFACES_KEY = "surfaces"

# (surface key, workspace-admin field, per-person field, plain-language label)
COPILOT_SURFACES: tuple[tuple[str, str, str], ...] = (
    ("rich_results", "rich_results_workspace_enabled", "rich_results_enabled"),
    ("sources", "sources_workspace_enabled", "sources_enabled"),
    ("insert_into_page", "insert_into_page_workspace_enabled", "insert_into_page_enabled"),
    # The "everything is one click away" entry points: the Ask-copilot headers,
    # the row menus, the Power-K command, the comment actions, the create-form
    # suggestions and the launcher.
    ("inline_entries", "inline_entries_workspace_enabled", "inline_entries_enabled"),
    # The places inline AI writes for you, one surface each.
    ("comments", "comments_workspace_enabled", "comments_enabled"),
    ("create_form", "create_form_workspace_enabled", "create_form_enabled"),
    ("intake", "intake_workspace_enabled", "intake_enabled"),
    ("chat_slash", "chat_slash_workspace_enabled", "chat_slash_enabled"),
)

#: One plain sentence per surface, so every settings screen says the same thing
#: and no screen has to invent its own wording.
SURFACE_EXPLANATIONS: dict[str, str] = {
    "rich_results": "Show work items and charts as cards in the chat instead of plain text.",
    "sources": "List the pages, work items and files an answer was based on.",
    "insert_into_page": "Let an answer be added to a page with one click.",
    "inline_entries": "Put an Ask copilot button on screens, row menus and the command palette.",
    "comments": "Offer help writing comments, such as tidying up a rough note.",
    "create_form": "Suggest a title and description while someone fills in a new work item.",
    "intake": "Help sort and answer requests as they arrive in intake.",
    "chat_slash": "Let people reach the copilot with @-mentions and slash commands in chat.",
}

# Every switch field, in the order the API sends them.
SURFACE_FIELDS: tuple[str, ...] = tuple(
    field
    for _surface, workspace_field, personal_field in COPILOT_SURFACES
    for field in (workspace_field, personal_field)
)


def default_surface_payload() -> dict[str, bool]:
    """Every switch at its default (ON), for a user who has never saved one."""
    return {field: True for field in SURFACE_FIELDS}


def surface_payload(settings_row: UserCopilotSettings | None) -> dict[str, bool]:
    """The flat switches for a settings row, or the defaults when there is none.

    ``getattr`` keeps this tolerant of a row loaded through an older schema
    (the field exists on the model, so a normal row always has it).
    """
    if settings_row is None:
        return default_surface_payload()
    return {field: bool(getattr(settings_row, field, True)) for field in SURFACE_FIELDS}


def workspace_surface_overrides(workspace) -> dict[str, bool]:
    """The admin allow switches stored on ``Workspace.ai_settings``.

    Only keys the admin actually saved are returned, so a workspace that never
    touched the new key keeps reading each member's legacy column.
    """
    raw = (getattr(workspace, "ai_settings", None) or {}).get(SURFACES_KEY)
    if not isinstance(raw, dict):
        return {}
    valid = {surface for surface, _workspace_field, _personal_field in COPILOT_SURFACES}
    return {key: bool(value) for key, value in raw.items() if key in valid}


def surface_payload_for(settings_row: UserCopilotSettings | None, workspace=None) -> dict[str, bool]:
    """The flat switches with the workspace's saved overrides applied over a row.

    The workspace value wins when present (an admin closed or opened the
    surface for everyone); otherwise the row's own admin column is the answer.
    """
    payload = surface_payload(settings_row)
    overrides = workspace_surface_overrides(workspace)
    if not overrides:
        return payload
    for surface, workspace_field, _personal_field in COPILOT_SURFACES:
        if surface in overrides:
            payload[workspace_field] = overrides[surface]
    return payload


def effective_surface(
    settings_row: UserCopilotSettings | None,
    surface: str,
    workspace=None,
) -> bool:
    """Whether one surface is on: the workspace allows it and the person kept it on."""
    payload = surface_payload_for(settings_row, workspace)
    for key, workspace_field, personal_field in COPILOT_SURFACES:
        if key == surface:
            return payload[workspace_field] and payload[personal_field]
    raise KeyError(f"Unknown copilot surface: {surface}")


def effective_surfaces(settings_row: UserCopilotSettings | None, workspace=None) -> dict[str, dict]:
    """Every surface, its final answer, and why — for the one settings payload.

    Each entry carries ``enabled`` (the answer that matters), the two switches
    behind it, and the reason a surface is off, in plain words: ``workspace``
    when an admin closed it, ``personal`` when the person turned it off, or
    ``None`` when it is on.
    """
    payload = surface_payload_for(settings_row, workspace)
    result: dict[str, dict] = {}
    for surface, workspace_field, personal_field in COPILOT_SURFACES:
        workspace_allows = payload[workspace_field]
        personal_allows = payload[personal_field]
        if not workspace_allows:
            blocked_by = "workspace"
        elif not personal_allows:
            blocked_by = "personal"
        else:
            blocked_by = None
        result[surface] = {
            "enabled": workspace_allows and personal_allows,
            "workspace_enabled": workspace_allows,
            "personal_enabled": personal_allows,
            "explanation": SURFACE_EXPLANATIONS.get(surface, ""),
            "blocked_by": blocked_by,
        }
    return result
