# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The inline-surface switches an answer honours (card 41).

A surface is on only when the workspace admin allows it *and* the person kept it
on; a field that was never set defaults ON, so a new user sees everything.
"""

import pytest

from plane.db.models import UserCopilotSettings
from plane.utils.copilot_surfaces import COPILOT_SURFACES, SURFACE_FIELDS, effective_surface, surface_payload


@pytest.mark.unit
def test_every_surface_is_reported_and_defaults_on():
    # Cards + charts, Sources, Insert into page, the inline entry points, and the
    # four places inline AI writes for you (comments, the create form, intake and
    # chat @-mentions / slash commands): two switches each.
    assert {key for key, _workspace, _personal in COPILOT_SURFACES} == {
        "rich_results",
        "sources",
        "insert_into_page",
        "inline_entries",
        "comments",
        "create_form",
        "intake",
        "chat_slash",
    }
    expected = {
        field
        for _key, workspace_field, personal_field in COPILOT_SURFACES
        for field in (workspace_field, personal_field)
    }
    assert set(SURFACE_FIELDS) == expected
    # No settings row yet (a brand-new user): every surface is on.
    assert surface_payload(None) == {field: True for field in SURFACE_FIELDS}


@pytest.mark.unit
def test_surface_switches_are_on_the_settings_model():
    # The API's field list is only valid if every switch is a real model field.
    names = {field.name for field in UserCopilotSettings._meta.get_fields()}
    for field in SURFACE_FIELDS:
        assert field in names, field


@pytest.mark.unit
def test_effective_surface_needs_both_switches():
    row = UserCopilotSettings(
        rich_results_workspace_enabled=True,
        rich_results_enabled=False,
        sources_workspace_enabled=False,
        sources_enabled=True,
        insert_into_page_workspace_enabled=True,
        insert_into_page_enabled=True,
    )
    # The person turned cards off.
    assert effective_surface(row, "rich_results") is False
    # The admin closed Sources for everyone.
    assert effective_surface(row, "sources") is False
    # Nothing touched Insert into page.
    assert effective_surface(row, "insert_into_page") is True


@pytest.mark.unit
def test_unknown_surface_is_rejected():
    with pytest.raises(KeyError):
        effective_surface(None, "not_a_surface")
