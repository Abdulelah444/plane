# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

import uuid

from django.conf import settings
from django.utils import timezone

# Django imports
from django.db import models

# Module imports
from plane.utils.html_processor import strip_tags

from .base import BaseModel
from .project import ProjectBaseModel


def get_view_props():
    return {"full_width": False}


class Page(BaseModel):
    PRIVATE_ACCESS = 1
    PUBLIC_ACCESS = 0
    DEFAULT_SORT_ORDER = 65535

    ACCESS_CHOICES = ((PRIVATE_ACCESS, "Private"), (PUBLIC_ACCESS, "Public"))

    workspace = models.ForeignKey("db.Workspace", on_delete=models.CASCADE, related_name="pages")
    name = models.TextField(blank=True)
    description_json = models.JSONField(default=dict, blank=True)
    description_binary = models.BinaryField(null=True)
    description_html = models.TextField(blank=True, default="<p></p>")
    description_stripped = models.TextField(blank=True, null=True)
    owned_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="pages")
    access = models.PositiveSmallIntegerField(choices=((0, "Public"), (1, "Private")), default=0)
    color = models.CharField(max_length=255, blank=True)
    labels = models.ManyToManyField("db.Label", blank=True, related_name="pages", through="db.PageLabel")
    parent = models.ForeignKey(
        "self",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="child_page",
    )
    archived_at = models.DateField(null=True)
    is_locked = models.BooleanField(default=False)
    view_props = models.JSONField(default=get_view_props)
    logo_props = models.JSONField(default=dict)
    is_global = models.BooleanField(default=False)
    projects = models.ManyToManyField("db.Project", related_name="pages", through="db.ProjectPage")
    moved_to_page = models.UUIDField(null=True, blank=True)
    moved_to_project = models.UUIDField(null=True, blank=True)
    sort_order = models.FloatField(default=DEFAULT_SORT_ORDER)

    external_id = models.CharField(max_length=255, null=True, blank=True)
    external_source = models.CharField(max_length=255, null=True, blank=True)

    class Meta:
        verbose_name = "Page"
        verbose_name_plural = "Pages"
        db_table = "pages"
        ordering = ("-created_at",)

    def __str__(self):
        """Return owner email and page name"""
        return f"{self.owned_by.email} <{self.name}>"

    def save(self, *args, **kwargs):
        # Strip the html tags using html parser
        self.description_stripped = (
            None
            if (self.description_html == "" or self.description_html is None)
            else strip_tags(self.description_html)
        )
        super(Page, self).save(*args, **kwargs)


class PageComment(BaseModel):
    """A comment on a page, anchored to a quoted range or a caret spot of its body.

    Pages are collaborative: the body lives in a Yjs document the live server
    owns, so a comment is stored on its own row rather than inside the binary.
    A comment is anchored to either a quoted range (``anchor_kind="range"``,
    with ``quoted_text`` and its surrounding context) or a caret spot
    (``anchor_kind="spot"``, no ``quoted_text``, ``anchor_prefix`` and
    ``anchor_suffix`` give the bounded context around the caret). The
    ``thread_id`` is the id written into the body's ``<mark>`` (range) or
    ``<comment-spot>`` (spot) wrapper, which lets the anchor follow edits other
    people make. ``anchor_kind`` is NULL for a legacy general-discussion thread.
    The id is free-form on purpose: page threads live inside the document and
    never need to be a database key.
    """

    page = models.ForeignKey("db.Page", on_delete=models.CASCADE, related_name="page_comments", null=True, blank=True)
    # A comment on a work item description shares this model (one anchored
    # comment contract for pages and work items). Exactly one of `page` and
    # `issue` is set; see the check constraint below.
    issue = models.ForeignKey(
        "db.Issue", on_delete=models.CASCADE, related_name="description_comments", null=True, blank=True
    )
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="page_comments")
    comment_html = models.TextField(blank=True)
    comment_stripped = models.TextField(blank=True, null=True)
    thread_id = models.TextField(null=True, blank=True, db_index=True)
    # What the anchor points at: a quoted range or a zero-width spot (the caret
    # position, no selection). Every thread is one of the two: the legacy
    # general kind (NULL) was removed by migration 0194, and the column is NOT
    # NULL with a check constraint so a row can only ever be a range or a spot.
    anchor_kind = models.CharField(max_length=16)
    # Client-supplied idempotency key: a double click or retry of the same post
    # carries the same key and returns the comment that already exists instead
    # of creating a second one.
    idempotency_key = models.CharField(max_length=128, null=True, blank=True)
    quoted_text = models.TextField(blank=True, default="")
    anchor_prefix = models.TextField(blank=True, default="")
    anchor_suffix = models.TextField(blank=True, default="")
    # Additional anchors beyond the first (a page comment can quote several
    # ranges). Each entry is {"thread_id", "quoted_text", "prefix", "suffix",
    # "resolved_at", "resolved_by"}; the first anchor lives in the flat fields
    # above so the single-anchor fast path stays unchanged.
    extra_anchors = models.JSONField(default=list, blank=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="resolved_page_comment_threads",
    )
    # Set when the body is edited after posting; NULL while the comment is new.
    edited_at = models.DateTimeField(null=True, blank=True)
    # A tombstone: the first comment of a thread was deleted while replies
    # remained, so the row stays in place (anchor and author intact) with its
    # body cleared, and the thread reads "comment deleted" where it started.
    is_deleted = models.BooleanField(default=False)

    class Meta:
        verbose_name = "Page Comment"
        verbose_name_plural = "Page Comments"
        db_table = "page_comments"
        ordering = ("created_at",)
        constraints = [
            models.UniqueConstraint(
                fields=["page", "idempotency_key"],
                condition=models.Q(idempotency_key__isnull=False, deleted_at__isnull=True),
                name="page_comment_unique_idempotency_key_per_page",
            ),
            models.UniqueConstraint(
                fields=["issue", "idempotency_key"],
                condition=models.Q(idempotency_key__isnull=False, deleted_at__isnull=True),
                name="page_comment_unique_idempotency_key_per_issue",
            ),
            models.CheckConstraint(
                condition=models.Q(anchor_kind__in=["range", "spot"]),
                name="page_comment_anchor_kind_range_or_spot",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(page__isnull=False, issue__isnull=True)
                    | models.Q(page__isnull=True, issue__isnull=False)
                ),
                name="page_comment_target_page_or_issue",
            ),
        ]

    def __str__(self):
        return f"{self.page_id or self.issue_id} {self.actor_id} {self.thread_id or 'comment'}"

    def save(self, *args, **kwargs):
        self.comment_stripped = strip_tags(self.comment_html or "")
        super(PageComment, self).save(*args, **kwargs)


class PageCommentReaction(ProjectBaseModel):
    """A reaction to a page comment, one emoji per user per comment.

    ``reaction`` stores the emoji code points joined by ``-`` (for example
    ``128077`` for 👍), the same encoding the issue-comment reaction uses.
    """

    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="page_comment_reactions",
    )
    comment = models.ForeignKey(
        PageComment,
        on_delete=models.CASCADE,
        related_name="reactions",
    )
    reaction = models.TextField()

    class Meta:
        unique_together = ["comment", "actor", "reaction", "deleted_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["comment", "actor", "reaction"],
                condition=models.Q(deleted_at__isnull=True),
                name="page_comment_reaction_unique_comment_actor_reaction_when_deleted_at_null",
            )
        ]
        verbose_name = "Page Comment Reaction"
        verbose_name_plural = "Page Comment Reactions"
        db_table = "page_comment_reactions"
        ordering = ("-created_at",)

    def __str__(self):
        return f"{self.comment_id} {self.actor_id} {self.reaction}"


class PageLog(BaseModel):
    TYPE_CHOICES = (
        ("to_do", "To Do"),
        ("issue", "issue"),
        ("image", "Image"),
        ("video", "Video"),
        ("file", "File"),
        ("link", "Link"),
        ("cycle", "Cycle"),
        ("module", "Module"),
        ("back_link", "Back Link"),
        ("forward_link", "Forward Link"),
        ("page_mention", "Page Mention"),
        ("user_mention", "User Mention"),
    )
    transaction = models.UUIDField(default=uuid.uuid4)
    page = models.ForeignKey(Page, related_name="page_log", on_delete=models.CASCADE)
    entity_identifier = models.UUIDField(null=True, blank=True)
    entity_name = models.CharField(max_length=30, verbose_name="Transaction Type")
    entity_type = models.CharField(max_length=30, verbose_name="Entity Type", null=True, blank=True)
    workspace = models.ForeignKey("db.Workspace", on_delete=models.CASCADE, related_name="workspace_page_log")

    class Meta:
        unique_together = ["page", "transaction"]
        verbose_name = "Page Log"
        verbose_name_plural = "Page Logs"
        db_table = "page_logs"
        ordering = ("-created_at",)
        indexes = [
            models.Index(fields=["entity_type"], name="pagelog_entity_type_idx"),
            models.Index(fields=["entity_identifier"], name="pagelog_entity_id_idx"),
            models.Index(fields=["entity_name"], name="pagelog_entity_name_idx"),
            models.Index(fields=["entity_type", "entity_identifier"], name="pagelog_type_id_idx"),
            models.Index(fields=["entity_name", "entity_identifier"], name="pagelog_name_id_idx"),
        ]

    def __str__(self):
        return f"{self.page.name} {self.entity_name}"


class PageLabel(BaseModel):
    label = models.ForeignKey("db.Label", on_delete=models.CASCADE, related_name="page_labels")
    page = models.ForeignKey("db.Page", on_delete=models.CASCADE, related_name="page_labels")
    workspace = models.ForeignKey("db.Workspace", on_delete=models.CASCADE, related_name="workspace_page_label")

    class Meta:
        verbose_name = "Page Label"
        verbose_name_plural = "Page Labels"
        db_table = "page_labels"
        ordering = ("-created_at",)

    def __str__(self):
        return f"{self.page.name} {self.label.name}"


class ProjectPage(BaseModel):
    project = models.ForeignKey("db.Project", on_delete=models.CASCADE, related_name="project_pages")
    page = models.ForeignKey("db.Page", on_delete=models.CASCADE, related_name="project_pages")
    workspace = models.ForeignKey("db.Workspace", on_delete=models.CASCADE, related_name="project_pages")

    class Meta:
        unique_together = ["project", "page", "deleted_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["project", "page"],
                condition=models.Q(deleted_at__isnull=True),
                name="project_page_unique_project_page_when_deleted_at_null",
            )
        ]
        verbose_name = "Project Page"
        verbose_name_plural = "Project Pages"
        db_table = "project_pages"
        ordering = ("-created_at",)

    def __str__(self):
        return f"{self.project.name} {self.page.name}"


class PageVersion(BaseModel):
    workspace = models.ForeignKey("db.Workspace", on_delete=models.CASCADE, related_name="page_versions")
    page = models.ForeignKey("db.Page", on_delete=models.CASCADE, related_name="page_versions")
    last_saved_at = models.DateTimeField(default=timezone.now)
    owned_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="page_versions")
    description_binary = models.BinaryField(null=True)
    description_html = models.TextField(blank=True, default="<p></p>")
    description_stripped = models.TextField(blank=True, null=True)
    description_json = models.JSONField(default=dict, blank=True)
    sub_pages_data = models.JSONField(default=dict, blank=True)

    class Meta:
        verbose_name = "Page Version"
        verbose_name_plural = "Page Versions"
        db_table = "page_versions"
        ordering = ("-created_at",)

    def save(self, *args, **kwargs):
        # Strip the html tags using html parser
        self.description_stripped = (
            None
            if (self.description_html == "" or self.description_html is None)
            else strip_tags(self.description_html)
        )
        super(PageVersion, self).save(*args, **kwargs)
