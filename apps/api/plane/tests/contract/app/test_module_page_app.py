# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""A module owns one project page: the module workspace.

The ``modules/<module_id>/page/`` endpoint creates a blank page, creates one
from a page template, links an existing project page, refuses a page from
another project, refuses a second live link, and unlinks (never deletes) the
page. ``page_id`` is exposed on every module payload and reads ``null`` once the
linked page is soft-deleted or archived. Guests and non-members are refused.
"""

from uuid import uuid4

import pytest
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from plane.db.models import (
    Module,
    Page,
    Project,
    ProjectMember,
    ProjectPage,
    ProjectTemplate,
    ProjectTemplateSection,
    User,
    WorkspaceMember,
)


def _url(workspace, project, module):
    return f"/api/workspaces/{workspace.slug}/projects/{project.id}/modules/{module.id}/page/"


def _module_list_url(workspace, project):
    return f"/api/workspaces/{workspace.slug}/projects/{project.id}/modules/"


@pytest.fixture
def project(workspace, create_user):
    project = Project.objects.create(name="Module Page", identifier="MP", workspace=workspace, created_by=create_user)
    ProjectMember.objects.create(project=project, member=create_user, workspace=workspace, role=20, is_active=True)
    return project


@pytest.fixture
def module(workspace, project):
    return Module.objects.create(name="Module Workspace", project=project, workspace=workspace)


@pytest.fixture
def page_template(project):
    template = ProjectTemplate.objects.create(
        project=project, workspace=project.workspace, name="Page outline", kind="page"
    )
    ProjectTemplateSection.objects.create(template=template, order=0, key="intro", heading="Intro")
    ProjectTemplateSection.objects.create(template=template, order=1, key="scope", heading="Scope")
    return template


@pytest.fixture
def task_template(project):
    template = ProjectTemplate.objects.create(
        project=project, workspace=project.workspace, name="Task outline", kind="task", is_default=True
    )
    ProjectTemplateSection.objects.create(template=template, order=0, key="needs", heading="Needs")
    return template


@pytest.fixture
def existing_page(workspace, project, create_user):
    page = Page.objects.create(
        workspace=workspace, name="Existing page", description_html="<p>Keep me</p>", owned_by=create_user
    )
    ProjectPage.objects.create(project=project, page=page, workspace=workspace, created_by=create_user)
    return page


@pytest.fixture
def other_project_page(workspace, create_user):
    other_project = Project.objects.create(name="Other", identifier="OTH", workspace=workspace, created_by=create_user)
    ProjectMember.objects.create(
        project=other_project, member=create_user, workspace=workspace, role=20, is_active=True
    )
    page = Page.objects.create(workspace=workspace, name="Other page", owned_by=create_user)
    ProjectPage.objects.create(project=other_project, page=page, workspace=workspace, created_by=create_user)
    return page


def _user_client(workspace, project, *, role=None):
    token = uuid4().hex[:8]
    user = User.objects.create(
        email=f"mp-{token}@plane.so", username=f"mp-{token}", first_name="MP", last_name="User"
    )
    WorkspaceMember.objects.create(workspace=workspace, member=user, role=15, is_active=True)
    if role is not None:
        ProjectMember.objects.create(project=project, member=user, workspace=workspace, role=role)
    client = APIClient()
    client.force_authenticate(user=user)
    return client, user


@pytest.mark.contract
@pytest.mark.django_db
class TestModulePageEndpoint:
    def test_create_blank_page(self, session_client, workspace, project, module):
        response = session_client.post(_url(workspace, project, module), {}, format="json")
        assert response.status_code == status.HTTP_201_CREATED, response.data
        page = Page.objects.get(pk=response.data["id"])
        assert page.name == module.name
        assert page.access == Page.PUBLIC_ACCESS
        assert ProjectPage.objects.filter(page=page, project=project).exists()
        module.refresh_from_db()
        assert module.page_id == page.id

    def test_create_from_page_template_writes_template_sections(
        self, session_client, workspace, project, module, page_template
    ):
        response = session_client.post(
            _url(workspace, project, module), {"template_id": str(page_template.id)}, format="json"
        )
        assert response.status_code == status.HTTP_201_CREATED, response.data
        page = Page.objects.get(pk=response.data["id"])
        assert page.name == module.name
        assert "data-template-section" in page.description_html
        assert "<h2>Intro</h2>" in page.description_html
        module.refresh_from_db()
        assert module.page_id == page.id

    def test_task_template_is_refused(self, session_client, workspace, project, module, task_template):
        response = session_client.post(
            _url(workspace, project, module), {"template_id": str(task_template.id)}, format="json"
        )
        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert "page" in response.data["error"]
        assert "work item template" in response.data["error"]
        module.refresh_from_db()
        assert module.page_id is None

    def test_link_existing_page(self, session_client, workspace, project, module, existing_page):
        response = session_client.post(
            _url(workspace, project, module), {"page_id": str(existing_page.id)}, format="json"
        )
        assert response.status_code == status.HTTP_201_CREATED, response.data
        assert str(response.data["id"]) == str(existing_page.id)
        module.refresh_from_db()
        assert module.page_id == existing_page.id

    def test_page_from_another_project_is_refused(
        self, session_client, workspace, project, module, other_project_page
    ):
        response = session_client.post(
            _url(workspace, project, module), {"page_id": str(other_project_page.id)}, format="json"
        )
        assert response.status_code == status.HTTP_400_BAD_REQUEST
        module.refresh_from_db()
        assert module.page_id is None

    def test_second_link_is_refused(self, session_client, workspace, project, module, existing_page):
        first = session_client.post(
            _url(workspace, project, module), {"page_id": str(existing_page.id)}, format="json"
        )
        assert first.status_code == status.HTTP_201_CREATED
        second = session_client.post(_url(workspace, project, module), {}, format="json")
        assert second.status_code == status.HTTP_400_BAD_REQUEST
        assert "already has a page" in second.data["error"]
        module.refresh_from_db()
        assert module.page_id == existing_page.id

    def test_unlink_keeps_the_page(self, session_client, workspace, project, module, existing_page):
        session_client.post(_url(workspace, project, module), {"page_id": str(existing_page.id)}, format="json")
        response = session_client.delete(_url(workspace, project, module))
        assert response.status_code == status.HTTP_204_NO_CONTENT
        module.refresh_from_db()
        assert module.page_id is None
        assert Page.objects.filter(pk=existing_page.id, deleted_at__isnull=True).exists()
        assert ProjectPage.objects.filter(page=existing_page, project=project, deleted_at__isnull=True).exists()

    def test_guest_is_refused(self, workspace, project, module):
        client, user = _user_client(workspace, project, role=5)
        response = client.post(_url(workspace, project, module), {}, format="json")
        assert response.status_code == status.HTTP_403_FORBIDDEN
        deleted = client.delete(_url(workspace, project, module))
        assert deleted.status_code == status.HTTP_403_FORBIDDEN

    def test_non_member_is_refused(self, workspace, project, module):
        client, user = _user_client(workspace, project, role=None)
        response = client.post(_url(workspace, project, module), {}, format="json")
        assert response.status_code == status.HTTP_403_FORBIDDEN

    def test_member_can_create_page(self, workspace, project, module):
        client, user = _user_client(workspace, project, role=15)
        response = client.post(_url(workspace, project, module), {}, format="json")
        assert response.status_code == status.HTTP_201_CREATED, response.data
        module.refresh_from_db()
        assert module.page_id is not None

    def test_soft_deleted_page_shows_page_id_null(self, session_client, workspace, project, module, existing_page):
        session_client.post(_url(workspace, project, module), {"page_id": str(existing_page.id)}, format="json")
        existing_page.deleted_at = timezone.now()
        existing_page.save(update_fields=["deleted_at"])
        # List payload shows null.
        listed = session_client.get(_module_list_url(workspace, project))
        assert listed.status_code == status.HTTP_200_OK
        row = next(r for r in listed.data if str(r["id"]) == str(module.id))
        assert row["page_id"] is None
        # Detail payload also shows null, and the deleted page no longer blocks a new one.
        detail = session_client.get(f"/api/workspaces/{workspace.slug}/projects/{project.id}/modules/{module.id}/")
        assert detail.status_code == status.HTTP_200_OK
        assert detail.data["page_id"] is None
