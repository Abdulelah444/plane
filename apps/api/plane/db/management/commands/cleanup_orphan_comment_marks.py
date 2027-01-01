# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""One-off cleanup: remove comment marks/spots that point at a deleted thread.

A stored page body or work item description can carry a ``<mark
data-comment-thread-id="...">`` (range) or ``<comment-spot
data-comment-thread-id="...">`` (spot) whose PageComment thread no longer
exists — a thread deleted before the body was cleaned, or a stale mark left
behind by an older version of the delete path. The editor hides these on load
(self-healing) but they still sit in the stored HTML.

This command finds every orphan mark/spot across all pages and issues, unwraps
the range marks (keeping their quoted text) and drops the spots, and backs up
every changed row to a JSONL file via ``plane.utils.migration_backup.RowBackup``
so the change can be reverted by hand. Idempotent: running it twice changes
nothing the second time, because the first run already removed the orphans.
"""

import logging

from django.core.management.base import BaseCommand

from plane.db.models import Issue, Page, PageComment
from plane.utils.comment_marks import (
    COMMENT_MARK_ATTRIBUTE,
    COMMENT_MARK_TAG,
    COMMENT_SPOT_TAG,
    strip_comment_mark_for_thread,
    stripped_text,
)
from plane.utils.migration_backup import RowBackup

logger = logging.getLogger(__name__)

BACKUP_NAME = "cleanup_orphan_comment_marks"


def _row_fields(obj):
    return {field.name: getattr(obj, field.name) for field in obj._meta.fields}


def orphan_thread_ids(target, html):
    """Every thread id a mark/spot in ``html`` points at that has no live comment.

    ``thread_id`` is scoped to its document (a page or an issue), so a mark is
    only orphaned when no live comment on the SAME document carries that thread
    id — never because a like-named thread exists on another page.
    """
    from bs4 import BeautifulSoup

    if not html or COMMENT_MARK_ATTRIBUTE not in html:
        return set()
    soup = BeautifulSoup(html, "html.parser")
    referenced = {
        element.get(COMMENT_MARK_ATTRIBUTE)
        for element in soup.find_all([COMMENT_MARK_TAG, COMMENT_SPOT_TAG], attrs={COMMENT_MARK_ATTRIBUTE: True})
    }
    referenced.discard(None)
    if not referenced:
        return set()
    target_filter = {"page_id": target.pk} if isinstance(target, Page) else {"issue_id": target.pk}
    live = set(
        PageComment.objects.filter(**target_filter, thread_id__in=referenced, deleted_at__isnull=True).values_list(
            "thread_id", flat=True
        )
    )
    return referenced - live


class Command(BaseCommand):
    help = "Remove comment marks/spots pointing at deleted threads across all pages and issues, with a backup."

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Report what would change without writing anything or creating a backup.",
        )

    def handle(self, *args, **options):
        dry_run = options["dry_run"]

        targets = list(Page.objects.exclude(description_html__isnull=True).exclude(description_html="").order_by("id"))
        targets += list(
            Issue.objects.exclude(description_html__isnull=True).exclude(description_html="").order_by("id")
        )

        changed_rows = 0
        stripped_marks = 0
        backup = None if dry_run else RowBackup(BACKUP_NAME, "Page_Issue")

        for target in targets:
            html = target.description_html or ""
            orphan_ids = orphan_thread_ids(target, html)
            if not orphan_ids:
                continue
            new_html = html
            for thread_id in orphan_ids:
                next_html = strip_comment_mark_for_thread(new_html, thread_id)
                if next_html != new_html:
                    stripped_marks += 1
                new_html = next_html
            if new_html == html:
                continue
            if not dry_run:
                backup.write(target.pk, _row_fields(target))
                target.description_html = new_html
                target.description_stripped = stripped_text(new_html) or None
                target.save(update_fields=["description_html", "description_stripped", "updated_at"])
            changed_rows += 1

        if backup is not None:
            backup.close()
            backup_path = backup.path
            logger.info(
                "cleanup_orphan_comment_marks: %s rows changed, %s marks stripped (backup %s)",
                changed_rows,
                stripped_marks,
                backup_path,
            )
            self.stdout.write(
                self.style.SUCCESS(
                    f"Cleaned {changed_rows} rows ({stripped_marks} orphan marks), backup: {backup_path}"
                )
            )
        else:
            self.stdout.write(
                self.style.WARNING(f"DRY RUN: would change {changed_rows} rows ({stripped_marks} orphan marks)")
            )
