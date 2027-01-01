# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""A template generation run: its source, its per-section progress, its result.

The job runs in the background and writes each section's status here as it goes,
so the UI can stream progress without any single HTTP request waiting on the
whole document. The source document is stored with the run and linked to the work
item or page, so a section can be regenerated later from the same source.
"""

from django.db import models

from .base import BaseModel
from .project import ProjectBaseModel

# One section's part of a run.
STATUS_QUEUED = "queued"
STATUS_GENERATING = "generating"
STATUS_DONE = "done"
# A section with usable data that is still missing something: it keeps its data
# and its error text, counts as content for later sections, and can be edited or
# regenerated. Never the same as ``failed`` (no usable data at all).
STATUS_PARTIAL = "partial"
STATUS_FAILED = "failed"
# A section the run never asked for: not a failure, and never content. A fill
# generates only the sections that have nothing yet, and a narrowed run only the
# ones it names, so the rest are deliberately left alone.
STATUS_SKIPPED = "skipped"
STATUS_STOPPED = "stopped"
#: Every section status that leaves content in the document (and so is read as
#: context by later sections, flags and open items).
STATUS_WITH_CONTENT = (STATUS_DONE, STATUS_PARTIAL)

JOB_PENDING = "pending"
JOB_RUNNING = "running"
JOB_DONE = "done"
JOB_FAILED = "failed"
JOB_STOPPED = "stopped"


class TemplateGeneration(ProjectBaseModel):
    """One generation run for a template + source, against one target document."""

    TARGET_ISSUE = "issue"
    TARGET_PAGE = "page"
    # A run for a work item that has not been saved yet: the create dialog was
    # closed mid-run, so the run keeps the typed draft and Accept lands there.
    TARGET_NEW_ISSUE = "new_issue"
    TARGET_CHOICES = (
        (TARGET_ISSUE, "Work item"),
        (TARGET_PAGE, "Page"),
        (TARGET_NEW_ISSUE, "New work item"),
    )

    template = models.ForeignKey(
        "db.ProjectTemplate",
        on_delete=models.CASCADE,
        related_name="generations",
    )
    status = models.CharField(max_length=16, default=JOB_PENDING)

    # The extracted text of the source, and how much of it we actually used.
    source_text = models.TextField(blank=True, default="")
    source_name = models.CharField(max_length=255, blank=True, default="")
    source_chars = models.IntegerField(default=0)
    source_truncated = models.BooleanField(default=False)

    # Where the result belongs, so "regenerate" can reuse the same source.
    target_kind = models.CharField(max_length=16, choices=TARGET_CHOICES, default=TARGET_ISSUE)
    target_issue = models.ForeignKey(
        "db.Issue",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="template_generations",
    )
    target_page = models.ForeignKey(
        "db.Page",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="template_generations",
    )

    # How the model was reached, shown in the generation bar.
    provider_label = models.CharField(max_length=255, blank=True, default="")
    model_name = models.CharField(max_length=255, blank=True, default="")

    # Flags for a person to judge (see plane/utils/template_rules.py). They never
    # block or change anything; `checks` is the stored column name.
    checks = models.JSONField(default=list, blank=True)
    # Rules that could not be run, with their text and the reason, so the UI can
    # say "2 rules not checked" rather than implying everything is clear.
    unchecked_rules = models.JSONField(default=list, blank=True)
    # Flags a person dismissed, with who and why. Kept so they can be restored;
    # a dismissal is a human judgement, never something the app decides.
    dismissed_flags = models.JSONField(default=list, blank=True)
    open_items = models.JSONField(default=list, blank=True)
    error = models.TextField(blank=True, default="")

    # What the run wrote into, so a later fill or regenerate can put each
    # section back exactly where it was instead of rebuilding the document.
    # ``document`` rewrites the whole description from the sections (the
    # original behaviour); ``sections`` means the target's ``templateSection``
    # nodes were applied on their own — a skeleton applied by the Copilot, or a
    # plain "create from template" — and only those nodes may be touched.
    WRITE_DOCUMENT = "document"
    WRITE_SECTIONS = "sections"
    WRITE_MODE_CHOICES = ((WRITE_DOCUMENT, "Whole document"), (WRITE_SECTIONS, "Template sections only"))
    write_mode = models.CharField(max_length=16, choices=WRITE_MODE_CHOICES, default=WRITE_DOCUMENT)
    # The description when this run first took the document over, so a skeleton
    # run can be undone by putting it back.
    base_html = models.TextField(blank=True, default="")

    # A run for a new, unsaved work item keeps what the person had typed in the
    # create dialog (title and description) so reopening the run can reopen the
    # dialog with it, and Accept has somewhere to land.
    draft_html = models.TextField(blank=True, default="")
    draft_title = models.CharField(max_length=255, blank=True, default="")

    # How a finished run was settled. Blank means it is still waiting for the
    # person (shown as "Ready to review"); accepted/dismissed runs are done and
    # are the only ones the 14-day cleanup leaves alone.
    RESOLUTION_ACCEPTED = "accepted"
    RESOLUTION_DISMISSED = "dismissed"
    RESOLUTION_CHOICES = (
        ("", "Waiting"),
        (RESOLUTION_ACCEPTED, "Accepted"),
        (RESOLUTION_DISMISSED, "Dismissed"),
    )
    resolution = models.CharField(max_length=16, choices=RESOLUTION_CHOICES, blank=True, default="")

    class Meta:
        verbose_name = "Template Generation"
        verbose_name_plural = "Template Generations"
        db_table = "template_generations"
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return f"{self.template_id} <{self.status}>"


class TemplateGenerationSection(BaseModel):
    """One section's progress and result inside a run."""

    generation = models.ForeignKey(
        TemplateGeneration,
        on_delete=models.CASCADE,
        related_name="section_runs",
    )
    key = models.CharField(max_length=64)
    heading = models.CharField(max_length=255)
    order = models.PositiveIntegerField(default=0)

    status = models.CharField(max_length=16, default=STATUS_QUEUED)
    # Validated block data, and the HTML our renderer produced from it.
    data = models.JSONField(null=True, blank=True)
    html = models.TextField(blank=True, default="")
    markdown = models.TextField(blank=True, default="")
    error = models.TextField(blank=True, default="")
    attempts = models.IntegerField(default=0)
    elapsed_ms = models.IntegerField(default=0)

    class Meta:
        verbose_name = "Template Generation Section"
        verbose_name_plural = "Template Generation Sections"
        db_table = "template_generation_sections"
        ordering = ("order", "created_at")

    def __str__(self) -> str:
        return f"{self.generation_id} <{self.key}: {self.status}>"
