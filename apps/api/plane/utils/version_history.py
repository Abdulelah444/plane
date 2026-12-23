# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""How much description history a workspace keeps, and how it is coalesced.

Description versions (``IssueDescriptionVersion`` for work items,
``PageVersion`` for pages) are capped per entity and deduplicated on every save.
Both numbers used to be literals — ``row_num__gt=20`` in the cleanup tasks and a
``600`` in the version tasks — so changing them meant a deploy.

Two layers decide them now, widest first:

* **Instance** — ``VERSION_HISTORY_LIMIT`` and ``VERSION_DEDUP_WINDOW_SECONDS``
  environment variables (``plane/settings/common.py``), the default every
  workspace gets.
* **Workspace** — a workspace admin's own values for **how many versions to
  keep**. Only the cap is a workspace setting: the dedup window is a save-path
  behaviour, not a visible one, so it stays an instance-wide deployment
  decision.

A third rule lives here too: **content dedup**. A save that would record a
version identical to the one just before it is a no-op and is skipped, so it
never consumes a slot. Without it, an editor that re-saves unchanged HTML (or a
copilot turn that proposes a no-op edit) would push real history out the window.

Everything reads through the functions below, so the cleanup task, the two
version tasks and the API all agree on the same numbers.
"""

from __future__ import annotations

from dataclasses import dataclass

from django.conf import settings

# The key a workspace admin's own cap is stored under, on ``Workspace.ai_settings``.
VERSION_HISTORY_LIMIT_KEY = "version_history_limit"

_MIN_LIMIT = 1
_MAX_LIMIT = 1000
_MIN_WINDOW = 1
_MAX_WINDOW = 86_400


def _as_int(value, default: int, *, low: int, high: int) -> int:
    """A whole number inside ``[low, high]``, or ``default`` when it is not one."""
    if isinstance(value, bool):
        return default
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return number if low <= number <= high else default


def instance_history_limit() -> int:
    """The instance-wide default cap (``VERSION_HISTORY_LIMIT``)."""
    return _as_int(
        getattr(settings, "VERSION_HISTORY_LIMIT", 20),
        20,
        low=_MIN_LIMIT,
        high=_MAX_LIMIT,
    )


def instance_dedup_window() -> int:
    """The instance-wide dedup window in seconds (``VERSION_DEDUP_WINDOW_SECONDS``)."""
    return _as_int(
        getattr(settings, "VERSION_DEDUP_WINDOW_SECONDS", 600),
        600,
        low=_MIN_WINDOW,
        high=_MAX_WINDOW,
    )


def history_limit(workspace=None) -> int:
    """How many versions to keep per entity, for ``workspace`` or the instance.

    ``None`` (a task with no workspace in hand) answers the instance default.
    """
    default = instance_history_limit()
    if workspace is None:
        return default
    settings_block = getattr(workspace, "ai_settings", None) or {}
    raw = settings_block.get(VERSION_HISTORY_LIMIT_KEY) if isinstance(settings_block, dict) else None
    return _as_int(raw, default, low=_MIN_LIMIT, high=_MAX_LIMIT)


def dedup_window() -> int:
    """The per-author quiet window (seconds) before a save becomes a new version."""
    return instance_dedup_window()


def history_limits() -> dict:
    """The bounds the settings API accepts and the UI shows."""
    return {"min": _MIN_LIMIT, "max": _MAX_LIMIT, "window_min": _MIN_WINDOW, "window_max": _MAX_WINDOW}


def is_content_change(previous_html, next_html) -> bool:
    """Whether two stored descriptions are a real change.

    Compares the HTML payload versions store; ``None`` and the empty paragraph
    both mean "empty", so clearing an already-empty description is not a change.
    """
    normalised_previous = "<p></p>" if previous_html in (None, "") else previous_html
    normalised_next = "<p></p>" if next_html in (None, "") else next_html
    return normalised_previous != normalised_next


@dataclass
class VersionDecision:
    """What a save should do with a version row.

    ``action`` is one of:

    * ``"skip"`` — nothing to record: the content is identical to the latest
      version, so this save is a no-op.
    * ``"update"`` — the same author saved again inside the window; refresh the
      existing row instead of spending a new slot.
    * ``"create"`` — record a new version.
    """

    action: str
    version: object = None


def decide_version(version, user_id, content_html, *, now=None) -> VersionDecision:
    """Decide how a save of ``content_html`` should be recorded.

    ``version`` is the latest stored version (or ``None``). Content dedup is
    checked first and for *any* author: an identical payload is a no-op whoever
    sent it. Only then does the same-author window decide update vs create.
    """
    if version is None:
        return VersionDecision("create", None)

    if not is_content_change(getattr(version, "description_html", None), content_html):
        return VersionDecision("skip", version)

    window = dedup_window()
    if user_id is not None and str(getattr(version, "owned_by_id", "")) == str(user_id):
        if now is None:
            from django.utils import timezone

            now = timezone.now()
        saved_at = getattr(version, "last_saved_at", None)
        if saved_at is not None:
            elapsed = (now - saved_at).total_seconds()
            # A negative elapsed means a clock that moved backwards; treat it as
            # "just now" rather than as an expired window.
            if elapsed <= window:
                return VersionDecision("update", version)

    return VersionDecision("create", None)
