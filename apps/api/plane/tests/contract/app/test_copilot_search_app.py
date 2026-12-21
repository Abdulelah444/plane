# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Contract tests for the Copilot's hybrid search.

Three acceptance questions:
1. A query that matches only a work item's *description* (or *comment*) finds the
   item — the old title-only ``icontains`` never did.
2. A synonym query finds the item through the vector leg, with a fake embedder.
3. Nothing leaks across projects the caller cannot access.
"""

import pytest

from plane.db.models import (
    CopilotEmbedding,
    EmbeddingModel,
    Issue,
    IssueComment,
    Project,
    ProjectMember,
)
from plane.utils import copilot_embedding, copilot_search


@pytest.fixture
def project(workspace, create_user):
    project = Project.objects.create(name="Cap", identifier="CAP", workspace=workspace)
    ProjectMember.objects.create(workspace=workspace, project=project, member=create_user, role=20, is_active=True)
    return project


@pytest.mark.contract
class TestFullTextSearch:
    @pytest.mark.django_db
    def test_finds_an_issue_by_a_description_only_word(self, project, create_user):
        Issue.objects.create(
            project=project,
            workspace=project.workspace,
            name="Plan",
            description_html="<p>quarterly budget forecast for finance</p>",
            created_by=create_user,
        )

        result = copilot_search.search_work_items(
            create_user, project.workspace.slug, "budget", project_id=str(project.id)
        )

        names = [r["name"] for r in result["results"]]
        assert "Plan" in names, result

    @pytest.mark.django_db
    def test_the_general_search_tool_finds_description_matches(self, project, create_user):
        from plane.utils.copilot_registry import search_entities

        Issue.objects.create(
            project=project,
            workspace=project.workspace,
            name="Plan",
            description_html="<p>quarterly budget forecast for finance</p>",
            created_by=create_user,
        )

        result = search_entities(create_user, project.workspace.slug, "forecast", entities=["work_item"])

        names = [w.get("name") for w in result["results"].get("work_item", [])]
        assert "Plan" in names, result

    @pytest.mark.django_db
    def test_matches_with_a_headline_snippet(self, project, create_user):
        Issue.objects.create(
            project=project,
            workspace=project.workspace,
            name="Plan",
            description_html="<p>quarterly budget forecast for finance</p>",
            created_by=create_user,
        )

        result = copilot_search.search_work_items(
            create_user, project.workspace.slug, "forecast", project_id=str(project.id)
        )

        row = result["results"][0]
        assert "forecast" in (row.get("snippet") or "").lower()
        assert "description" in row["matched"]

    @pytest.mark.django_db
    def test_finds_an_issue_by_a_word_only_in_a_comment(self, project, create_user):
        issue = Issue.objects.create(
            project=project,
            workspace=project.workspace,
            name="Plan",
            description_html="",
            created_by=create_user,
        )
        IssueComment.objects.create(
            issue=issue,
            project=project,
            workspace=project.workspace,
            actor=create_user,
            created_by=create_user,
            comment_html="<p>the launch is blocked on legal review</p>",
        )

        result = copilot_search.search_work_items(
            create_user, project.workspace.slug, "legal", project_id=str(project.id)
        )

        names = [r["name"] for r in result["results"]]
        assert "Plan" in names, result
        matched = result["results"][0]["matched"]
        assert "comment" in matched

    @pytest.mark.django_db
    def test_title_matching_still_works(self, project, create_user):
        Issue.objects.create(
            project=project,
            workspace=project.workspace,
            name="Tenancy migration plan",
            created_by=create_user,
        )

        result = copilot_search.search_work_items(
            create_user, project.workspace.slug, "tenancy", project_id=str(project.id)
        )

        assert any("tenancy" in (r["name"] or "").lower() for r in result["results"])


@pytest.mark.contract
class TestVectorSearch:
    def _enable_meaning(self, workspace, model_name="fake-model"):
        workspace.ai_settings = {copilot_embedding.SEARCH_BY_MEANING_KEY: True}
        workspace.save(update_fields=["ai_settings"])
        EmbeddingModel.objects.create(
            name=model_name,
            source=EmbeddingModel.SOURCE_LOCAL,
            status=EmbeddingModel.STATUS_READY,
        )

    @pytest.mark.django_db
    def test_a_synonym_query_finds_the_item_via_the_vector(self, project, create_user, workspace, monkeypatch):
        self._enable_meaning(workspace)
        issue = Issue.objects.create(
            project=project,
            workspace=project.workspace,
            name="Recurring payments",
            description_html="<p>handles the monthly charge</p>",
            created_by=create_user,
        )
        CopilotEmbedding.objects.create(
            workspace=workspace,
            project=project,
            entity_type=CopilotEmbedding.ENTITY_WORK_ITEM,
            entity_id=issue.id,
            model_key="fake-model",
            embedding=[1.0, 0.0, 0.0],
            chunk_text="recurring payments monthly charge",
        )

        # The embedder returns the "recurring/subscription" vector for the synonym
        # query; nothing in the item's title or description contains those words.
        monkeypatch.setattr(
            copilot_embedding,
            "embed",
            lambda model, texts: [
                [1.0, 0.0, 0.0] if any(w in t for w in ("subscription", "billing", "recurring")) else [0.0, 0.0, 1.0]
                for t in texts
            ],
        )

        result = copilot_search.search_work_items(
            create_user, workspace.slug, "subscription billing", project_id=str(project.id)
        )

        ids = [r["id"] for r in result["results"]]
        assert str(issue.id) in ids, result
        row = next(r for r in result["results"] if r["id"] == str(issue.id))
        assert "meaning" in row["matched"]

    @pytest.mark.django_db
    def test_find_similar_returns_the_nearest_and_skips_self(self, project, create_user, workspace, monkeypatch):
        self._enable_meaning(workspace)
        a = Issue.objects.create(project=project, workspace=workspace, name="Alpha", created_by=create_user)
        b = Issue.objects.create(project=project, workspace=workspace, name="Beta", created_by=create_user)
        c = Issue.objects.create(project=project, workspace=workspace, name="Gamma", created_by=create_user)
        CopilotEmbedding.objects.create(
            workspace=workspace,
            project=project,
            entity_type=CopilotEmbedding.ENTITY_WORK_ITEM,
            entity_id=b.id,
            model_key="fake-model",
            embedding=[0.9, 0.1, 0.0],
            chunk_text="beta",
        )
        CopilotEmbedding.objects.create(
            workspace=workspace,
            project=project,
            entity_type=CopilotEmbedding.ENTITY_WORK_ITEM,
            entity_id=c.id,
            model_key="fake-model",
            embedding=[0.5, 0.0, 0.5],
            chunk_text="gamma",
        )

        monkeypatch.setattr(copilot_embedding, "embed", lambda model, texts: [[1.0, 0.0, 0.0] for _ in texts])

        result = copilot_search.find_similar(create_user, workspace.slug, "work_item", str(a.id), str(project.id))

        similar = {s["id"]: s for s in result["similar"]}
        assert str(b.id) == result["similar"][0]["id"]
        assert str(a.id) not in similar
        assert sorted(similar) == sorted([str(b.id), str(c.id)])


@pytest.mark.contract
class TestAccessScope:
    @pytest.mark.django_db
    def test_no_cross_project_leak(self, project, workspace, create_user):
        # A second project the caller is *not* a member of.
        other = Project.objects.create(name="Other", identifier="OTH", workspace=workspace)
        Issue.objects.create(
            project=project,
            workspace=workspace,
            name="Alpha",
            description_html="<p>the secret ingredient is vanilla</p>",
            created_by=create_user,
        )
        Issue.objects.create(
            project=other,
            workspace=workspace,
            name="Beta",
            description_html="<p>the secret ingredient is vanilla</p>",
            created_by=create_user,
        )

        result = copilot_search.search_work_items(create_user, workspace.slug, "vanilla")

        names = [r["name"] for r in result["results"]]
        assert "Alpha" in names
        assert "Beta" not in names

    @pytest.mark.django_db
    def test_a_non_member_search_is_empty(self, project, workspace, create_user):
        from plane.db.models import User

        other = User.objects.create(email="stranger@example.com", username="stranger")
        Issue.objects.create(
            project=project,
            workspace=workspace,
            name="Visible",
            description_html="<p>vanilla</p>",
            created_by=create_user,
        )

        result = copilot_search.search_work_items(other, workspace.slug, "vanilla")

        assert result["results"] == []
