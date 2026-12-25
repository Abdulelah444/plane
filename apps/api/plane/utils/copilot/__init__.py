# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The Copilot tool registry and its area modules.

Importing this package registers every Copilot tool on the shared
:data:`registry` and derives the tier sets (:data:`READ_TOOLS`,
:data:`MUTATING_TOOLS`, :data:`DESTRUCTIVE_TOOLS`, :data:`ALL_TOOLS`,
:data:`WORKSPACE_TOOLS`). ``plane.utils.ai_copilot`` re-exports these names so
the existing import paths keep working.
"""

from plane.utils.copilot.base import (
    DESTRUCTIVE,
    GENERAL_TOOLS,
    MUTATING,
    READ,
    Tool,
    ToolRegistry,
    acting_as,
    register_name_label,
    registry,
    tool_name_label,
)
from plane.utils.copilot import tools as _tools  # noqa: F401  (registers areas)

# Undo annotation (``copilot_undo.annotate``) runs in ``plane.utils.ai_copilot``
# once every area has imported — keeping it out of this package avoids a
# ``copilot_undo`` → ``copilot`` → ``copilot_undo`` import cycle, since
# ``copilot_undo`` itself imports ``_helpers`` from this package.


def _derive_sets():
    """Return the tier/work sets derived from the registered tools."""
    read = registry.read_tools
    mutating = registry.mutating_tools
    destructive = registry.destructive_tools
    all_tools = registry.all_tools
    workspace = {
        tool.name
        for tool in registry
        if getattr(tool, "workspace", False)
    }
    return read, mutating, destructive, all_tools, workspace


READ_TOOLS, MUTATING_TOOLS, DESTRUCTIVE_TOOLS, ALL_TOOLS, WORKSPACE_TOOLS = _derive_sets()


__all__ = [
    "ALL_TOOLS",
    "DESTRUCTIVE",
    "DESTRUCTIVE_TOOLS",
    "GENERAL_TOOLS",
    "MUTATING",
    "MUTATING_TOOLS",
    "READ",
    "READ_TOOLS",
    "WORKSPACE_TOOLS",
    "Tool",
    "ToolRegistry",
    "acting_as",
    "registry",
]