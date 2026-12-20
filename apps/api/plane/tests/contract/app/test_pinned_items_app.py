# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""
Pinned items are per-user and only ever point at entities the user can see.

A pin is a (user, entity_type, entity_identifier) triple so the same entity can
be pinned by many users but only once per user. The toggle endpoint flips the
pin and the list endpoint resolves entity metadata under the same visibility
rule as favorites: the entity must live in the URL workspace's project and be
visible to the caller (an active project member; guests are narrowed further).
"""

from uuid import uuid4

import pytest
from rest_framework import status

from plane.db.models import (
    FileAsset,
    Issue,
    Module,
    Project,
    ProjectMember,
    ProjectVaultFile,
    State,
    User,
    UserPinnedItem,
    Workspace,
    WorkspaceMember,
)

ENTITY_TYPES = ["vault_document", "module", "issue"]


def _user(prefix):
    suffix = uuid4().hex[:8]
    return User.objects.create(email=f"{prefix}-{suffix}@plane.so", username=f"{prefix}_{suffix}")


def _project(workspace, identifier, members):
    project = Project.objects.create(name=f"{identifier} project", identifier=identifier, workspace=workspace)
    for member in members:
        ProjectMember.objects.create(workspace=workspace, project=project, member=member, role=20)
    return project


def _vault_file(project, user, name):
    asset = FileAsset.objects.create(
        attributes={"name": name, "type": "text/html", "size": 1},
        asset=f"key-{name}",
        size=1,
        user=user,
        created_by=user,
        entity_type=FileAsset.EntityTypeContext.PROJECT_VAULT,
        project=project,
        workspace=project.workspace,
        is_uploaded=True,
    )
    return ProjectVaultFile.objects.create(project=project, workspace=project.workspace, asset=asset, name=name)


def _entities(project, owner, label):
    workspace = project.workspace
    state = State.objects.create(
        workspace=workspace, project=project, name=f"{label} state", group="backlog", color="#000000"
    )
    issue = Issue(name=f"{label} issue", project=project, workspace=workspace, state=state)
    issue.save(created_by_id=owner.id)
    return {
        "vault_document": _vault_file(project, owner, f"{label}.html"),
        "module": Module.objects.create(name=f"{label} module", project=project, workspace=workspace),
        "issue": issue,
    }


@pytest.fixture
def scope(db, workspace, create_user):
    other = _user("other")
    own_project = _project(workspace, "OWN", [create_user, other])
    secret_project = _project(workspace, "SEC", [other])
    return {
        "other": other,
        "own_project": own_project,
        "secret_project": secret_project,
        "own": _entities(own_project, create_user, "Own"),
        "secret": _entities(secret_project, other, "Secret"),
    }


def _toggle(client, workspace, entity_type, entity_id, project_id):
    return client.post(
        f"/api/workspaces/{workspace.slug}/pinned-items/toggle/",
        {
            "entity_type": entity_type,
            "entity_identifier": str(entity_id),
            "project_id": str(project_id),
        },
        format="json",
    )


def _pinned_exists(user, entity_type, entity_id):
    return UserPinnedItem.objects.filter(user=user, entity_type=entity_type, entity_identifier=entity_id).exists()


@pytest.mark.contract
class TestPinnedItems:
    @pytest.mark.django_db
    @pytest.mark.parametrize("entity_type", ENTITY_TYPES)
    def test_pin_and_unpin_toggles(self, session_client, workspace, create_user, scope, entity_type):
        entity = scope["own"][entity_type]

        response = _toggle(session_client, workspace, entity_type, entity.id, scope["own_project"].id)
        assert response.status_code == status.HTTP_200_OK
        assert response.json()["is_pinned"] is True
        assert response.json()["item"]["entity_data"]["title"] == getattr(entity, "name")
        assert _pinned_exists(create_user, entity_type, entity.id)

        response = _toggle(session_client, workspace, entity_type, entity.id, scope["own_project"].id)
        assert response.status_code == status.HTTP_200_OK
        assert response.json()["is_pinned"] is False
        assert not _pinned_exists(create_user, entity_type, entity.id)

    @pytest.mark.django_db
    @pytest.mark.parametrize("entity_type", ENTITY_TYPES)
    def test_entity_outside_visible_projects_is_not_found(
        self, session_client, workspace, create_user, scope, entity_type
    ):
        entity = scope["secret"][entity_type]
        for project in (scope["secret_project"], scope["own_project"]):
            response = _toggle(session_client, workspace, entity_type, entity.id, project.id)
            assert response.status_code == status.HTTP_404_NOT_FOUND
        assert not _pinned_exists(create_user, entity_type, entity.id)

    @pytest.mark.django_db
    @pytest.mark.parametrize("entity_type", ENTITY_TYPES)
    def test_foreign_workspace_entity_is_not_found(self, session_client, workspace, create_user, entity_type):
        other = _user("foreign")
        foreign_workspace = Workspace.objects.create(name="Foreign", owner=other, slug=f"foreign-{uuid4().hex[:8]}")
        foreign_project = _project(foreign_workspace, "FOR", [other])
        entity = _entities(foreign_project, other, "Foreign")[entity_type]

        response = _toggle(session_client, workspace, entity_type, entity.id, foreign_project.id)
        assert response.status_code == status.HTTP_404_NOT_FOUND
        assert not _pinned_exists(create_user, entity_type, entity.id)

    @pytest.mark.django_db
    @pytest.mark.parametrize("entity_type", ENTITY_TYPES)
    def test_list_resolves_entity_metadata(self, session_client, workspace, create_user, scope, entity_type):
        entity = scope["own"][entity_type]
        _toggle(session_client, workspace, entity_type, entity.id, scope["own_project"].id)

        response = session_client.get(f"/api/workspaces/{workspace.slug}/pinned-items/")
        assert response.status_code == status.HTTP_200_OK
        rows = {row["entity_identifier"]: row for row in response.json()}
        assert str(entity.id) in rows
        row = rows[str(entity.id)]
        assert row["entity_type"] == entity_type
        assert row["entity_data"]["title"] == entity.name
        assert row["entity_data"]["project_id"] == str(scope["own_project"].id)

    @pytest.mark.django_db
    def test_pins_are_per_user(self, session_client, workspace, create_user, scope):
        entity = scope["own"]["module"]
        _toggle(session_client, workspace, "module", entity.id, scope["own_project"].id)
        assert _pinned_exists(create_user, "module", entity.id)

        # A second user does not see the first user's pin: a fresh workspace
        # member who is also a project member has no pinned item.
        other = _user("second")
        WorkspaceMember.objects.create(workspace=workspace, member=other, role=15)
        ProjectMember.objects.create(workspace=workspace, project=scope["own_project"], member=other, role=20)

        pinned_for_other = UserPinnedItem.objects.filter(user=other, entity_type="module", entity_identifier=entity.id)
        assert not pinned_for_other.exists()

    @pytest.mark.django_db
    @pytest.mark.parametrize("entity_type", ENTITY_TYPES)
    def test_invalid_entity_type_is_rejected(self, session_client, workspace, create_user, scope, entity_type):
        entity = scope["own"][entity_type]
        response = session_client.post(
            f"/api/workspaces/{workspace.slug}/pinned-items/toggle/",
            {
                "entity_type": "bogus",
                "entity_identifier": str(entity.id),
                "project_id": str(scope["own_project"].id),
            },
            format="json",
        )
        assert response.status_code == status.HTTP_400_BAD_REQUEST

    @pytest.mark.django_db
    def test_rows_pointing_at_deleted_entities_carry_no_entity_data(
        self, session_client, workspace, create_user, scope
    ):
        entity = scope["own"]["module"]
        entity_id = entity.id
        _toggle(session_client, workspace, "module", entity_id, scope["own_project"].id)
        entity.delete(soft=False)

        response = session_client.get(f"/api/workspaces/{workspace.slug}/pinned-items/")
        assert response.status_code == status.HTTP_200_OK
        rows = {row["entity_identifier"]: row for row in response.json()}
        assert rows[str(entity_id)]["entity_data"] is None
