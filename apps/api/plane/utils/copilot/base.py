# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The Copilot tool registry: one place per tool.

Every tool the Copilot can call is a :class:`Tool` declared in one of the area
modules under ``plane.utils.copilot.tools``. A ``Tool`` carries its schema, its
read/write handler, its approval-card description, its activity line and its
proposal validation all in one place, so adding or changing a tool touches a
single file.

The registry auto-derives the tier sets (``READ_TOOLS``, ``MUTATING_TOOLS``,
``DESTRUCTIVE_TOOLS`` and ``ALL_TOOLS``) from the declared tools — the tier is a
field on the tool, not a hand-maintained set that can drift from the handler.
"""

from __future__ import annotations

import logging
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Callable, Optional

logger = logging.getLogger("plane.api")


# Tool tiers. Reads run immediately inside the streaming loop; writes are
# proposed and approved; destructive writes sit on the separate red card.
READ = "read"
MUTATING = "mutating"
DESTRUCTIVE = "destructive"


@dataclass
class Tool:
    """One Copilot tool: schema, tier, and the code that runs it.

    Exactly one of ``run`` (read tier) or ``execute`` (write tiers) is set. The
    remaining callables are optional hooks that default to a sensible
    fallback.
    """

    name: str
    tier: str
    area: str
    schema: dict
    # The OpenAPI-style function schema, ``{"type": "function", "function": {...}}``.
    run: Optional[Callable] = None
    # ``(user, slug, args) -> dict`` for a read tool.
    execute: Optional[Callable] = None
    # ``(user, slug, args) -> dict`` for a write tool.
    describe: Optional[Callable] = None
    # ``(user, slug, args, ...) -> str`` approval-card line.
    activity_line: Optional[Callable] = None
    # ``(args, index, total) -> str`` status line during a read.
    validate: Optional[Callable] = None
    # ``(user, slug, args) -> Optional[str]`` proposal problem, or None.
    editable_fields: frozenset = field(default_factory=frozenset)
    # Keys a resume decision may override on the approval card.
    entity: Optional[str] = None
    # The copilot_registry entity this tool reads (general tools only).
    workspace: bool = False
    # True when the tool is scoped to the acting user/workspace, not a project.
    snapshot: Optional[Callable] = None
    # ``(user, slug, args, project, project_id) -> dict``: the before/after state
    # of the touched fields, captured around execution for the undo diff.
    inverse: Optional[Callable] = None
    # ``(args, before, result) -> dict``: a pure function returning the undo plan
    # — ``{"undoable": true, "steps": […], "summary": "…"}`` or, for a write that
    # cannot be undone, ``{"undoable": false, "reason": "…"}``. ``None`` on a
    # write tool that neither implements an inverse nor opts out is a coverage
    # error, caught by ``test_ai_copilot_undo``.
    undoable: Optional[bool] = None
    # ``(user, slug, args) -> None``: resolve what ``activity_line`` needs
    # (an id's display name) before the line is built, on the connection that
    # will serve the read. Optional; never raises.
    prime: Optional[Callable] = None
    # ``False`` marks a write as explicitly not undoable (its card says so); any
    # other value is derived from whether ``inverse`` is set.
    no_undo_reason: str = ""
    # Why a ``undoable=False`` tool cannot be undone, shown on the applied card.

    #: Whether the tool is destructive (drives the red approval card).
    @property
    def is_destructive(self) -> bool:
        return self.tier == DESTRUCTIVE

    #: Whether the tool is a pure read (runs inside the loop, never proposed).
    @property
    def is_read(self) -> bool:
        return self.tier == READ

    #: Whether a write is undoable (has an inverse) — read tools are never undoable.
    @property
    def is_undoable(self) -> bool:
        return self.inverse is not None


ToolHandler = Callable[[object, str, dict], dict]

# Name labels: ``{tool name: (args) -> "a verb phrase"}`` for the tools whose
# assembled line names only its target ("Reading the page "Renewals"").
#
# They exist for one reason: when a workspace switches model-written step titles
# on, the model is shown a plain verb phrase for the *action* ("Reading a page")
# beside the call, so its title agrees with the step. A name label lives next to
# its tool but is deliberately not ``Tool.activity_line``: the activity line is
# the panel's line and a coverage-test contract, and a name label is never shown
# on its own. ``test_ai_copilot_activity_lines`` gates these too — a label here
# that does not exist, or an unregistered label, fails the suite.
#
# Each one must be total: with nothing supplied it still returns a verb phrase,
# never an id, never ``""``.
NAME_LABELS: dict[str, Callable] = {}


def register_name_label(name: str, label: Callable) -> None:
    """Declare the verb phrase a model-written title is written beside."""
    NAME_LABELS[name] = label


def tool_name_label(tool: str, args=None) -> str:
    """The verb phrase for ``tool``, or ``""`` when it declares none.

    Never raises: a label that throws is a missing label, and a missing label
    just leaves the title to read the tool's action from its name.
    """
    label = NAME_LABELS.get(tool)
    if label is None:
        return ""
    try:
        text = " ".join(str(label(args if isinstance(args, dict) else {}) or "").split())
    except Exception:  # noqa: BLE001 - a name label must never raise
        return ""
    return text



class ToolRegistry:
    """All declared Copilot tools, keyed by name, with derived tier sets."""

    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> Tool:
        if tool.name in self._tools:
            raise ValueError(f"Duplicate copilot tool registered: {tool.name}")
        if tool.is_read and tool.run is None:
            raise ValueError(f"Read tool {tool.name} has no `run` handler")
        if not tool.is_read and tool.execute is None:
            raise ValueError(f"Write tool {tool.name} has no `execute` handler")
        if tool.schema.get("function", {}).get("name") != tool.name:
            raise ValueError(
                f"Tool {tool.name} schema name does not match: "
                f"{tool.schema.get('function', {}).get('name')!r}"
            )
        self._tools[tool.name] = tool
        return tool

    def get(self, name: str) -> Optional[Tool]:
        return self._tools.get(name)

    def __contains__(self, name: str) -> bool:
        return name in self._tools

    def __iter__(self):
        return iter(self._tools.values())

    def all(self) -> list[Tool]:
        return list(self._tools.values())

    def schema_dicts(self) -> list[dict]:
        return [tool.schema for tool in self._tools.values()]

    @property
    def read_tools(self) -> set[str]:
        return {tool.name for tool in self._tools.values() if tool.is_read}

    @property
    def mutating_tools(self) -> set[str]:
        return {tool.name for tool in self._tools.values() if tool.tier == MUTATING}

    @property
    def destructive_tools(self) -> set[str]:
        return {tool.name for tool in self._tools.values() if tool.is_destructive}

    @property
    def all_tools(self) -> set[str]:
        return set(self._tools)


# The single registry instance. Area modules import it and register their tools;
# ``ai_copilot`` reads from it and re-exports the derived sets so the existing
# import paths keep working.
registry = ToolRegistry()

# Aggregate helpers imported through ``tool``/``tools`` below to keep the public
# tier sets separate from the registry internals.

# The four general tools the Copilot always has, regardless of what is on screen
# or what a workspace admin has switched off. They read every entity in
# ``copilot_registry`` through Plane's existing views and serializers, so the
# model never needs one bespoke tool per entity.
GENERAL_TOOLS = {"describe", "list", "get", "search"}


@contextmanager
def acting_as(user):
    """Run a block with ``crum``'s current-user hook set to ``user``.

    Write tools run under ``crum`` so authorship, activity logging and HTML
    sanitization behave exactly as they do for a request from the UI. This
    context manager replaces the ~15 scattered ``set_current_user`` /
    ``set_current_user(None)`` pairs, restoring the previous value on exit so
    nested calls cannot leak a user.
    """
    from crum import get_current_user, set_current_user

    previous = get_current_user()
    set_current_user(user)
    try:
        yield
    finally:
        if previous is None:
            set_current_user(None)
        else:
            set_current_user(previous)