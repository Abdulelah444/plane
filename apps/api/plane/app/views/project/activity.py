# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Project-scoped "what's new" feed.

A single endpoint that folds the project's disparate activity signals — modules,
pages, vault files and work items — into one newest-first stream. Modules and
pages have no dedicated activity log, so their created/updated events are derived
from the audit timestamps on the models themselves; vault and work-item events
come from their respective activity tables.
"""

from rest_framework import status
from rest_framework.response import Response

from plane.app.permissions import ROLE, allow_permission
from plane.db.models import IssueActivity, Module, Page, Project, ProjectVaultActivity
from plane.app.views.workspace.user import _visible_issues_q

from ..base import BaseAPIView

# Entity types the feed knows how to aggregate (also the ``entity_type`` filter).
ENTITY_TYPES = ("module", "page", "vault", "issue")

# Human-readable action phrase for each vault verb ("<phrase> <noun>").
VAULT_VERB_LABELS = {
    "created": "created a",
    "uploaded": "uploaded a",
    "renamed": "renamed a",
    "moved": "moved a",
    "deleted": "deleted a",
    "restored": "restored a",
    "deleted_forever": "deleted permanently a",
    "duplicated": "duplicated a",
    "reordered": "reordered the",
}


def _actor(user):
    """A compact, serializable actor for an event (or ``None`` when unknown)."""
    if user is None:
        return None
    return {
        "id": str(user.id),
        "display_name": user.display_name or user.full_name or user.email,
        "avatar_url": user.avatar_url,
    }


def _event(
    *,
    event_id,
    type_,
    entity_type,
    entity_id,
    actor,
    occurred_at,
    summary,
    title,
    identifier,
    project,
    sequence_id=None,
):
    return {
        "id": event_id,
        "type": type_,
        "entity_type": entity_type,
        "entity_id": entity_id,
        "actor": actor,
        "occurred_at": occurred_at,
        "summary": summary,
        "title": title,
        "identifier": identifier,
        "project_id": str(project.id),
        "project_identifier": project.identifier,
        "sequence_id": sequence_id,
    }


class ProjectActivityEndpoint(BaseAPIView):
    """Aggregated, project-scoped activity feed for the "New in project" widget."""

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER, ROLE.GUEST])
    def get(self, request, slug, project_id):
        project = Project.objects.filter(pk=project_id, workspace__slug=slug).first()
        if project is None:
            return Response({"error": "Project not found"}, status=status.HTTP_404_NOT_FOUND)

        requested_type = request.query_params.get("entity_type")
        entity_types = [requested_type] if requested_type in ENTITY_TYPES else list(ENTITY_TYPES)

        events = []
        if "module" in entity_types:
            events += self._module_events(project)
        if "page" in entity_types:
            events += self._page_events(slug, project)
        if "vault" in entity_types:
            events += self._vault_events(project)
        if "issue" in entity_types:
            events += self._issue_events(request, slug, project)

        events.sort(key=lambda event: event["occurred_at"], reverse=True)
        return Response(events[:100], status=status.HTTP_200_OK)

    def _module_events(self, project):
        events = []
        modules = Module.objects.filter(project_id=project.id).select_related("created_by", "updated_by")
        for module in modules:
            events.append(
                _event(
                    event_id=f"module-{module.id}-created",
                    type_="created",
                    entity_type="module",
                    entity_id=str(module.id),
                    actor=_actor(module.created_by),
                    occurred_at=module.created_at,
                    summary="created a module",
                    title=module.name,
                    identifier=None,
                    project=project,
                )
            )
            if module.updated_by_id is not None:
                events.append(
                    _event(
                        event_id=f"module-{module.id}-updated",
                        type_="updated",
                        entity_type="module",
                        entity_id=str(module.id),
                        actor=_actor(module.updated_by),
                        occurred_at=module.updated_at,
                        summary="updated a module",
                        title=module.name,
                        identifier=None,
                        project=project,
                    )
                )
        return events

    def _page_events(self, slug, project):
        events = []
        pages = (
            Page.objects.filter(
                workspace__slug=slug,
                projects__id=project.id,
                project_pages__deleted_at__isnull=True,
            )
            .select_related("created_by", "updated_by")
            .distinct()
        )
        for page in pages:
            events.append(
                _event(
                    event_id=f"page-{page.id}-created",
                    type_="created",
                    entity_type="page",
                    entity_id=str(page.id),
                    actor=_actor(page.created_by),
                    occurred_at=page.created_at,
                    summary="created a page",
                    title=page.name,
                    identifier=None,
                    project=project,
                )
            )
            if page.updated_by_id is not None:
                events.append(
                    _event(
                        event_id=f"page-{page.id}-updated",
                        type_="updated",
                        entity_type="page",
                        entity_id=str(page.id),
                        actor=_actor(page.updated_by),
                        occurred_at=page.updated_at,
                        summary="updated a page",
                        title=page.name,
                        identifier=None,
                        project=project,
                    )
                )
        return events

    def _vault_events(self, project):
        events = []
        activities = (
            ProjectVaultActivity.objects.filter(project_id=project.id).select_related("created_by")[:100]
        )
        for activity in activities:
            noun = "item"
            if activity.item_type == "folder":
                noun = "folder"
            elif activity.item_type == "file":
                noun = "file"
            phrase = VAULT_VERB_LABELS.get(activity.verb, f"{activity.verb} the")
            events.append(
                _event(
                    event_id=f"vault-{activity.id}",
                    type_=activity.verb,
                    entity_type="vault",
                    entity_id=str(activity.item_id) if activity.item_id else None,
                    actor=_actor(activity.created_by),
                    occurred_at=activity.created_at,
                    summary=f"{phrase} {noun}",
                    title=activity.item_name or activity.from_name or "Untitled",
                    identifier=None,
                    project=project,
                )
            )
        return events

    def _issue_events(self, request, slug, project):
        events = []
        activities = (
            IssueActivity.objects.filter(
                project_id=project.id,
                workspace__slug=slug,
                issue__deleted_at__isnull=True,
            )
            .filter(_visible_issues_q(request.user, prefix="issue__"))
            .select_related("issue", "actor")[:100]
        )
        for activity in activities:
            issue = activity.issue
            summary = activity.comment or f"{activity.verb or 'updated'} the work item"
            identifier = f"{project.identifier}-{issue.sequence_id}" if issue is not None else None
            events.append(
                _event(
                    event_id=f"issue-{activity.id}",
                    type_=activity.verb or "updated",
                    entity_type="issue",
                    entity_id=str(issue.id) if issue is not None else None,
                    actor=_actor(activity.actor),
                    occurred_at=activity.created_at,
                    summary=summary,
                    title=issue.name if issue is not None else "(deleted work item)",
                    identifier=identifier,
                    project=project,
                    sequence_id=issue.sequence_id if issue is not None else None,
                )
            )
        return events
