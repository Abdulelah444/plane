# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The generation job: ordered sections, progress written as it goes, stop, failures isolated."""

import pytest

from plane.db.models import ProjectTemplate, ProjectTemplateSection, TemplateGeneration
from plane.db.models.template_generation import (
    JOB_DONE,
    JOB_STOPPED,
    STATUS_DONE,
    STATUS_FAILED,
    STATUS_STOPPED,
)
from plane.utils import template_generation_job as job
from plane.utils.ai_provider import ResolvedAIProvider

PROVIDER = ResolvedAIProvider(
    base_url="http://localhost:9/v1", model="stub", api_key="k", label="Stub", source="user"
)


@pytest.fixture
def template(workspace, create_user):
    from plane.db.models import Project

    project = Project.objects.create(name="Job", identifier="JOB", workspace=workspace)
    from plane.db.models import ProjectMember

    ProjectMember.objects.create(workspace=workspace, project=project, member=create_user, role=20, is_active=True)
    template = ProjectTemplate.objects.create(
        project=project, workspace=workspace, name="T", kind="task", rules="Use the source."
    )
    ProjectTemplateSection.objects.create(
        template=template, key="what", heading="What", prompt="p", blocks=[{"type": "prose"}], order=0
    )
    ProjectTemplateSection.objects.create(
        template=template, key="not", heading="Not", prompt="p", blocks=[{"type": "table"}], order=1
    )
    ProjectTemplateSection.objects.create(
        template=template, key="open", heading="Open", source="collected", order=2
    )
    return project, template


def _run(monkeypatch, template, replies):
    """Run the worker synchronously with scripted section replies."""
    calls = []

    def fake_generate_section(provider, section, source, earlier=None):
        calls.append(section["key"])
        value = replies.get(section["key"])
        if value is None:
            return {"data": None, "error": ["boom"], "attempts": 3}
        return {"data": value, "error": None, "attempts": 1}

    monkeypatch.setattr(job, "generate_section", fake_generate_section)
    generation = TemplateGeneration.objects.create(
        project=template.project,
        workspace=template.workspace,
        template=template,
        source_text="A source document.",
        status="running",
    )
    rows = job.prepare_sections(generation)
    job.run_generation(str(generation.pk), PROVIDER, manage_connections=False)
    generation.refresh_from_db()
    return generation, rows, calls


@pytest.mark.contract
class TestGenerationJobPartial:
    @pytest.mark.django_db
    def test_usable_data_with_errors_is_stored_partial_and_counts_as_content(self, monkeypatch, template):
        """A section the model half wrote keeps its data, says what is missing, and
        is content for the sections after it — not a plain failure."""
        from plane.db.models.template_generation import STATUS_PARTIAL

        project, tpl = template

        def fake_generate_section(provider, section, source, earlier=None):
            if section["key"] == "what":
                # Usable, but the model left something out: the run must say so.
                return {
                    "data": {"0": {"paragraphs": ["half written"]}},
                    "error": ['Card R1 is missing "who" (Who may call).'],
                    "attempts": 2,
                }
            # The later section receives the partial section's data as context.
            assert "what" in (earlier or {}), earlier
            return {"data": {"0": {"rows": []}}, "error": None, "attempts": 1}

        monkeypatch.setattr(job, "generate_section", fake_generate_section)
        generation = TemplateGeneration.objects.create(
            project=project, workspace=tpl.workspace, template=tpl, source_text="src", status="running"
        )
        job.prepare_sections(generation)
        job.run_generation(str(generation.pk), PROVIDER, manage_connections=False)

        what = generation.section_runs.get(key="what")
        assert what.status == STATUS_PARTIAL
        assert what.data == {"0": {"paragraphs": ["half written"]}}
        assert "Who may call" in what.error


@pytest.mark.contract
class TestGenerationJob:
    @pytest.mark.django_db
    def test_sections_run_in_template_order_with_collected_last(self, monkeypatch, template):
        project, tpl = template
        replies = {"what": {"0": {"paragraphs": ["a"]}}, "not": {"0": {"rows": []}}}
        generation, rows, calls = _run(monkeypatch, tpl, replies)

        # The model is asked only for generated sections, in order.
        assert calls == ["what", "not"]
        # Collection happens last, by code.
        assert [row.key for row in rows] == ["what", "not", "open"]
        assert generation.status == JOB_DONE

    @pytest.mark.django_db
    def test_each_section_records_its_status_and_html(self, monkeypatch, template):
        project, tpl = template
        replies = {
            "what": {"0": {"paragraphs": ["one line"]}},
            "not": {"0": {"rows": [{"job": "x", "owner": "y"}]}},
        }
        generation, _, _ = _run(monkeypatch, tpl, replies)

        what = generation.section_runs.get(key="what")
        assert what.status == STATUS_DONE
        assert "one line" in what.html
        assert what.elapsed_ms >= 0

        not_row = generation.section_runs.get(key="not")
        assert "<table>" in not_row.html

    @pytest.mark.django_db
    def test_a_failing_section_does_not_stop_the_others(self, monkeypatch, template):
        project, tpl = template
        generation, _, _ = _run(monkeypatch, tpl, {"not": {"0": {"rows": []}}})

        assert generation.section_runs.get(key="what").status == STATUS_FAILED
        assert generation.section_runs.get(key="not").status == STATUS_DONE
        assert generation.status == JOB_DONE

    @pytest.mark.django_db
    def test_the_open_questions_section_is_filled_from_other_sections(self, monkeypatch, template):
        project, tpl = template
        generation, _, _ = _run(
            monkeypatch, tpl, {"what": {"0": {"paragraphs": [{"open": "who decides?"}]}}, "not": {"0": {"rows": []}}}
        )

        assert generation.section_runs.get(key="open").status == STATUS_DONE
        assert any(item["question"] == "who decides?" for item in generation.open_items)

    @pytest.mark.django_db
    def test_a_stop_request_leaves_remaining_sections_stopped(self, monkeypatch, template):
        project, tpl = template

        def stop_after_first(provider, section, source, earlier=None):
            # The user presses Stop while the first section is in flight.
            TemplateGeneration.objects.filter(pk=generation.pk).update(status=JOB_STOPPED)
            return {"data": {"0": {"paragraphs": ["first"]}}, "error": None, "attempts": 1}

        generation = TemplateGeneration.objects.create(
            project=project,
            workspace=project.workspace,
            template=tpl,
            source_text="s",
            status="running",
        )
        monkeypatch.setattr(job, "generate_section", stop_after_first)
        job.prepare_sections(generation)
        job.run_generation(str(generation.pk), PROVIDER, manage_connections=False)

        generation.refresh_from_db()
        statuses = {row.key: row.status for row in generation.section_runs.all()}
        assert statuses["what"] == STATUS_DONE
        assert statuses["not"] == STATUS_STOPPED
        assert generation.status == JOB_STOPPED


@pytest.mark.contract
class TestStaleRunReaper:
    @pytest.mark.django_db
    def test_a_long_untouched_run_is_marked_failed(self, template):
        from datetime import timedelta

        from django.utils import timezone

        from plane.app.views.template_generation import _reap_if_stale

        project, tpl = template
        generation = TemplateGeneration.objects.create(
            project=project,
            workspace=project.workspace,
            template=tpl,
            source_text="s",
            status="running",
        )
        rows = job.prepare_sections(generation)
        # Pretend the worker died ten minutes ago.
        TemplateGeneration.objects.filter(pk=generation.pk).update(
            updated_at=timezone.now() - timedelta(minutes=12)
        )
        generation.refresh_from_db()

        reaped = _reap_if_stale(generation)

        assert reaped.status == "failed"
        assert "stopped" in reaped.error
        assert "worker" in reaped.error
        # Nothing is left looking like it is still queued.
        statuses = set(reaped.section_runs.values_list("status", flat=True))
        assert "queued" not in statuses
        assert len(rows) == 3

    @pytest.mark.django_db
    def test_a_recent_run_is_left_alone(self, template):
        from plane.app.views.template_generation import _reap_if_stale

        project, tpl = template
        generation = TemplateGeneration.objects.create(
            project=project, workspace=project.workspace, template=tpl, source_text="s", status="running"
        )
        assert _reap_if_stale(generation).status == "running"

    @pytest.mark.django_db
    def test_a_finished_run_is_never_reaped(self, template):
        from datetime import timedelta

        from django.utils import timezone

        from plane.app.views.template_generation import _reap_if_stale

        project, tpl = template
        generation = TemplateGeneration.objects.create(
            project=project, workspace=project.workspace, template=tpl, source_text="s", status="done"
        )
        TemplateGeneration.objects.filter(pk=generation.pk).update(updated_at=timezone.now() - timedelta(hours=1))
        generation.refresh_from_db()
        assert _reap_if_stale(generation).status == "done"
