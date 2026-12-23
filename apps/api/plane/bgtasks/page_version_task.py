# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

# Python imports
import json


# Third party imports
from celery import shared_task

# Django imports
from django.utils import timezone

# Module imports
from plane.db.models import Page, PageVersion
from plane.utils.exception_logger import log_exception
from plane.utils.version_history import decide_version, history_limit


@shared_task
def track_page_version(page_id, existing_instance, user_id):
    try:
        # Get the page
        page = Page.objects.get(id=page_id)

        # Get the current instance
        current_instance = json.loads(existing_instance) if existing_instance is not None else {}
        sub_pages = {}

        # Create a version if description_html is updated
        if current_instance.get("description_html") != page.description_html:
            # Fetch the latest page version
            page_version = PageVersion.objects.filter(page_id=page_id).order_by("-last_saved_at", "-created_at").first()

            # Content dedup first, then the per-author window: an identical
            # payload is a no-op whoever sent it and never costs a slot.
            decision = decide_version(page_version, user_id, page.description_html)

            if decision.action == "skip":
                return

            if decision.action == "update":
                version = decision.version
                version.description_html = page.description_html
                version.description_binary = page.description_binary
                version.description_json = page.description_json
                version.description_stripped = page.description_stripped
                version.sub_pages_data = sub_pages
                version.save(
                    update_fields=[
                        "description_html",
                        "description_binary",
                        "description_json",
                        "description_stripped",
                        "sub_pages_data",
                        "updated_at",
                    ]
                )
            else:
                # Create a new page version
                PageVersion.objects.create(
                    page_id=page_id,
                    workspace_id=page.workspace_id,
                    description_json=page.description_json,
                    description_html=page.description_html,
                    description_binary=page.description_binary,
                    description_stripped=page.description_stripped,
                    owned_by_id=user_id,
                    last_saved_at=timezone.now(),
                    sub_pages_data=sub_pages,
                )

            # Trim past this workspace's own cap, oldest first.
            limit = history_limit(page.workspace)
            excess = PageVersion.objects.filter(page_id=page_id).count() - limit
            if excess > 0:
                stale_ids = list(
                    PageVersion.objects.filter(page_id=page_id)
                    .order_by("last_saved_at", "created_at")
                    .values_list("id", flat=True)[:excess]
                )
                if stale_ids:
                    PageVersion.objects.filter(id__in=stale_ids).delete()

        return
    except Page.DoesNotExist:
        return
    except Exception as e:
        log_exception(e)
        return
