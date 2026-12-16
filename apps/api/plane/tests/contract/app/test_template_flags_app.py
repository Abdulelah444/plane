# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Flags over the API: dismiss with a reason, restore, and never block a save."""

import pytest
from django.urls import reverse
from rest_framework import status

from plane.db.models import Project, ProjectMember, ProjectTemplate, ProjectTemplateSection, TemplateGeneration
from plane.db.models.template_generation import JOB_DONE, STATUS_DONE

FLAG = {
    "rule": "r1",
    "value": "R2",
    "section": "Requests",
    "message": "Requests: R2 has a refusal case with no Tests entry.",
}


@pytest.fixture
def run(workspace, create_user):
    project = Project.objects.create(name="Flags", identifier="FLG", workspace=workspace)
    ProjectMember.objects.create(workspace=workspace, project=project, member=create_user, role=20, is_active=True)
    template = ProjectTemplate.objects.create(project=project, workspace=workspace, name="T", kind="task")
    ProjectTemplateSection.objects.create(
        template=template, key="requests", heading="Requests", prompt="p", order=0,
        rules=[{"id": "r1", "kind": "has_at_least_one", "from": "requests", "field": "id",
                "to": "requests", "target_field": "id", "label": "each request appears"}],
    )
    generation = TemplateGeneration.objects.create(
        project=project,
        workspace=workspace,
        template=template,
        source_text="s",
        status=JOB_DONE,
        checks=[FLAG],
        unchecked_rules=[{"text": "something we cannot read", "reason": 'Unknown rule kind "vibes".'}],
    )
    generation.section_runs.create(
        key="requests", heading="Requests", order=0, status=STATUS_DONE, data={"0": {"rows": [{"id": "R1"}]}}
    )
    return project, template, generation, create_user


def _flags_url(workspace, project, template, generation):
    return reverse(
        "template-generation-flags",
        kwargs={
            "slug": workspace.slug,
            "project_id": str(project.id),
            "template_id": str(template.id),
            "generation_id": str(generation.id),
        },
    )


@pytest.mark.contract
class TestFlagsOverTheApi:
    @pytest.mark.django_db
    def test_dismissing_records_who_and_why(self, session_client, workspace, run):
        project, template, generation, user = run
        session_client.force_authenticate(user=user)

        response = session_client.post(
            _flags_url(workspace, project, template, generation),
            {"action": "dismiss", "flag": FLAG, "reason": "R2 is deliberately out of scope"},
            format="json",
        )

        assert response.status_code == status.HTTP_200_OK, response.data
        dismissed = response.data["dismissed_flags"]
        assert len(dismissed) == 1
        assert dismissed[0]["reason"] == "R2 is deliberately out of scope"
        assert dismissed[0]["dismissed_by"] == user.email
        assert dismissed[0]["value"] == "R2"
        # The flag itself is still reported: dismissing hides it, it does not
        # pretend the rule passed.
        assert response.data["flags"] == [FLAG]

    @pytest.mark.django_db
    def test_a_dismissal_needs_a_reason(self, session_client, workspace, run):
        project, template, generation, user = run
        session_client.force_authenticate(user=user)

        response = session_client.post(
            _flags_url(workspace, project, template, generation),
            {"action": "dismiss", "flag": FLAG},
            format="json",
        )
        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert "reason" in str(response.data).lower()

    @pytest.mark.django_db
    def test_restoring_removes_the_dismissal(self, session_client, workspace, run):
        project, template, generation, user = run
        session_client.force_authenticate(user=user)
        url = _flags_url(workspace, project, template, generation)

        session_client.post(url, {"action": "dismiss", "flag": FLAG, "reason": "later"}, format="json")
        response = session_client.post(url, {"action": "restore", "flag": FLAG}, format="json")

        assert response.status_code == status.HTTP_200_OK
        assert response.data["dismissed_flags"] == []

    @pytest.mark.django_db
    def test_unchecked_rules_travel_with_the_flags(self, session_client, workspace, run):
        project, template, generation, user = run
        session_client.force_authenticate(user=user)

        response = session_client.get(
            reverse(
                "template-generation",
                kwargs={
                    "slug": workspace.slug,
                    "project_id": str(project.id),
                    "template_id": str(template.id),
                    "generation_id": str(generation.id),
                },
            )
        )

        assert response.status_code == status.HTTP_200_OK
        assert response.data["unchecked_rules"][0]["reason"].startswith("Unknown rule kind")

    @pytest.mark.django_db
    def test_a_work_item_still_saves_with_open_flags(self, session_client, workspace, run):
        """Flags never block anything: the document saves untouched."""
        from plane.db.models import Issue

        project, template, generation, user = run
        session_client.force_authenticate(user=user)
        issue = Issue.objects.create(
            project=project, workspace=project.workspace, name="Has flags", created_by=user
        )

        # Two URL patterns share the "project-issue" name, so build the path.
        response = session_client.patch(
            f"/api/workspaces/{workspace.slug}/projects/{project.id}/issues/{issue.id}/",
            {"description_html": "<p>Saved anyway.</p>"},
            format="json",
        )

        assert response.status_code in (status.HTTP_200_OK, status.HTTP_204_NO_CONTENT)
        issue.refresh_from_db()
        assert "Saved anyway." in issue.description_html
        # And the flag is still there afterwards.
        assert generation.checks == [FLAG]
