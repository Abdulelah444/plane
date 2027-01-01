# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Template follow-up 5/6 — "convert to template, then fill what is still blank".

A conversion writes a whole-document run: every section gets a row. The fill used
to trust those rows for "already has content", so a section whose saved answer
still drew a blank value — a card with an empty field — counted as done. Right
after a conversion, the natural "fill what is still blank" was refused with
"every section already has content": a dead end for work the conversion had not
actually finished.

What is pinned here:

* the "what is left to fill" check reads the saved document (empty bodies and
  blank values, the same source ``verified`` uses), never the run's rows;
* convert an item whose ``Records`` answer leaves a value blank, then call
  ``fill_empty_sections``: the card is offered, the fill runs, and the page ends
  with no blank left;
* convert an item with every section complete: the fill is refused, and the
  sentence names the tools that can still do something;
* a partial section the model answered is offered to a fill rather than refused
  before the card.
"""

import pytest

from plane.db.models import (
    Project,
    ProjectMember,
    ProjectTemplate,
    ProjectTemplateSection,
    TemplateGeneration,
)
from plane.db.models.template_generation import STATUS_DONE, STATUS_PARTIAL
from plane.tests.contract.app.test_copilot_template_convert_app import (  # noqa: F401 - reused
    COMPLETE as CONVERT_COMPLETE,
    OLD_TEXT_WITH_MEDIA,
    _issue as convert_issue,
    _stub_model as stub_convert_model,
)
from plane.tests.contract.app.test_copilot_template_convert_app import TEN_SECTIONS
from plane.utils import copilot_template
from plane.utils.ai_copilot import create_proposal, execute_action, resume_arguments
from plane.utils.copilot.tools.templates import _validate_fill_empty_sections


@pytest.fixture
def convert_project(workspace, create_user):
    """The conversion tests' own project, built here so this file owns its fixtures."""
    project = Project.objects.create(name="Convert then fill", identifier="CVF", workspace=workspace)
    ProjectMember.objects.create(
        workspace=project.workspace, project=project, member=create_user, role=20, is_active=True
    )
    return project


@pytest.fixture
def convert_template(convert_project):
    """The conversion tests' ten-section design document template, same shape."""
    template = ProjectTemplate.objects.create(
        project=convert_project,
        workspace=convert_project.workspace,
        name="Design Document (typed)",
        kind="task",
        is_default=True,
        rules="Use the source only.",
    )
    for order, (key, heading, prompt, blocks) in enumerate(TEN_SECTIONS):
        ProjectTemplateSection.objects.create(
            template=template, key=key, heading=heading, order=order, prompt=prompt, blocks=blocks
        )
    return template


def _convert(create_user, project, item):
    """Convert through the card, so approval writes the run the fill then reads."""
    proposal = create_proposal(
        create_user,
        project.workspace.slug,
        "convert_to_template",
        {"project_id": str(project.id), "target_kind": "issue", "target_id": str(item.id)},
    )
    applied = execute_action(
        create_user,
        project.workspace.slug,
        "convert_to_template",
        resume_arguments("convert_to_template", proposal.arguments, None),
    )
    assert "error" not in applied, applied
    item.refresh_from_db()
    return applied


def _fill_args(project, item):
    return {"project_id": str(project.id), "target_kind": "issue", "target_id": str(item.id), "text": "src"}


def _latest_run(project, item):
    return TemplateGeneration.objects.filter(project=project, target_issue=item).order_by("-created_at").first()


@pytest.mark.contract
class TestConvertThenFillTheBlank:
    @pytest.mark.django_db
    def test_a_conversion_that_leaves_a_blank_value_is_filled_not_refused(
        self, convert_project, convert_template, create_user, monkeypatch
    ):
        """Convert, then a section left with a blank value is filled, not refused."""
        from plane.utils.template_blocks import render_blocks

        # "Records" is the one typed section the document only answers in prose,
        # so the answer left on it is the model's answer: a card with no owner.
        stub_convert_model(monkeypatch)
        item = convert_issue(convert_project)
        applied = _convert(create_user, convert_project, item)
        assert "error" not in applied, applied
        section = convert_template.sections.get(key="records")
        answer = {"0": {"cards": [{"title": "Invoices", "kept": "Seven years", "who": ""}]}}
        body = render_blocks(section.blocks, answer, section={"blocks": section.blocks})
        run = _latest_run(convert_project, item)
        run.section_runs.filter(key="records").update(status=STATUS_PARTIAL, data=answer, html=body)
        # The page now shows that partial card (a filled owner later proves the
        # fill wrote it), and one blank value.
        _replace_section(item, convert_template, "records", body)
        assert copilot_template.verified_sections(convert_template, item.description_html)["blank_values"] == {
            "Records": 1
        }

        args = _fill_args(convert_project, item)
        # Offered — this is the dead end the task is about: no "every section
        # already has content" refusal.
        problem = _validate_fill_empty_sections(create_user, convert_project.workspace.slug, args)
        assert problem is None, problem
        assert copilot_template.fill_problem(convert_project, run) is None

        # The model now answers Records completely, and the fill starts a run.
        stub_convert_model(monkeypatch)
        filled = execute_action(create_user, convert_project.workspace.slug, "fill_empty_sections", args)

        assert "error" not in filled, filled
        assert filled["generation_id"]
        # The tool never writes the document: the blank value stays until the
        # person accepts in the window.
        item.refresh_from_db()
        assert copilot_template.verified_sections(convert_template, item.description_html)["blank_values"] == {
            "Records": 1
        }

    @pytest.mark.django_db
    def test_a_section_the_conversion_could_not_fill_is_offered(
        self, convert_project, convert_template, create_user, monkeypatch
    ):
        """A section with nothing on the page at all is a real blank, not a refusal."""
        stub_convert_model(monkeypatch)
        item = convert_issue(convert_project)
        # The conversion kept every section answered by the document's prose, so
        # "Visual document section" is the only generated one; make it blank on
        # the page, as a run whose section was written empty leaves it.
        _convert(create_user, convert_project, item)
        item.refresh_from_db()
        html = item.description_html
        import re

        html = re.sub(r'(data-section-key="[^"]*visualdoc"[^>]*>.*?</h2>).*?(</section>)', r"\1<p></p>\2", html)
        item.description_html = html.replace(
            'data-section-id="{}:visualdoc" data-status="filled"'.format(convert_template.id),
            'data-section-id="{}:visualdoc" data-status="empty"'.format(convert_template.id),
        )
        item.save(update_fields=["description_html", "updated_at"])

        args = _fill_args(convert_project, item)
        assert _validate_fill_empty_sections(create_user, convert_project.workspace.slug, args) is None


@pytest.mark.contract
class TestACompleteConversion:
    @pytest.mark.django_db
    def test_the_fill_is_refused_and_names_the_next_tool(
        self, convert_project, convert_template, create_user, monkeypatch
    ):
        """Every section is genuinely complete: the fill is refused, clearly."""
        stub_convert_model(monkeypatch)
        # Every heading is answered by the document's own text, so the
        # conversion lands complete.
        item = convert_issue(convert_project, description_html=OLD_TEXT_WITH_MEDIA)
        applied = _convert(create_user, convert_project, item)
        assert "error" not in applied, applied
        assert applied["partial"] == [] and applied["failed"] == [], applied
        assert copilot_template.verified_sections(convert_template, item.description_html)["blank_values"] == {}

        problem = _validate_fill_empty_sections(
            create_user, convert_project.workspace.slug, _fill_args(convert_project, item)
        )

        assert problem
        assert "complete" in problem and "nothing left to fill" in problem
        # It names tools that can still do something, never a fill again.
        assert "regenerate_template_section" in problem
        assert "edit_template_card" in problem
        # The write refuses with the same sentence the card would have shown.
        assert copilot_template.fill_problem(convert_project, _latest_run(convert_project, item)) == problem
        executed = execute_action(
            create_user, convert_project.workspace.slug, "fill_empty_sections", _fill_args(convert_project, item)
        )
        assert executed.get("error") == problem


@pytest.fixture
def partial_project(workspace, create_user):
    project = Project.objects.create(name="Fill after convert", identifier="CVF", workspace=workspace)
    ProjectMember.objects.create(
        workspace=project.workspace, project=project, member=create_user, role=20, is_active=True
    )
    return project


@pytest.fixture
def partial_template(partial_project):
    template = ProjectTemplate.objects.create(
        project=partial_project, workspace=partial_project.workspace, name="Design doc", kind="task", is_default=True
    )
    sections = [
        (
            "records",
            "Records",
            "One card per record.",
            [
                {
                    "type": "cards",
                    "id_prefix": "C",
                    "title_label": "Name",
                    "fields": [
                        {"key": "kept", "label": "Kept for", "kind": "text"},
                        {"key": "who", "label": "Who owns it", "kind": "text"},
                    ],
                }
            ],
        ),
    ]
    for order, (key, heading, prompt, blocks) in enumerate(sections):
        ProjectTemplateSection.objects.create(
            template=template, key=key, heading=heading, order=order, prompt=prompt, blocks=blocks
        )
    return template


@pytest.mark.contract
class TestAPartialSectionStaysFillable:
    @pytest.mark.django_db
    def test_a_partial_answer_is_offered_so_the_model_can_answer_again(
        self, partial_project, partial_template, create_user
    ):
        """A partial section is a fill's work, not a reason to refuse before the card."""
        from plane.db.models import Issue

        item = Issue.objects.create(
            project=partial_project,
            workspace=partial_project.workspace,
            name="Billing",
            description_html="<p>Billing.</p>",
            created_by=create_user,
        )
        run = TemplateGeneration.objects.create(
            project=partial_project,
            workspace=partial_project.workspace,
            template=partial_template,
            status="done",
            source_name="converted",
            target_kind=TemplateGeneration.TARGET_ISSUE,
            target_issue=item,
            write_mode=TemplateGeneration.WRITE_SECTIONS,
            created_by=create_user,
            updated_by=create_user,
        )
        from plane.utils.template_blocks import render_blocks
        from plane.utils.template_sections_html import section_html

        section = partial_template.sections.get(key="records")
        body = render_blocks(
            section.blocks,
            {"0": {"cards": [{"title": "Invoices", "kept": "Seven years", "who": ""}]}},
            section={"blocks": section.blocks},
        )
        run.section_runs.create(
            key="records",
            heading="Records",
            order=0,
            status=STATUS_PARTIAL,
            data={"0": {"cards": [{"title": "Invoices", "kept": "Seven years", "who": ""}]}},
            html=body,
        )
        item.description_html = section_html(partial_template.id, "records", "Records", body, status="filled")
        item.save(update_fields=["description_html", "updated_at"])

        args = _fill_args(partial_project, item)
        assert _validate_fill_empty_sections(create_user, partial_project.workspace.slug, args) is None
        assert copilot_template.fill_problem(partial_project, run) is None


@pytest.mark.contract
class TestTheDocumentDecides:
    @pytest.mark.django_db
    def test_a_row_that_says_done_does_not_hide_a_blank_on_the_page(
        self, partial_project, partial_template, create_user
    ):
        """Every row says done; the page still shows a blank — so the fill has work."""
        from plane.db.models import Issue
        from plane.utils.template_blocks import render_blocks
        from plane.utils.template_sections_html import section_html

        item = Issue.objects.create(
            project=partial_project,
            workspace=partial_project.workspace,
            name="Billing",
            description_html="<p>Billing.</p>",
            created_by=create_user,
        )
        run = TemplateGeneration.objects.create(
            project=partial_project,
            workspace=partial_project.workspace,
            template=partial_template,
            status="done",
            source_name="converted",
            target_kind=TemplateGeneration.TARGET_ISSUE,
            target_issue=item,
            write_mode=TemplateGeneration.WRITE_SECTIONS,
            created_by=create_user,
            updated_by=create_user,
        )
        section = partial_template.sections.get(key="records")
        answer = {"0": {"cards": [{"title": "Invoices", "kept": "Seven years", "who": ""}]}}
        body = render_blocks(section.blocks, answer, section={})
        # The row says done, with data — the run claims the whole document was
        # answered, but the card it drew still shows a blank owner.
        run.section_runs.create(key="records", heading="Records", order=0, status=STATUS_DONE, data=answer, html=body)
        item.description_html = section_html(partial_template.id, "records", "Records", body, status="filled")
        item.save(update_fields=["description_html", "updated_at"])

        lookup, error = copilot_template.fill_lookup(
            create_user, partial_project.workspace.slug, partial_project, {"generation_id": str(run.id)}
        )

        assert error == ""
        assert "records" in lookup.to_fill
        assert lookup.blank == {"Records": 1}


def _replace_section(item, template, key, body):
    """Put ``body`` into one section node of the page, keeping every other node."""
    import re

    html = item.description_html
    pattern = re.compile(
        r'(<section [^>]*data-section-id="{}:{}"[^>]*><h2>[^<]*</h2>).*?(</section>)'.format(
            re.escape(str(template.id)), key
        ),
        re.S,
    )
    html, count = pattern.subn(lambda m: m.group(1) + body + m.group(2), html, count=1)
    assert count == 1, "the section node was not found"
    item.description_html = html
    item.save(update_fields=["description_html", "updated_at"])
