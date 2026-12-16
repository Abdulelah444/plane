# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from django.db import models

from .base import BaseModel
from .project import ProjectBaseModel


class ProjectTemplate(ProjectBaseModel):
    """A reusable document template for a project.

    A template is a named, ordered set of sections, each with a heading and an
    AI prompt. When the user applies a template to a work item or page, the
    sections become plain headings with placeholder hint text; "Fill from
    document" later asks the model to write each section from that prompt.

    Templates are independent of work item type.
    """

    KIND_TASK = "task"
    KIND_PAGE = "page"
    KIND_CHOICES = ((KIND_TASK, "Work item"), (KIND_PAGE, "Page"))

    name = models.CharField(max_length=255)
    icon = models.CharField(max_length=255, blank=True, default="")
    kind = models.CharField(max_length=16, choices=KIND_CHOICES, default=KIND_TASK)
    is_default = models.BooleanField(default=False)
    sort_order = models.FloatField(default=65535)
    # Instructions sent with every section of this template (written once).
    rules = models.TextField(blank=True, default="")
    # Short summary shown in the template picker.
    description = models.CharField(max_length=255, blank=True, default="")

    class Meta:
        verbose_name = "Project Template"
        verbose_name_plural = "Project Templates"
        db_table = "project_templates"
        ordering = ("sort_order", "name")
        constraints = [
            # One default per kind, per project.
            models.UniqueConstraint(
                fields=["project", "kind"],
                condition=models.Q(is_default=True, deleted_at__isnull=True),
                name="uniq_default_template_per_project_kind",
            ),
            # Two live templates of the same name and kind would be ambiguous.
            models.UniqueConstraint(
                fields=["project", "kind", "name"],
                condition=models.Q(deleted_at__isnull=True),
                name="uniq_live_template_name_per_kind",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.project_id} <{self.kind}: {self.name}>"


class ProjectTemplateSection(BaseModel):
    """One ordered section of a template: a heading and the AI prompt for it.

    ``key`` is the stable slug used by ``ref`` cross-references; it never changes
    once set (rename the heading freely). ``blocks`` is the typed output shape;
    ``source`` says whether the model fills this section or our code collects it.
    """

    SOURCE_GENERATED = "generated"
    SOURCE_COLLECTED = "collected"
    SOURCE_CHOICES = ((SOURCE_GENERATED, "Generated"), (SOURCE_COLLECTED, "Collected"))

    template = models.ForeignKey(
        ProjectTemplate,
        on_delete=models.CASCADE,
        related_name="sections",
    )
    # Stable slug unique within the template, used by refs (e.g. "tests.name").
    key = models.CharField(max_length=64, blank=True, default="")
    heading = models.CharField(max_length=255)
    # Short text a human sees in an empty section — NOT the AI prompt.
    placeholder = models.CharField(max_length=140, blank=True, default="")
    # Instructions for the AI (unchanged).
    prompt = models.TextField(blank=True)
    # Typed output shape: an ordered list of block descriptors (see spec).
    blocks = models.JSONField(default=list, blank=True)
    # "generated" (model fills it) or "collected" (code builds it, e.g. open items).
    source = models.CharField(max_length=16, choices=SOURCE_CHOICES, default=SOURCE_GENERATED)
    # Only meaningful when source == "collected": which code collector to run.
    collector = models.CharField(max_length=32, blank=True, default="")
    # Cross-section consistency rules, expressed as short natural-language sentences
    # (parsed by the checks engine). See the seed template for examples.
    # Structured rules whose violations become FLAGS for a person to judge.
    # Each is {"id", "kind", "from", "field", "to", ..., "label"}; see
    # plane/utils/template_rules.py. The old prose `coverage` list is migrated
    # into this shape, and kept only as each rule's human label.
    coverage = models.JSONField(default=list, blank=True)
    rules = models.JSONField(default=list, blank=True)
    order = models.PositiveIntegerField(default=0)

    class Meta:
        verbose_name = "Project Template Section"
        verbose_name_plural = "Project Template Sections"
        db_table = "project_template_sections"
        ordering = ("order", "created_at")
        constraints = [
            models.UniqueConstraint(
                fields=["template", "key"],
                condition=models.Q(deleted_at__isnull=True) & ~models.Q(key=""),
                name="uniq_live_template_section_key",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.template_id} <{self.heading}>"
