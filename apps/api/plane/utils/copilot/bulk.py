# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""All-or-nothing bulk writes, and the scope preview/execution re-check.

Two safety guarantees for the Copilot's mass-edit tools live here, shared by the
``work_items``, ``modules`` and (future) bulk tools:

* **Atomicity** — :func:`bulk_apply` runs one write per item inside a single
  database transaction (a savepoint when the caller is already inside one). The
  first item that raises rolls the whole batch back, so a change either fully
  applies or does not apply at all, and the error names the failing item and the
  reason instead of leaving a half-written pile for the model to guess at.

* **Scope drift** — :func:`scope_snapshot` records how many items a saved-view /
  filter scope matched at proposal time, and :func:`scope_drift` re-resolves that
  scope at execution and reports when a different number of items now match. The
  caller uses that to ask the user to approve again instead of silently applying
  to a set that has grown or shrunk since the card was shown.
"""

from __future__ import annotations

from typing import Callable, Optional

from django.db import transaction

from plane.utils.copilot._helpers import _resolve_project, _scope_ids


# ---------------------------------------------------------------------------
# Atomicity
# ---------------------------------------------------------------------------


class BulkRollback(Exception):
    """Internal: one item of a bulk write failed, so the whole batch must roll back."""

    def __init__(self, identifier: str, reason: str):
        self.identifier = identifier
        self.reason = reason
        super().__init__(f"{identifier}: {reason}")


def _exception_reason(exc: BaseException) -> str:
    """A short, safe description of an exception (mirrors ``ai_copilot``'s).

    Kept local so this module has no import edge back into the turn loop; the
    message is for the model to read, never a traceback or repr.
    """
    text = " ".join(str(exc).split())
    if not text:
        return exc.__class__.__name__
    if len(text) > 400:
        text = text[:400] + "…"
    return f"{exc.__class__.__name__}: {text}"


def bulk_apply(
    items: list,
    write: Callable[[object], None],
    identify: Callable[[object], str] = str,
    what: str = "change",
) -> Optional[dict]:
    """Apply ``write`` to every item all-or-nothing.

    Every item is written inside one transaction (a savepoint when the caller is
    already inside ``transaction.atomic``), with a per-item savepoint so a
    partial write on the failing item is discarded too. The first item whose
    ``write`` raises rolls the whole batch back and returns an
    ``{"error", "rolled_back"}`` dict naming the item and the reason. Returns
    ``None`` on success, so the caller builds its own success payload.

    ``identify`` turns an item into the human name that appears in the error
    (``PROJ-12``, a module name, …); ``what`` is the verb phrase ("update",
    "create", "archive", …) used in that message.
    """
    try:
        with transaction.atomic():
            for item in items:
                try:
                    with transaction.atomic():
                        write(item)
                except BulkRollback:
                    raise
                except Exception as exc:  # noqa: BLE001 - report per item, never crash
                    raise BulkRollback(identify(item), _exception_reason(exc)) from exc
    except BulkRollback as failed:
        return {
            "error": (f"Bulk {what} rolled back — “{failed.identifier}” failed: {failed.reason}. Nothing was changed."),
            "rolled_back": True,
        }
    return None


# ---------------------------------------------------------------------------
# Scope drift
# ---------------------------------------------------------------------------


def _scope_lookup(user, slug: str, args: dict):
    """``(scope, project_ref)`` from a bulk write's arguments, or ``(None, None)``.

    When the caller's own membership resolves the project — the only way a scope
    can legitimately name it — the resolved UUID is used, so the scope engine is
    never handed an identifier or a reference the user cannot reach.
    """
    if not isinstance(args, dict):
        return None, None
    scope = args.get("scope")
    if not isinstance(scope, dict):
        return None, None
    project_ref = str(args.get("project_id") or "").strip()
    if not project_ref:
        return None, None
    project = _resolve_project(user, slug, project_ref)
    return scope, str(project.id) if project is not None else project_ref


def scope_snapshot(user, slug: str, args: dict) -> Optional[dict]:
    """The scope's resolved count and ids at proposal time, or ``None``.

    Only a write that names a ``scope`` (a saved view or a filter dict) has a
    snapshot; explicit-identifier writes have a fixed target and cannot drift.
    """
    scope, project_ref = _scope_lookup(user, slug, args)
    if scope is None:
        return None
    error, ids = _scope_ids(user, slug, project_ref, scope)
    if error:
        return None  # an unresolvable scope is reported at execution, not here
    return {"count": len(ids), "ids": list(ids)}


def scope_drift(user, slug: str, args: dict, snapshot: Optional[dict]) -> Optional[dict]:
    """A drift report when the scope now matches a different count, else ``None``.

    ``snapshot`` is what ``scope_snapshot`` recorded when the proposal was made.
    Re-resolving the same scope and comparing counts catches the race where items
    were added or removed between the card being shown and approved. The report
    carries ``scope_drift=True`` plus the expected and actual counts so the
    caller can ask the user to approve again rather than silently apply.
    """
    if not isinstance(snapshot, dict) or "count" not in snapshot:
        return None
    scope, project_ref = _scope_lookup(user, slug, args)
    if scope is None:
        return None
    error, ids = _scope_ids(user, slug, project_ref, scope)
    if error:
        return None
    expected = snapshot["count"]
    actual = len(ids)
    if actual == expected:
        return None
    return {
        "scope_drift": True,
        "expected": expected,
        "actual": actual,
        "message": (
            f"This change was proposed for {expected} work item(s), but the same scope "
            f"now matches {actual}. Approve again to apply it to the current {actual}."
        ),
    }
