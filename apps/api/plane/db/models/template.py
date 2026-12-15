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
    """One ordered section of a template: a heading and the AI prompt for it."""

    template = models.ForeignKey(
        ProjectTemplate,
        on_delete=models.CASCADE,
        related_name="sections",
    )
    heading = models.CharField(max_length=255)
    prompt = models.TextField(blank=True)
    order = models.PositiveIntegerField(default=0)

    class Meta:
        verbose_name = "Project Template Section"
        verbose_name_plural = "Project Template Sections"
        db_table = "project_template_sections"
        ordering = ("order", "created_at")

    def __str__(self) -> str:
        return f"{self.template_id} <{self.heading}>"
