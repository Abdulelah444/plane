# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""An interactive document's read-only API access (plan 2e), enforced by us.

The frame has an opaque origin, so it sends no session cookie; it carries a
short-lived preview token instead, bound to ``(user, block id)``. These tests
pin the boundary itself:

* a ``GET`` on an allowlisted read succeeds, as the token's own user;
* a ``POST`` is refused by the middleware, whatever the route allows;
* an expired token is refused;
* a token for another user's block (or another project) is refused;
* a route that is not on the list is refused — including the token mint itself;
* the CSP opens ``connect-src`` for an ``allow_api`` block and for nothing else.
"""

import uuid

import pytest
from django.core import signing
from django.urls import reverse
from freezegun import freeze_time
from rest_framework.test import APIClient

from plane.db.models import Issue, Module, Project, ProjectMember, User, WorkspaceMember
from plane.utils import preview_token, vault_preview


def _user(prefix):
    token = uuid.uuid4().hex[:8]
    return User.objects.create(email=f"{prefix}-{token}@example.com", username=f"{prefix}-{token}")


@pytest.fixture
def project(workspace, create_user):
    project = Project.objects.create(name="Previews", identifier="PVW", workspace=workspace)
    ProjectMember.objects.create(workspace=workspace, project=project, member=create_user, role=20, is_active=True)
    return project


@pytest.fixture
def member(workspace, project):
    """A person who may read the project — the document acts as them."""
    user = _user("preview-member")
    WorkspaceMember.objects.create(workspace=workspace, member=user, role=15)
    ProjectMember.objects.create(workspace=workspace, project=project, member=user, role=15, is_active=True)
    user.last_workspace_id = workspace.id
    user.save()
    return user


@pytest.fixture
def outsider(workspace):
    """A person in no project: a token of theirs must not read the one above."""
    user = _user("preview-outsider")
    user.last_workspace_id = workspace.id
    user.save()
    return user


def _token(user, project, block_id="blk-token1"):
    return preview_token.mint_preview_token(
        user=user, block_id=block_id, slug=project.workspace.slug, project_id=project.id
    )["token"]


def _client(token):
    """A client that looks like the preview frame: no cookie, only the token."""
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=token)
    return client


def _work_item_url(project, issue=None):
    kwargs = {"slug": project.workspace.slug, "project_id": project.id}
    if issue is not None:
        kwargs["pk"] = issue.id
        return reverse("project-issue", kwargs=kwargs)
    return reverse("project-issue", kwargs=kwargs)


@pytest.mark.contract
@pytest.mark.django_db
class TestAllowlistedReads:
    def test_a_get_on_an_allowlisted_read_succeeds(self, project, member):
        response = _client(_token(member, project)).get(_work_item_url(project))
        assert response.status_code == 200, response.content[:400]

    def test_the_token_acts_as_its_own_user(self, project, member):
        # Visibility is the token's user's own: a member sees the project's data
        # because the middleware authenticated *them*, not because a token said so.
        response = _client(_token(member, project)).get(_work_item_url(project))
        assert response.status_code == 200
        counts = _client(_token(member, project)).get(
            reverse("copilot-preview-work-items-aggregate", kwargs={"slug": project.workspace.slug,
                                                                    "project_id": project.id})
        )
        assert counts.status_code == 200, counts.content[:400]
        assert counts.json()["rows"] == []

    def test_modules_and_pages_are_readable(self, project, member):
        client = _client(_token(member, project))
        for name in ("project-modules", "project-pages"):
            response = client.get(reverse(name, kwargs={"slug": project.workspace.slug, "project_id": project.id}))
            assert response.status_code == 200, (name, response.content[:300])

    def test_one_work_item_in_full(self, project, member):
        issue = Issue.objects.create(project=project, workspace=project.workspace, name="A work item")
        response = _client(_token(member, project)).get(_work_item_url(project, issue))
        assert response.status_code == 200, response.content[:400]
        assert response.json()["name"] == "A work item"

    def test_no_session_cookie_is_needed(self, project, member):
        # The frame sends none; nothing here should depend on one existing.
        client = _client(_token(member, project))
        client.cookies.clear()
        assert client.get(_work_item_url(project)).status_code == 200


@pytest.mark.contract
@pytest.mark.django_db
class TestRefusals:
    def test_a_post_is_refused_at_the_middleware(self, project, member):
        response = _client(_token(member, project)).post(_work_item_url(project), {"name": "Sneaky"}, format="json")
        assert response.status_code == 403
        assert response.json()["code"] == "PREVIEW_TOKEN_REFUSED"
        assert not Issue.objects.filter(name="Sneaky").exists()

    def test_a_route_off_the_list_is_refused(self, project, member):
        # Registered, readable and a GET — and still not a read a document may make.
        response = _client(_token(member, project)).get(
            reverse("project-issue-labels", kwargs={"slug": project.workspace.slug, "project_id": project.id})
        )
        assert response.status_code == 403
        assert "not one of the reads" in response.json()["error"]

    def test_the_token_mint_route_is_refused(self, project, member):
        url = reverse(
            "project-vault-file-preview-token",
            kwargs={"slug": project.workspace.slug, "project_id": project.id, "file_id": uuid.uuid4()},
        )
        assert _client(_token(member, project)).post(url, {}, format="json").status_code == 403

    def test_an_expired_token_is_refused(self, project, member):
        with freeze_time("2026-01-01T00:00:00Z"):
            token = _token(member, project)
        with freeze_time("2026-01-01T00:10:00Z"):
            response = _client(token).get(_work_item_url(project))
        assert response.status_code == 403
        assert "expired" in response.json()["error"]

    def test_a_forged_token_is_refused(self, project, member):
        forged = signing.dumps(
            {"v": 1, "u": str(member.id), "b": "blk-x", "s": project.workspace.slug, "p": str(project.id)},
            salt="someone-else",
        )
        response = _client(f"Bearer {preview_token.PREFIX}{forged}").get(_work_item_url(project))
        assert response.status_code == 403

    def test_a_token_for_another_users_block_is_refused(self, project, member, outsider):
        # The token is valid and correctly bound, but it acts as *its own* user:
        # someone in no project of this workspace gets nothing from it.
        response = _client(_token(outsider, project)).get(_work_item_url(project))
        assert response.status_code in (403, 404)
        assert response.status_code != 200

    def test_a_block_id_is_mandatory(self, project, member):
        with pytest.raises(preview_token.PreviewTokenError):
            preview_token.mint_preview_token(user=member, block_id="", slug=project.workspace.slug)

    def test_a_token_for_another_project_is_refused(self, workspace, project, member):
        other = Project.objects.create(name="Other", identifier="OTH", workspace=workspace)
        ProjectMember.objects.create(workspace=workspace, project=other, member=member, role=15, is_active=True)
        response = _client(_token(member, project)).get(
            reverse("copilot-preview-work-items-aggregate", kwargs={"slug": workspace.slug, "project_id": other.id})
        )
        assert response.status_code == 403
        assert "another project" in response.json()["error"]

    def test_a_token_for_a_deleted_user_is_refused(self, project):
        user = _user("preview-gone")
        token = _token(user, project)
        user.delete()
        response = _client(token).get(_work_item_url(project))
        assert response.status_code == 403


@pytest.mark.contract
@pytest.mark.django_db
class TestTheBoundaryIsClosedLists:
    def test_the_allowlist_is_the_five_read_tools(self):
        assert set(preview_token.READ_API) == {
            "read_work_item",
            "list_work_items",
            "aggregate_work_items",
            "list_modules",
            "search_pages",
        }

    def test_only_get_and_head_carry_a_token(self):
        assert preview_token.READ_METHODS == {"GET", "HEAD"}

    def test_the_token_is_short_lived(self):
        assert preview_token.TOKEN_TTL_SECONDS <= 15 * 60

    def test_a_token_payload_carries_its_block_and_scope(self, project, member):
        minted = preview_token.mint_preview_token(
            user=member, block_id="blk-abc", slug=project.workspace.slug, project_id=project.id
        )
        payload = minted["token"].split(" ", 1)[1][len(preview_token.PREFIX) :]
        assert preview_token.token_block_id(payload) == "blk-abc"
        assert preview_token.scope_from_token(payload)["project_id"] == str(project.id)
        assert minted["tools"] == sorted(preview_token.READ_API)

    def test_a_timestamp_is_reported_so_the_frame_knows_to_refresh(self, project, member):
        minted = preview_token.mint_preview_token(user=member, block_id="blk-abc", slug="s", project_id=project.id)
        assert minted["ttl"] == preview_token.TOKEN_TTL_SECONDS
        assert minted["expires_at"]
        with freeze_time("2026-01-01T00:00:00Z"):
            fresh = preview_token.mint_preview_token(user=member, block_id="blk-abc", slug="s")
        assert fresh["expires_at"].startswith("2026-01-01T00:05")


@pytest.mark.contract
@pytest.mark.django_db
class TestTheCountRoute:
    def test_an_aggregate_counts_the_projects_work_items(self, project, member):
        Issue.objects.create(project=project, workspace=project.workspace, name="One", priority="high")
        Issue.objects.create(project=project, workspace=project.workspace, name="Two", priority="high")
        Issue.objects.create(project=project, workspace=project.workspace, name="Three", priority="low")
        client = _client(_token(member, project))
        response = client.get(
            reverse(
                "copilot-preview-work-items-aggregate",
                kwargs={"slug": project.workspace.slug, "project_id": project.id},
            )
            + "?group_by=priority"
        )
        assert response.status_code == 200, response.content[:400]
        body = response.json()
        assert body["total"] == 3
        assert body["rows"][0] == {"key": "high", "name": "high", "value": 2}

    def test_a_bad_dimension_is_a_400_not_a_500(self, project, member):
        response = _client(_token(member, project)).get(
            reverse(
                "copilot-preview-work-items-aggregate",
                kwargs={"slug": project.workspace.slug, "project_id": project.id},
            )
            + "?group_by=colour"
        )
        assert response.status_code == 400

    def test_modules_list_the_projects_modules(self, project, member):
        Module.objects.create(project=project, workspace=project.workspace, name="Billing")
        response = _client(_token(member, project)).get(
            reverse("project-modules", kwargs={"slug": project.workspace.slug, "project_id": project.id})
        )
        assert response.status_code == 200
        body = response.json()
        rows = body.get("results", body) if isinstance(body, dict) else body
        assert "Billing" in str([row.get("name") for row in rows])


@pytest.mark.contract
class TestTheCspGrant:
    def test_a_block_without_allow_api_has_no_network(self):
        csp = vault_preview.preview_csp(["https://app.example"])
        assert "connect-src" not in csp
        assert csp.startswith("default-src 'none'")

    def test_allow_api_opens_connect_src_for_the_app_origin_only(self):
        csp = vault_preview.preview_csp(["https://app.example"], "https://api.example")
        assert "connect-src https://api.example" in csp
        assert "connect-src *" not in csp
        assert "frame-ancestors https://app.example" in csp

    def test_frame_ancestors_is_unchanged_by_the_grant(self):
        without = vault_preview.preview_csp(["https://app.example"])
        with_api = vault_preview.preview_csp(["https://app.example"], "https://api.example")
        assert "frame-ancestors https://app.example" in without
        assert "frame-ancestors https://app.example" in with_api

    def test_a_preview_token_route_is_never_a_write(self):
        # The allowlist names five reads; none of them is the token mint.
        assert "project-vault-file-preview-token" not in preview_token.READ_ROUTES
        assert len(preview_token.READ_ROUTES) == len(preview_token.READ_API)
