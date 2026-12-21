# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Plan cards: group a large multi-step turn into one approval.

A turn that proposes a handful of writes is reviewed card-by-card. A turn that
proposes a *large* job — many cards, or a few cards touching many items — is
reviewed as one **plan**: an ordered list of steps, each step a write with its
own items and before/after diff, plus a total ("143 items in 3 projects"). One
Approve runs the whole plan; the user can untick steps or items first.

The grouping decision is a pure function of the proposed actions and the
workspace's thresholds, so it is unit-testable without a database. The plan
*row* (``CopilotPlan``) is the server's record of the grouped job, exactly as
``CopilotProposal`` is the record of a single write: its id is the idempotency
key the resume endpoint locks on, and a reload reads the real status back.
"""

from __future__ import annotations

from typing import Optional

#: Argument keys that hold a list of the entities a write touches. Used to count
#: "items" for the plan threshold and the hard cap. A key not listed here counts
#: as one item (the write itself), so a single-item tool never trips a threshold
#: by accident.
_ITEM_LIST_KEYS = (
    "items",
    "identifiers",
    "ids",
    "work_item_ids",
    "issue_ids",
    "module_ids",
    "page_ids",
    "project_ids",
    "view_ids",
    "webhook_ids",
    "member_ids",
    "assignee_ids",
    "label_ids",
    "subscriber_ids",
    "reaction_ids",
    "link_ids",
    "attachment_ids",
    "relation_ids",
    "sticky_ids",
    "quick_link_ids",
    "draft_ids",
    "notification_ids",
    "template_ids",
    "vault_file_ids",
    "folder_ids",
)

#: Default workspace thresholds. ``plan_threshold_cards`` is the number of
#: proposed cards at or above which a turn becomes a plan; ``plan_threshold_items``
#: is the number of items at or above which it becomes a plan even with few
#: cards. ``max_items_per_change`` is the hard cap: a single write touching more
#: items than this is refused with a clear message instead of being proposed.
DEFAULT_PLAN_THRESHOLD_CARDS = 3
DEFAULT_PLAN_THRESHOLD_ITEMS = 20
DEFAULT_MAX_ITEMS_PER_CHANGE = 500


def _as_int(value, default: int) -> int:
    """A positive integer from a settings value, or ``default`` when unset/garbage."""
    if isinstance(value, bool):
        return default
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return number if number > 0 else default


def plan_threshold_cards(workspace) -> int:
    """The card count at or above which a turn groups into a plan."""
    settings = getattr(workspace, "ai_settings", None) or {}
    return _as_int(settings.get("plan_threshold_cards"), DEFAULT_PLAN_THRESHOLD_CARDS)


def plan_threshold_items(workspace) -> int:
    """The item count at or above which a turn groups into a plan."""
    settings = getattr(workspace, "ai_settings", None) or {}
    return _as_int(settings.get("plan_threshold_items"), DEFAULT_PLAN_THRESHOLD_ITEMS)


def max_items_per_change(workspace) -> int:
    """The hard cap on items a single write may touch."""
    settings = getattr(workspace, "ai_settings", None) or {}
    return _as_int(settings.get("max_items_per_change"), DEFAULT_MAX_ITEMS_PER_CHANGE)


def count_items(tool: str, args: dict) -> int:
    """How many entities a proposed write touches.

    A write that names a list of items (``items``, ``identifiers``, …) counts
    that list's length; a single-item write counts as one. Never zero: a write
    that touches nothing is a no-op the proposal path already rejects.
    """
    if not isinstance(args, dict):
        return 1
    for key in _ITEM_LIST_KEYS:
        value = args.get(key)
        if isinstance(value, list):
            return len(value)
    return 1


def total_items(actions: list[dict]) -> int:
    """The number of items across every proposed action in a turn."""
    return sum(count_items(a.get("tool") or "", a.get("arguments") or {}) for a in actions)


def should_group(workspace, actions: list[dict]) -> bool:
    """Whether a turn's proposed actions should be reviewed as one plan.

    True when the turn proposes at least ``plan_threshold_cards`` cards, or when
    the cards together touch at least ``plan_threshold_items`` items. A single
    card is never grouped, whatever its item count — one card is already one
    approval.
    """
    if len(actions) < 2:
        return False
    if len(actions) >= plan_threshold_cards(workspace):
        return True
    return total_items(actions) >= plan_threshold_items(workspace)


def over_cap(workspace, tool: str, args: dict) -> Optional[str]:
    """A clear message when a single write exceeds the hard item cap, else ``None``.

    The cap is a safety rail, not a grouping threshold: a write that would touch
    more items than the workspace allows is refused before it becomes a card or
    a plan step, so the model can split it instead of silently doing too much.
    """
    cap = max_items_per_change(workspace)
    if count_items(tool, args) > cap:
        return (
            f"This change touches {count_items(tool, args)} items, more than the "
            f"workspace limit of {cap} per change. Split it into smaller changes."
        )
    return None


def build_plan_payload(plan, steps: list[dict]) -> dict:
    """The wire shape the panel renders for one plan card.

    ``steps`` are the ordered step descriptors (each already carrying its
    proposal id, tool, arguments, description, editable fields and diff). The
    payload adds the plan's own id, its total, and its expiry, so the panel can
    render one Approve for the whole job and untick steps or items.
    """
    return {
        "id": str(plan.id),
        "kind": "plan",
        "steps": steps,
        "total": {
            "items": sum(s.get("item_count", 1) for s in steps),
            "steps": len(steps),
        },
        "proposed_at": plan.created_at.isoformat(),
        "expires_at": plan.expires_at.isoformat(),
    }