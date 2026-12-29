# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Contract tests for the Copilot entity registry's general tools.

Covers the three acceptance questions — "what modules are here and who leads
each", "show my stickies", and "find everything about tenancy" — plus the
per-tool Matrix of allowed, permission-refused, not-found and paging.
"""

import pytest

from plane.db.models import Issue, Label, Module, Project, ProjectMember, ProjectTemplate, State, Sticky, User
from plane.utils.copilot_registry import get_entity, list_entities, search_entities


@pytest.fixture
def project(workspace, create_user):
    project = Project.objects.create(name="Cap", identifier="CAP", workspace=workspace)
    ProjectMember.objects.create(workspace=workspace, project=project, member=create_user, role=20, is_active=True)
    return project


@pytest.fixture
def other_user(db):
    return User.objects.create(email="other@example.com", username="other", display_name="Other Person")


@pytest.mark.contract
class TestModuleRegistry:
    @pytest.mark.django_db
    def test_lists_modules_with_their_lead(self, project, create_user):
        Module.objects.create(project=project, workspace=project.workspace, name="API", lead=create_user)
        Module.objects.create(project=project, workspace=project.workspace, name="Mobile")

        result = list_entities(create_user, project.workspace.slug, "module", {"project_id": str(project.id)})

        assert "error" not in result
        by_name = {m["name"]: m for m in result["modules"]}
        assert set(by_name) == {"API", "Mobile"}
        # "who leads each": the lead of API is resolved to a name, Mobile has none.
        assert by_name["API"]["lead"] in (create_user.email, create_user.display_name, "Test User")
        assert by_name["Mobile"]["lead"] is None

    @pytest.mark.django_db
    def test_gets_a_module_by_id(self, project, create_user):
        module = Module.objects.create(project=project, workspace=project.workspace, name="API", lead=create_user)

        result = get_entity(create_user, project.workspace.slug, "module", str(module.id))

        assert result["id"] == str(module.id)
        assert result["name"] == "API"
        assert result["lead"] is not None

    @pytest.mark.django_db
    def test_a_missing_module_is_an_error(self, project, create_user):
        result = get_entity(create_user, project.workspace.slug, "module", "00000000-0000-0000-0000-000000000000")
        assert "error" in result

    @pytest.mark.django_db
    def test_module_read_includes_page_id_and_page_name(self, project, create_user):
        from plane.db.models import Page, ProjectPage

        page = Page.objects.create(workspace=project.workspace, name="Rollout page", owned_by=create_user)
        ProjectPage.objects.create(project=project, page=page, workspace=project.workspace, created_by=create_user)
        with_page = Module.objects.create(project=project, workspace=project.workspace, name="API", page=page)
        without_page = Module.objects.create(project=project, workspace=project.workspace, name="Mobile")

        got = get_entity(create_user, project.workspace.slug, "module", str(with_page.id))
        assert got["page_id"] == str(page.id)
        assert got["page"] == "Rollout page"

        listed = list_entities(create_user, project.workspace.slug, "module", {"project_id": str(project.id)})
        by_name = {row["name"]: row for row in listed["modules"]}
        assert by_name["API"]["page_id"] == str(page.id)
        assert by_name["API"]["page"] == "Rollout page"
        assert by_name["Mobile"]["page_id"] is None
        assert by_name["Mobile"]["page"] is None
        assert get_entity(create_user, project.workspace.slug, "module", str(without_page.id))["page_id"] is None

    @pytest.mark.django_db
    def test_a_non_member_cannot_see_the_module(self, project, other_user):
        Module.objects.create(project=project, workspace=project.workspace, name="API")

        listed = list_entities(other_user, project.workspace.slug, "module", {"project_id": str(project.id)})
        got = get_entity(other_user, project.workspace.slug, "module", str(Module.objects.get(name="API").id))

        assert listed["modules"] == []
        assert "error" in got


@pytest.mark.contract
class TestStickyRegistry:
    @pytest.mark.django_db
    def test_show_my_stickies_is_owner_scoped(self, workspace, create_user, other_user):
        Sticky.objects.create(workspace=workspace, owner=create_user, name="Mine one")
        Sticky.objects.create(workspace=workspace, owner=create_user, name="Mine two")
        # Someone else's sticky in the same workspace must not leak.
        Sticky.objects.create(workspace=workspace, owner=other_user, name="Theirs")

        result = list_entities(create_user, workspace.slug, "sticky")

        names = [s["name"] for s in result["stickies"]]
        assert set(names) == {"Mine one", "Mine two"}

    @pytest.mark.django_db
    def test_sticky_search_matches_name(self, workspace, create_user):
        Sticky.objects.create(workspace=workspace, owner=create_user, name="Tenancy notes", description_stripped="")

        result = list_entities(create_user, workspace.slug, "sticky", {"query": "tenancy"})

        assert [s["name"] for s in result["stickies"]] == ["Tenancy notes"]


@pytest.mark.contract
class TestWorkItemRegistry:
    @pytest.mark.django_db
    def test_gets_by_identifier_and_uuid(self, project, create_user):
        issue = Issue.objects.create(project=project, workspace=project.workspace, name="Plan", created_by=create_user)
        issue.sequence_id = 12
        issue.save(update_fields=["sequence_id"])

        by_id = get_entity(
            create_user, project.workspace.slug, "work_item", str(issue.id), {"project_id": str(project.id)}
        )
        by_ident = get_entity(create_user, project.workspace.slug, "work_item", "CAP-12")

        assert by_id["identifier"] == "CAP-12"
        assert by_ident["id"] == str(issue.id)

    @pytest.mark.django_db
    def test_not_found_is_an_error(self, project, create_user):
        result = get_entity(create_user, project.workspace.slug, "work_item", "00000000-0000-0000-0000-000000000000")
        assert "error" in result

    @pytest.mark.django_db
    def test_a_non_member_cannot_read_the_item(self, project, create_user, other_user):
        issue = Issue.objects.create(
            project=project, workspace=project.workspace, name="Secret", created_by=create_user
        )

        by_uuid = get_entity(other_user, project.workspace.slug, "work_item", str(issue.id))
        by_ident = get_entity(other_user, project.workspace.slug, "work_item", "CAP-1", {"project_id": str(project.id)})

        assert "error" in by_uuid
        assert "error" in by_ident

    @pytest.mark.django_db
    def test_list_pages_with_a_cursor(self, project, create_user):
        for index in range(30):
            Issue.objects.create(
                project=project, workspace=project.workspace, name=f"Task {index}", created_by=create_user
            )

        page1 = list_entities(create_user, project.workspace.slug, "work_item", {"project_id": str(project.id)})
        assert len(page1["work_items"]) == 25
        assert page1["count"] == 30
        assert page1["truncated"] is True
        assert page1["next_cursor"]

        page2 = list_entities(
            create_user,
            project.workspace.slug,
            "work_item",
            {"project_id": str(project.id)},
            page1["next_cursor"],
        )
        assert len(page2["work_items"]) == 5
        assert page2["truncated"] is False

    @pytest.mark.django_db
    def test_count_and_truncated_are_true_past_the_500_cap(self, project, create_user):
        # More than the old 500-row slice: the total must be the real count and
        # the last page must report truncated: false, never a capped 500.
        Issue.objects.bulk_create(
            [
                Issue(project=project, workspace=project.workspace, name=f"Bulk {index}", created_by=create_user)
                for index in range(600)
            ]
        )

        page1 = list_entities(create_user, project.workspace.slug, "work_item", {"project_id": str(project.id)})
        assert page1["count"] == 600
        assert page1["truncated"] is True
        assert page1["next_cursor"]
        assert "hint" in page1

        # Walk to the last page and confirm it is not truncated.
        cursor = page1["next_cursor"]
        seen = len(page1["work_items"])
        last = page1
        while cursor:
            last = list_entities(
                create_user, project.workspace.slug, "work_item", {"project_id": str(project.id)}, cursor
            )
            seen += len(last["work_items"])
            cursor = last["next_cursor"]
        assert seen == 600
        assert last["truncated"] is False
        assert last["next_cursor"] is None
        assert last["count"] == 600


@pytest.mark.contract
class TestSearch:
    @pytest.mark.django_db
    def test_find_everything_about_tenancy(self, workspace, create_user):
        project = Project.objects.create(name="Housing", identifier="HOU", workspace=workspace)
        ProjectMember.objects.create(workspace=workspace, project=project, member=create_user, role=20, is_active=True)
        Issue.objects.create(
            project=project, workspace=workspace, name="Tenancy migration plan", created_by=create_user
        )
        Module.objects.create(project=project, workspace=workspace, name="Tenancy workstream")
        Sticky.objects.create(workspace=workspace, owner=create_user, name="Tenancy brain dump")

        result = search_entities(create_user, workspace.slug, "tenancy")

        assert "error" not in result
        results = result["results"]
        # Work items come from Plane's global search.
        assert any("tenancy" in (w.get("name") or "").lower() for w in results.get("work_item", []))
        # Modules too.
        assert any("tenancy" in (m.get("name") or "").lower() for m in results.get("module", []))
        # Stickies come from the local scan.
        assert any("tenancy" in (s.get("name") or "").lower() for s in results.get("sticky", []))

    @pytest.mark.django_db
    def test_search_requires_a_query(self, workspace, create_user):
        assert "error" in search_entities(create_user, workspace.slug, "")


@pytest.mark.contract
class TestGetPastFirstPage:
    """get() must find a record by UUID or exact name anywhere in the page, not
    just within the first 25 rows the old list-scan saw."""

    @pytest.mark.django_db
    def test_gets_the_30th_label_by_id_and_name(self, project, create_user):
        for index in range(1, 31):
            Label.objects.create(
                name=f"Label {index}", project=project, workspace=project.workspace, color="#000000"
            )

        target = Label.objects.get(name="Label 30")
        by_id = get_entity(
            create_user, project.workspace.slug, "label", str(target.id), {"project_id": str(project.id)}
        )
        by_name = get_entity(
            create_user, project.workspace.slug, "label", "Label 30", {"project_id": str(project.id)}
        )

        assert by_id["id"] == str(target.id)
        assert by_id["name"] == "Label 30"
        assert by_name["id"] == str(target.id)

    @pytest.mark.django_db
    def test_gets_the_30th_state_by_id_and_name_case_insensitively(self, project, create_user):
        for index in range(1, 31):
            State.objects.create(
                name=f"State {index}", project=project, workspace=project.workspace, group="backlog", color="#000000"
            )

        target = State.objects.get(name="State 30")
        by_id = get_entity(
            create_user, project.workspace.slug, "state", str(target.id), {"project_id": str(project.id)}
        )
        by_name = get_entity(
            create_user, project.workspace.slug, "state", "state 30", {"project_id": str(project.id)}
        )

        assert by_id["id"] == str(target.id)
        assert by_name["id"] == str(target.id)

    @pytest.mark.django_db
    def test_gets_the_30th_template_by_id_and_name(self, project, create_user):
        for index in range(1, 31):
            ProjectTemplate.objects.create(
                name=f"Template {index}", project=project, workspace=project.workspace, kind="task"
            )

        target = ProjectTemplate.objects.get(name="Template 30")
        by_id = get_entity(
            create_user, project.workspace.slug, "template", str(target.id), {"project_id": str(project.id)}
        )
        by_name = get_entity(
            create_user, project.workspace.slug, "template", "Template 30", {"project_id": str(project.id)}
        )

        assert by_id["id"] == str(target.id)
        assert by_id["name"] == "Template 30"
        assert by_name["id"] == str(target.id)

    @pytest.mark.django_db
    def test_get_of_a_project_scoped_entity_without_project_id_is_clear(self, project, create_user):
        label = Label.objects.create(name="Only label", project=project, workspace=project.workspace, color="#000")

        result = get_entity(create_user, project.workspace.slug, "label", str(label.id))

        assert "error" in result
        assert "project_id" in result["error"]


@pytest.mark.contract
class TestSearchPagingAndErrors:
    """search() walks every page and reports, rather than hides, a reader that
    needs a project_id."""

    @pytest.mark.django_db
    def test_search_pages_past_the_first_page(self, workspace, create_user):
        for index in range(30):
            Sticky.objects.create(workspace=workspace, owner=create_user, name=f"Sticky {index}")

        result = search_entities(create_user, workspace.slug, "Sticky", entities=["sticky"])

        assert "error" not in result
        assert len(result["results"]["sticky"]) == 30

    @pytest.mark.django_db
    def test_search_without_project_id_reports_the_project_scoped_entity(self, project, create_user):
        Label.objects.create(name="Bug", project=project, workspace=project.workspace, color="#000")

        result = search_entities(create_user, project.workspace.slug, "bug", entities=["label"])

        assert "error" not in result
        assert "label" in result["errors"]
        assert "project_id" in result["errors"]["label"]
        assert "label" not in result["results"]
