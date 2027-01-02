# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Project-level copilot switches: is the copilot on here, and is it indexed?

A project admin has two decisions about their own project, stored on
``Project.ai_settings`` and never on another project:

* :data:`PROJECT_COPILOT_KEY` — the copilot is on for this project. Off means
  no copilot answer, card or agent suggestion may touch this project's work
  items, even though the workspace allows the copilot elsewhere. A project can
  only narrow what the workspace allows: ``True`` here cannot open a copilot
  the workspace has closed (that check lives on the workspace side).
* :data:`PROJECT_INDEX_KEY` — leave this project out of search by meaning. The
  embedding index skips an opted-out project, so its content never appears in
  a meaning search, without changing anything about the documents themselves.

Both default to "on" and "indexed", which is what a workspace with no saved
value gets — a project admin has to opt out explicitly.
"""

from __future__ import annotations

#: ``Project.ai_settings[PROJECT_COPILOT_KEY]``: ``{"enabled": false}`` turns the
#: copilot off for one project. A missing entry means on.
PROJECT_COPILOT_KEY = "copilot"

#: ``Project.ai_settings[PROJECT_INDEX_KEY]``: ``{"enabled": false}`` leaves the
#: project out of search by meaning. A missing entry means indexed.
PROJECT_INDEX_KEY = "index"


def _flag(project, key: str, default: bool = True) -> bool:
    """One boolean under the project's ``ai_settings``, tolerant of older shapes."""
    raw = (getattr(project, "ai_settings", None) or {}).get(key)
    if isinstance(raw, dict) and "enabled" in raw:
        return bool(raw["enabled"])
    if isinstance(raw, bool):
        # A bare ``true``/``false`` is accepted so a hand-edited settings row or
        # an older client cannot silently mean the opposite of what it says.
        return raw
    return default


def project_copilot_enabled(project) -> bool:
    """Whether the copilot is on for ``project`` (default on)."""
    if project is None:
        return True
    return _flag(project, PROJECT_COPILOT_KEY, True)


def project_indexed(project) -> bool:
    """Whether ``project`` takes part in search by meaning (default indexed)."""
    if project is None:
        return True
    return _flag(project, PROJECT_INDEX_KEY, True)


def projects_out_of_meaning_search():
    """The ids of the projects a project admin left out of search by meaning.

    Both stored shapes are matched: ``{"index": {"enabled": false}}`` and the
    bare ``{"index": false}`` that :func:`_flag` also accepts. Readers exclude
    these ids from a ``CopilotEmbedding`` queryset. A positive match, never a
    negated one: a project with no ``index`` key compares as NULL, and
    ``NOT (NULL OR NULL)`` would drop every row of a project that never chose.
    """
    from django.db.models import Q

    from plane.db.models import Project

    opted_out = Q(ai_settings__index__enabled=False) | Q(ai_settings__index=False)
    return list(Project.objects.filter(opted_out).values_list("id", flat=True))


def exclude_out_of_meaning_search(rows):
    """``rows`` (a ``CopilotEmbedding`` queryset) without opted-out projects' rows."""
    excluded = projects_out_of_meaning_search()
    return rows.exclude(project_id__in=excluded) if excluded else rows


def store_project_copilot_enabled(project, enabled: bool) -> None:
    """Save the project's copilot switch, leaving every other key untouched."""
    from plane.db.models import Project

    settings_ = dict((getattr(project, "ai_settings", None) or {}))
    settings_[PROJECT_COPILOT_KEY] = {"enabled": bool(enabled)}
    Project.objects.filter(pk=project.pk).update(ai_settings=settings_)
    project.ai_settings = settings_


def store_project_indexed(project, indexed: bool) -> None:
    """Save the project's search-by-meaning switch, leaving other keys untouched."""
    from plane.db.models import Project

    settings_ = dict((getattr(project, "ai_settings", None) or {}))
    settings_[PROJECT_INDEX_KEY] = {"enabled": bool(indexed)}
    Project.objects.filter(pk=project.pk).update(ai_settings=settings_)
    project.ai_settings = settings_
