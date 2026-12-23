# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""``insert_visual`` end to end: one builder, four targets, undoable.

Covers the guarantees the visual tool promises: a visual lands in a work item, a
page, a comment and a template section; the stored block keeps its payload
through the sanitizer; ``after_block`` splices in the right place and refuses an
unknown id; bad Mermaid is refused with a useful message; and an approved write
can be undone back to the exact previous description.
"""

import html as html_lib
import json
import re

import pytest
from django.utils import timezone

from plane.db.models import (
    CopilotProposal,
    CopilotSession,
    Issue,
    Page,
    PageComment,
    Project,
    ProjectMember,
    ProjectPage,
    ProjectTemplate,
    ProjectTemplateSection,
)
from plane.utils import ai_copilot
from plane.utils.copilot.visuals import build_payload, render_visual_block
from plane.utils.template_sections_html import skeleton_html


VISA_MERMAID = 'flowchart TD\n  intake[Intake] --> review[Review]\n  review --> done[Done]'
VISA_CHART = {
    "kind": "bar",
    "title": "Work items by state",
    "metricLabel": "Work items",
    "points": [
        {"key": "todo", "name": "Todo", "value": 4},
        {"key": "done", "name": "Done", "value": 7},
    ],
}


@pytest.fixture
def project(workspace, create_user):
    project = Project.objects.create(name="Visuals", identifier="VIS", workspace=workspace)
    ProjectMember.objects.create(workspace=workspace, project=project, member=create_user, role=20, is_active=True)
    return project


@pytest.fixture
def item(project, create_user):
    return Issue.objects.create(
        project=project,
        workspace=project.workspace,
        name="Visa flow",
        description_html="<h2>Flow</h2><p>The steps.</p>",
        created_by=create_user,
    )


@pytest.fixture
def page(project, create_user):
    page = Page.objects.create(
        workspace=project.workspace,
        name="Handbook",
        description_html="<p>The handbook.</p>",
        owned_by=create_user,
    )
    ProjectPage.objects.create(project=project, page=page, workspace=project.workspace)
    return page


@pytest.fixture
def template(project):
    template = ProjectTemplate.objects.create(
        project=project, workspace=project.workspace, name="Design doc", kind="task"
    )
    ProjectTemplateSection.objects.create(template=template, order=0, key="flow", heading="Flow", prompt="Draw it.")
    return template


def _run(user, project, tool, args):
    return ai_copilot.execute_action(user, project.workspace.slug, tool, {"project_id": str(project.id), **args})


def _block_payloads(html):
    """Every (kind, payload) pair stored in ``html``."""
    found = []
    for match in re.finditer(r'data-block-kind="([^"]*)"[^>]*data-block-data="([^"]*)"', html):
        found.append((match.group(1), json.loads(html_lib.unescape(match.group(2)))))
    return found


# ---------------------------------------------------------------------------
# The one builder
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestOneBuilder:
    def test_a_mermaid_payload_round_trips_through_the_sanitizer(self):
        from plane.utils.content_validator import validate_html_content

        payload = build_payload("mermaid", mermaid=VISA_MERMAID, caption="Visa flow")
        block = render_visual_block(payload)
        is_valid, message, clean = validate_html_content(block)
        assert is_valid, message
        # The stored block is the editor's shape, and its payload decodes back to
        # exactly what was asked for — this is what the editor rebuilds from.
        assert clean.startswith('<div data-block="true" data-block-kind="mermaid"')
        assert _block_payloads(clean) == [("mermaid", payload)]

    def test_a_chart_payload_round_trips_through_the_sanitizer(self):
        from plane.utils.content_validator import validate_html_content

        payload = build_payload("chart", chart=VISA_CHART, caption="By state")
        is_valid, message, clean = validate_html_content(render_visual_block(payload))
        assert is_valid, message
        assert _block_payloads(clean) == [("chart", payload)]

    def test_an_html_payload_is_an_html_block_document(self):
        from plane.utils.content_validator import validate_html_content

        payload = build_payload("html", html="<!doctype html><html><body><p>Hi</p></body></html>", caption="Doc")
        assert payload["kind"] == "htmlBlock" and payload["kindOf"] == "html"
        is_valid, message, clean = validate_html_content(render_visual_block(payload))
        assert is_valid, message
        assert _block_payloads(clean) == [("htmlBlock", payload)]

    def test_exactly_one_source_matching_the_kind(self):
        from plane.utils.copilot.visuals import VisualError

        with pytest.raises(VisualError):
            build_payload("mermaid", mermaid=VISA_MERMAID, html="<p>x</p>")
        with pytest.raises(VisualError):
            build_payload("chart", chart=VISA_CHART, mermaid=VISA_MERMAID)
        with pytest.raises(VisualError):
            build_payload("mermaid")


# ---------------------------------------------------------------------------
# Four targets
# ---------------------------------------------------------------------------


@pytest.mark.contract
class TestTargets:
    @pytest.mark.django_db
    def test_a_visual_into_a_work_item(self, project, item, create_user):
        result = _run(
            create_user,
            project,
            "insert_visual",
            {"target": "work_item", "target_id": str(item.id), "kind": "mermaid", "mermaid": VISA_MERMAID,
             "caption": "Visa flow"},
        )
        assert "error" not in result, result
        item.refresh_from_db()
        assert "The steps." in item.description_html
        blocks = _block_payloads(item.description_html)
        assert [kind for kind, _ in blocks] == ["mermaid"]
        assert blocks[0][1]["diagram"] == VISA_MERMAID
        assert blocks[0][1]["caption"] == "Visa flow"

    @pytest.mark.django_db
    def test_a_visual_into_a_page(self, project, page, create_user):
        result = _run(
            create_user,
            project,
            "insert_visual",
            {"target": "page", "target_id": str(page.id), "kind": "chart", "chart": VISA_CHART, "caption": "Counts"},
        )
        assert "error" not in result, result
        page.refresh_from_db()
        assert "The handbook." in page.description_html
        blocks = _block_payloads(page.description_html)
        assert blocks[0][0] == "chart"
        assert blocks[0][1]["spec"]["title"] == "Work items by state"

    @pytest.mark.django_db
    def test_a_visual_into_a_comment(self, project, item, create_user):
        result = _run(
            create_user,
            project,
            "insert_visual",
            {"target": "comment", "identifier": str(item.id), "kind": "html",
             "html": "<!doctype html><html><body><b>live</b></body></html>", "caption": "A widget"},
        )
        assert "error" not in result, result
        from plane.db.models import IssueComment

        comment = IssueComment.objects.get(pk=result["id"])
        assert _block_payloads(comment.comment_html)[0][0] == "htmlBlock"

    @pytest.mark.django_db
    def test_a_visual_into_a_page_comment(self, project, page, create_user):
        result = _run(
            create_user,
            project,
            "insert_visual",
            {"target": "comment", "page_id": str(page.id), "kind": "mermaid", "mermaid": VISA_MERMAID},
        )
        assert "error" not in result, result
        comment = PageComment.objects.get(pk=result["id"])
        assert _block_payloads(comment.comment_html)[0][0] == "mermaid"

    @pytest.mark.django_db
    def test_a_visual_into_a_template_section(self, project, template, item, create_user):
        # A section only exists inside a document that had the template applied.
        item.description_html = f"<p>Intro.</p>{skeleton_html(template)}"
        item.save(update_fields=["description_html"])

        result = _run(
            create_user,
            project,
            "insert_visual",
            {"target": "template_section", "identifier": str(item.id), "template_id": str(template.id),
             "section_id": "flow", "kind": "mermaid", "mermaid": VISA_MERMAID, "caption": "The flow"},
        )
        assert "error" not in result, result
        item.refresh_from_db()
        # The visual lands inside the section, and everything around it survives.
        assert "Intro." in item.description_html
        assert "Flow" in item.description_html
        assert _block_payloads(item.description_html)[0][0] == "mermaid"
        span_start = item.description_html.index('data-section-id=')
        assert item.description_html.index('data-block-kind="mermaid"') > span_start

    @pytest.mark.django_db
    def test_a_template_section_the_document_lacks_is_refused(self, project, template, item, create_user):
        result = _run(
            create_user,
            project,
            "insert_visual",
            {"target": "template_section", "identifier": str(item.id), "template_id": str(template.id),
             "section_id": "flow", "kind": "mermaid", "mermaid": VISA_MERMAID},
        )
        assert "error" in result
        assert "apply the template" in result["error"].lower()


# ---------------------------------------------------------------------------
# Anchors
# ---------------------------------------------------------------------------


@pytest.mark.contract
class TestAnchors:
    @pytest.mark.django_db
    def test_after_block_splices_in_the_right_place(self, project, item, create_user):
        first = build_payload("mermaid", mermaid=VISA_MERMAID, caption="First")
        first_block = render_visual_block(first, block_id="blk-aaaaaaaaaa")
        item.description_html = f"<p>Before.</p>{first_block}<p>After.</p>"
        item.save(update_fields=["description_html"])

        result = _run(
            create_user,
            project,
            "insert_visual",
            {"target": "work_item", "target_id": str(item.id), "kind": "chart", "chart": VISA_CHART,
             "anchor": {"after_block": "blk-aaaaaaaaaa"}},
        )
        assert "error" not in result, result
        item.refresh_from_db()
        stored = item.description_html
        # The chart sits between the first block and "After.", not at the end.
        assert stored.index('data-block-kind="mermaid"') < stored.index('data-block-kind="chart"')
        assert stored.index('data-block-kind="chart"') < stored.index("After.")
        assert stored.index("Before.") < stored.index('data-block-kind="mermaid"')

    @pytest.mark.django_db
    def test_after_block_refuses_a_missing_id(self, project, item, create_user):
        before = item.description_html
        result = _run(
            create_user,
            project,
            "insert_visual",
            {"target": "work_item", "target_id": str(item.id), "kind": "mermaid", "mermaid": VISA_MERMAID,
             "anchor": {"after_block": "blk-doesnotexist"}},
        )
        assert "error" in result
        assert "blk-doesnotexist" in result["error"]
        item.refresh_from_db()
        assert item.description_html == before

    @pytest.mark.django_db
    def test_replace_drops_the_previous_body(self, project, item, create_user):
        result = _run(
            create_user,
            project,
            "insert_visual",
            {"target": "work_item", "target_id": str(item.id), "kind": "mermaid", "mermaid": VISA_MERMAID,
             "anchor": "replace"},
        )
        assert "error" not in result, result
        item.refresh_from_db()
        assert "The steps." not in item.description_html
        assert _block_payloads(item.description_html)[0][0] == "mermaid"


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


@pytest.mark.contract
class TestValidation:
    @pytest.mark.django_db
    def test_bad_mermaid_is_refused_with_a_useful_message(self, project, item, create_user):
        before = item.description_html
        result = _run(
            create_user,
            project,
            "insert_visual",
            {"target": "work_item", "target_id": str(item.id), "kind": "mermaid",
             "mermaid": "This is just a sentence, not a diagram."},
        )
        assert "error" in result
        message = result["error"].lower()
        assert "mermaid" in message
        assert "flowchart" in message  # names a keyword to use instead
        item.refresh_from_db()
        assert item.description_html == before

    @pytest.mark.django_db
    def test_a_mermaid_comment_line_before_the_keyword_is_accepted(self, project, item, create_user):
        result = _run(
            create_user,
            project,
            "insert_visual",
            {"target": "work_item", "target_id": str(item.id), "kind": "mermaid",
             "mermaid": "%% a comment\n\nsequenceDiagram\n  A->>B: hi"},
        )
        assert "error" not in result, result

    @pytest.mark.django_db
    def test_an_invalid_chart_is_refused(self, project, item, create_user):
        result = _run(
            create_user,
            project,
            "insert_visual",
            {"target": "work_item", "target_id": str(item.id), "kind": "chart",
             "chart": {"kind": "donut", "title": "x", "metricLabel": "y", "points": []}},
        )
        assert "error" in result
        assert "bar" in result["error"]

    @pytest.mark.django_db
    def test_an_oversized_document_is_vaulted_and_referenced(self, project, item, create_user, monkeypatch):
        # A document over the inline limit is no longer refused: it is written to
        # the project Vault and the block carries a reference (see 6/8). Only a
        # visual that *cannot* be vaulted (a chart, a diagram) has a size limit.
        monkeypatch.setattr(
            "django.core.files.storage.FileSystemStorage.save",
            lambda self, name, content, max_length=None: name,
        )
        huge = "x" * (600 * 1024)
        result = _run(
            create_user,
            project,
            "insert_visual",
            {"target": "work_item", "target_id": str(item.id), "kind": "html", "html": f"<p>{huge}</p>"},
        )

        assert "error" not in result, result
        item.refresh_from_db()
        payload = _block_payloads(item.description_html)[0][1]
        assert "html" not in payload
        assert payload["ref"].startswith("vault:")
        # The stored document is never put in the work item's own HTML.
        assert huge[:64] not in item.description_html

    @pytest.mark.django_db
    def test_an_unknown_kind_is_refused(self, project, item, create_user):
        result = _run(
            create_user,
            project,
            "insert_visual",
            {"target": "work_item", "target_id": str(item.id), "kind": "svg", "html": "<p>x</p>"},
        )
        assert "error" in result


# ---------------------------------------------------------------------------
# Undo
# ---------------------------------------------------------------------------


def _propose(workspace, user, tool, arguments):
    session = CopilotSession.objects.create(workspace=workspace, user=user)
    return CopilotProposal.objects.create(
        session=session,
        user=user,
        workspace=workspace,
        tool=tool,
        arguments=arguments,
        expires_at=timezone.now() + ai_copilot.PROPOSAL_TTL,
    )


def _approve(user, workspace, proposal):
    return ai_copilot.decide_proposal(user, workspace, str(proposal.id), {"id": str(proposal.id), "approved": True})


@pytest.mark.contract
class TestUndo:
    @pytest.mark.django_db
    def test_undo_restores_the_exact_previous_description(self, project, item, create_user):
        before = item.description_html
        proposal = _propose(
            project.workspace,
            create_user,
            "insert_visual",
            {"project_id": str(project.id), "target": "work_item", "target_id": str(item.id),
             "kind": "mermaid", "mermaid": VISA_MERMAID, "caption": "Flow"},
        )
        decided = _approve(create_user, project.workspace, proposal)
        assert decided["status"] == "applied", decided
        assert decided["undoable"] is True
        item.refresh_from_db()
        assert "data-block-kind=\"mermaid\"" in item.description_html

        result = ai_copilot.undo_proposal(create_user, project.workspace, str(proposal.id))
        assert result["status"] == "undone", result
        item.refresh_from_db()
        assert item.description_html == before

    @pytest.mark.django_db
    def test_undo_of_a_page_visual_restores_the_page(self, project, page, create_user):
        before = page.description_html
        proposal = _propose(
            project.workspace,
            create_user,
            "insert_visual",
            {"project_id": str(project.id), "target": "page", "target_id": str(page.id),
             "kind": "chart", "chart": VISA_CHART},
        )
        assert _approve(create_user, project.workspace, proposal)["status"] == "applied"
        page.refresh_from_db()
        assert "data-block-kind=\"chart\"" in page.description_html

        assert ai_copilot.undo_proposal(create_user, project.workspace, str(proposal.id))["status"] == "undone"
        page.refresh_from_db()
        assert page.description_html == before

    @pytest.mark.django_db
    def test_undo_of_a_comment_visual_deletes_the_comment(self, project, item, create_user):
        proposal = _propose(
            project.workspace,
            create_user,
            "insert_visual",
            {"project_id": str(project.id), "target": "comment", "identifier": str(item.id),
             "kind": "mermaid", "mermaid": VISA_MERMAID},
        )
        decided = _approve(create_user, project.workspace, proposal)
        assert decided["status"] == "applied", decided
        comment_id = decided["result"]["id"]
        from plane.db.models import IssueComment

        assert IssueComment.objects.filter(pk=comment_id, deleted_at__isnull=True).exists()

        assert ai_copilot.undo_proposal(create_user, project.workspace, str(proposal.id))["status"] == "undone"
        assert not IssueComment.objects.filter(pk=comment_id, deleted_at__isnull=True).exists()

    @pytest.mark.django_db
    def test_the_deprecated_alias_is_undoable(self, project, item, create_user):
        before = item.description_html
        proposal = _propose(
            project.workspace,
            create_user,
            "insert_html_block",
            {"project_id": str(project.id), "identifier": str(item.id), "html": "<p>widget</p>", "caption": "W"},
        )
        decided = _approve(create_user, project.workspace, proposal)
        assert decided["status"] == "applied", decided
        item.refresh_from_db()
        assert "data-block-kind=\"htmlBlock\"" in item.description_html

        assert ai_copilot.undo_proposal(create_user, project.workspace, str(proposal.id))["status"] == "undone"
        item.refresh_from_db()
        assert item.description_html == before


# ---------------------------------------------------------------------------
# The alias
# ---------------------------------------------------------------------------


@pytest.mark.contract
class TestAlias:
    @pytest.mark.django_db
    def test_insert_html_block_writes_the_visual_block(self, project, item, create_user):
        result = _run(
            create_user,
            project,
            "insert_html_block",
            {"identifier": str(item.id), "html": "<div><b>Flow</b></div>", "caption": "Flow"},
        )
        assert "error" not in result, result
        item.refresh_from_db()
        blocks = _block_payloads(item.description_html)
        assert blocks[0][0] == "htmlBlock"
        assert blocks[0][1]["html"] == "<div><b>Flow</b></div>"

    @pytest.mark.unit
    def test_the_alias_is_deprecated_in_its_description(self):
        from plane.utils.copilot import registry

        schema = registry.get("insert_html_block").schema["function"]
        assert "deprecated" in schema["description"].lower()
        assert "insert_visual" in schema["description"]

    @pytest.mark.unit
    def test_both_tools_share_one_area_and_switch(self):
        from plane.utils.copilot import registry
        from plane.utils.copilot_registry import entity_write_tools

        assert registry.get("insert_visual").area == registry.get("insert_html_block").area == "visuals"
        # Both switch off with work-item writes (their document target).
        assert "insert_visual" in entity_write_tools("work_item")
        assert "insert_html_block" in entity_write_tools("work_item")
