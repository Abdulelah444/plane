# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

# Python imports
from datetime import timedelta
import logging
from typing import Callable, Iterable

# Django imports
from django.conf import settings
from django.utils import timezone
from django.db.models import F, Window, Subquery
from django.db.models.functions import RowNumber

# Third party imports
from celery import shared_task

# Module imports
from plane.db.models import (
    CopilotAuditLog,
    EmailNotificationLog,
    PageVersion,
    APIActivityLog,
    IssueDescriptionVersion,
    TemplateGeneration,
    WebhookLog,
    Workspace,
)
from plane.utils.exception_logger import log_exception
from plane.utils.version_history import history_limit


logger = logging.getLogger("plane.worker")
BATCH_SIZE = 500
# How many workspaces to stream at a time when trimming to each one's own cap.
WORKSPACE_BATCH_SIZE = 200


def process_cleanup_task(
    queryset_func: Callable[[], Iterable],
    model,
    task_name: str,
):
    """
    Batch-delete expired rows for the given model from PostgreSQL.

    Args:
        queryset_func: Callable returning an iterable of primary keys to delete.
        model: Django model class.
        task_name: Name of the task for logging.
    """
    logger.info(f"Starting {task_name} cleanup task")

    total_deleted = 0
    total_batches = 0
    batch: list = []

    def flush(ids: list) -> None:
        nonlocal total_deleted, total_batches
        if not ids:
            return
        total_batches += 1
        try:
            # `all_objects` is a plain manager, so this is a hard delete — rows
            # are removed from PostgreSQL immediately rather than soft-deleted.
            delete_result = model.all_objects.filter(id__in=ids).delete()
            deleted = delete_result[0] if isinstance(delete_result, tuple) else 0
            total_deleted += deleted
        except Exception as e:
            # Log and skip a failed batch rather than aborting the whole run, so
            # a single bad batch doesn't block cleanup of the remaining rows.
            log_exception(e)

    for record_id in queryset_func():
        batch.append(record_id)
        if len(batch) >= BATCH_SIZE:
            flush(batch)
            batch = []

    # Flush the final partial batch
    flush(batch)

    logger.info(
        f"{task_name} cleanup task completed",
        extra={"total_records_deleted": total_deleted, "total_batches": total_batches},
    )


# Queryset functions for each cleanup task — each yields primary keys to delete
def process_version_cleanup_task(
    queryset_func: Callable,
    model,
    task_name: str,
):
    """Batch-delete versions past each workspace's own cap, one workspace at a time.

    The cap is a workspace setting, so a single global ``row_num > N`` window
    would be wrong for every workspace that changed it. Instead the trim runs per
    workspace with that workspace's cap, and a final pass with no workspace runs
    the instance default to catch rows of a workspace that has since been deleted
    (those have no ``ai_settings`` left to consult).
    """
    logger.info(f"Starting {task_name} cleanup task")

    processed = 0
    for workspace in iter_workspaces():
        process_cleanup_task(
            queryset_func=lambda ws=workspace: queryset_func(ws),
            model=model,
            task_name=f"{task_name} (workspace {workspace.id})",
        )
        processed += 1

    # The instance-default pass: rows whose workspace is gone (or which a
    # per-workspace pass could not see) are still trimmed to the default.
    process_cleanup_task(
        queryset_func=lambda: queryset_func(None),
        model=model,
        task_name=f"{task_name} (instance default)",
    )

    logger.info(f"{task_name} cleanup task completed", extra={"workspaces_processed": processed})


def get_api_logs_queryset():
    """Get API activity logs older than the API retention window."""
    cutoff_time = timezone.now() - timedelta(days=settings.API_ACTIVITY_LOG_RETENTION_DAYS)
    logger.info(f"API logs cutoff time: {cutoff_time}")
    return (
        APIActivityLog.all_objects.filter(created_at__lte=cutoff_time)
        .values_list("id", flat=True)
        .iterator(chunk_size=BATCH_SIZE)
    )


def get_email_logs_queryset():
    """Get email logs older than the email retention window."""
    cutoff_time = timezone.now() - timedelta(days=settings.EMAIL_LOG_RETENTION_DAYS)
    logger.info(f"Email logs cutoff time: {cutoff_time}")
    return (
        EmailNotificationLog.all_objects.filter(sent_at__lte=cutoff_time)
        .values_list("id", flat=True)
        .iterator(chunk_size=BATCH_SIZE)
    )


def get_page_versions_queryset(workspace=None):
    """Get page versions beyond the maximum allowed, per page.

    The cap is the workspace's own when one is given (see
    :mod:`plane.utils.version_history`), else the instance default.
    """
    limit = history_limit(workspace)
    subq = (
        PageVersion.all_objects.annotate(
            row_num=Window(
                expression=RowNumber(),
                partition_by=[F("page_id")],
                order_by=F("created_at").desc(),
            )
        )
        .filter(row_num__gt=limit)
        .values("id")
    )

    return (
        PageVersion.all_objects.filter(id__in=Subquery(subq))
        .values_list("id", flat=True)
        .iterator(chunk_size=BATCH_SIZE)
    )


def get_issue_description_versions_queryset(workspace=None):
    """Get issue description versions beyond the maximum allowed, per issue."""
    limit = history_limit(workspace)
    subq = (
        IssueDescriptionVersion.all_objects.annotate(
            row_num=Window(
                expression=RowNumber(),
                partition_by=[F("issue_id")],
                order_by=F("created_at").desc(),
            )
        )
        .filter(row_num__gt=limit)
        .values("id")
    )

    return (
        IssueDescriptionVersion.all_objects.filter(id__in=Subquery(subq))
        .values_list("id", flat=True)
        .iterator(chunk_size=BATCH_SIZE)
    )


def iter_workspaces():
    """Every live workspace, streamed so a large instance is a memory-safe loop."""
    return (
        Workspace.objects.filter(deleted_at__isnull=True)
        .only("id", "ai_settings")
        .order_by("id")
        .iterator(chunk_size=WORKSPACE_BATCH_SIZE)
    )


def get_webhook_logs_queryset():
    """Get webhook logs older than the webhook retention window."""
    cutoff_time = timezone.now() - timedelta(days=settings.WEBHOOK_LOG_RETENTION_DAYS)
    logger.info(f"Webhook logs cutoff time: {cutoff_time}")
    return (
        WebhookLog.all_objects.filter(created_at__lte=cutoff_time)
        .order_by("created_at")
        .values_list("id", flat=True)
        .iterator(chunk_size=BATCH_SIZE)
    )


def get_copilot_read_audit_queryset():
    """Get copilot audit *read* rows older than the read retention window.

    Only ``KIND_READ`` rows are purged — they are the high-volume look-ups the
    copilot runs on every turn. Writes, undos and redos are the change history
    and are kept indefinitely.
    """
    cutoff_time = timezone.now() - timedelta(days=settings.COPILOT_AUDIT_READ_RETENTION_DAYS)
    logger.info(f"Copilot read-audit cutoff time: {cutoff_time}")
    return (
        CopilotAuditLog.all_objects.filter(created_at__lte=cutoff_time, kind=CopilotAuditLog.KIND_READ)
        .order_by("created_at")
        .values_list("id", flat=True)
        .iterator(chunk_size=BATCH_SIZE)
    )


@shared_task
def delete_api_logs():
    """Delete old API activity logs."""
    process_cleanup_task(
        queryset_func=get_api_logs_queryset,
        model=APIActivityLog,
        task_name="API Activity Log",
    )


@shared_task
def delete_email_notification_logs():
    """Delete old email notification logs."""
    process_cleanup_task(
        queryset_func=get_email_logs_queryset,
        model=EmailNotificationLog,
        task_name="Email Notification Log",
    )


@shared_task
def delete_page_versions():
    """Delete excess page versions."""
    process_version_cleanup_task(
        queryset_func=get_page_versions_queryset,
        model=PageVersion,
        task_name="Page Version",
    )


@shared_task
def delete_issue_description_versions():
    """Delete excess issue description versions."""
    process_version_cleanup_task(
        queryset_func=get_issue_description_versions_queryset,
        model=IssueDescriptionVersion,
        task_name="Issue Description Version",
    )


@shared_task
def delete_webhook_logs():
    """Delete old webhook logs."""
    process_cleanup_task(
        queryset_func=get_webhook_logs_queryset,
        model=WebhookLog,
        task_name="Webhook Log",
    )


@shared_task
def delete_copilot_read_audit_logs():
    """Delete old copilot audit read rows; writes are kept."""
    process_cleanup_task(
        queryset_func=get_copilot_read_audit_queryset,
        model=CopilotAuditLog,
        task_name="Copilot Read Audit Log",
    )


# An unaccepted generation run is removed after this many days, with its source.
# A run the person accepted or dismissed is kept (it is the record of a decision).
TEMPLATE_GENERATION_RETENTION_DAYS = 14


def get_unaccepted_generation_queryset():
    """Unaccepted generation runs older than the retention window."""
    cutoff_time = timezone.now() - timedelta(days=TEMPLATE_GENERATION_RETENTION_DAYS)
    return (
        TemplateGeneration.all_objects.filter(resolution="", created_at__lte=cutoff_time)
        .order_by("created_at")
        .values_list("id", flat=True)
        .iterator(chunk_size=BATCH_SIZE)
    )


@shared_task
def delete_unaccepted_generations():
    """Delete generation runs nobody accepted or dismissed within the window."""
    process_cleanup_task(
        queryset_func=get_unaccepted_generation_queryset,
        model=TemplateGeneration,
        task_name="Unaccepted Template Generation",
    )
