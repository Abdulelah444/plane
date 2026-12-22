# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The inline-surface switches a copilot answer honours.

Every surface that changes how an answer looks (the per-message action bar, the
follow-up chips, app-native cards and charts, the Sources list, and Insert into
page) has two switches on ``UserCopilotSettings``: a workspace-admin allow
switch (``<surface>_workspace_enabled``) and the signed-in person's own switch
(``<surface>_enabled``). A surface is on only when both allow it, and a field
that was never set defaults ON (the default for a new user).

The list lives here, not in the view, because the serializer, the settings
endpoint and the tests all read the same set: adding a surface is one entry and
the API reports it automatically.
"""

from __future__ import annotations

from plane.db.models import UserCopilotSettings

# (surface key, workspace-admin field, per-person field)
COPILOT_SURFACES: tuple[tuple[str, str, str], ...] = (
    ("rich_results", "rich_results_workspace_enabled", "rich_results_enabled"),
    ("sources", "sources_workspace_enabled", "sources_enabled"),
    ("insert_into_page", "insert_into_page_workspace_enabled", "insert_into_page_enabled"),
    # The "everything is one click away" entry points: the Ask-copilot headers,
    # the row menus, the Power-K command, the comment actions, the create-form
    # suggestions and the launcher.
    ("inline_entries", "inline_entries_workspace_enabled", "inline_entries_enabled"),
)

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


def effective_surface(settings_row: UserCopilotSettings | None, surface: str) -> bool:
    """Whether one surface is on: the workspace allows it and the person kept it on."""
    payload = surface_payload(settings_row)
    for key, workspace_field, personal_field in COPILOT_SURFACES:
        if key == surface:
            return payload[workspace_field] and payload[personal_field]
    raise KeyError(f"Unknown copilot surface: {surface}")
