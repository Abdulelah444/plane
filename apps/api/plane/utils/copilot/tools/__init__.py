# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Copilot tool areas.

Each module under this package declares the ``Tool`` objects for one area of
Plane (work items, modules, pages, the vault, …). Importing a module registers
its tools on the shared registry in ``plane.utils.copilot.base``, so nothing is
registered until its area is imported. ``plane.utils.copilot`` imports every
area once at startup.
"""

from plane.utils.copilot.tools import (  # noqa: F401
    agents,
    analytics,
    comments,
    cycles,
    documents,
    exports,
    intake,
    memory,
    modules,
    notifications,
    pages,
    personal,
    projects,
    settings,
    templates,
    vault,
    views,
    visuals,
    webhooks,
    work_items,
)

__all__ = [
    "agents",
    "analytics",
    "comments",
    "cycles",
    "documents",
    "exports",
    "intake",
    "memory",
    "modules",
    "notifications",
    "pages",
    "personal",
    "projects",
    "settings",
    "templates",
    "vault",
    "views",
    "visuals",
    "webhooks",
    "work_items",
]