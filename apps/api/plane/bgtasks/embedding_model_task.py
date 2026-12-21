# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Download and remove embedding models in the background.

The settings screen enqueues these instead of blocking: a ~130 MB model download
(plus ONNX runtime warm-up) is far too slow for a request thread. The task asks
the local embedding sidecar (``apps/embed``) to download/remove the model, then
flips the model registry row through its lifecycle (``not_installed`` →
``downloading`` → ``ready`` / ``error``) and records the size on disk; the UI
polls the settings payload for the current status.
"""

from __future__ import annotations

import logging

from celery import shared_task
from django.db import close_old_connections

from plane.db.models import EmbeddingModel
from plane.utils import copilot_embedding
from plane.utils.exception_logger import log_exception

logger = logging.getLogger(__name__)


@shared_task(name="plane.embedding.download")
def download_embedding_model(model_name):
    """Download (or verify) a local embedding model via the sidecar."""
    _download(model_name, manage_connections=True)


def _download(model_name, *, manage_connections=True, downloader=None):
    """Download a model, optionally with an injected downloader for tests.

    ``downloader`` is a callable ``(name) -> dict`` that returns the sidecar's
    status payload; when omitted the real sidecar admin API is called.
    """
    if manage_connections:
        close_old_connections()
    try:
        _download_inner(model_name, downloader=downloader)
    finally:
        if manage_connections:
            close_old_connections()


def _download_inner(model_name, *, downloader=None):
    model_name = str(model_name or "").strip()
    if not model_name:
        return

    # One live row per name (see the model constraint).
    model, _ = EmbeddingModel.objects.get_or_create(
        name=model_name,
        defaults={"source": EmbeddingModel.SOURCE_LOCAL},
    )
    model.source = EmbeddingModel.SOURCE_LOCAL
    model.status = EmbeddingModel.STATUS_DOWNLOADING
    model.error = ""
    model.save(update_fields=["source", "status", "error", "updated_at"])

    try:
        if downloader is not None:
            # Tests inject a fake downloader returning the sidecar's payload.
            payload = downloader(model_name)
        else:
            payload = copilot_embedding.sidecar_download(model_name)

        EmbeddingModel.objects.filter(pk=model.pk).update(
            status=EmbeddingModel.STATUS_READY,
            dims=payload.get("dims") or copilot_embedding.BUNDLED_LOCAL_DIMS,
            size_on_disk=payload.get("size_on_disk") or 0,
            error="",
        )
    except Exception as exc:  # noqa: BLE001 - record the failure on the row
        log_exception(exc)
        detail = str(exc)[:400] or exc.__class__.__name__
        EmbeddingModel.objects.filter(pk=model.pk).update(status=EmbeddingModel.STATUS_ERROR, error=detail)


@shared_task(name="plane.embedding.remove")
def remove_embedding_model(model_name):
    """Delete a local embedding model via the sidecar and reset its registry row."""
    _remove(model_name, manage_connections=True)


def _remove(model_name, *, manage_connections=True, remover=None):
    if manage_connections:
        close_old_connections()
    try:
        model_name = str(model_name or "").strip()
        if remover is not None:
            remover(model_name)
        else:
            copilot_embedding.sidecar_remove(model_name)
        EmbeddingModel.objects.filter(name=model_name).update(
            status=EmbeddingModel.STATUS_NOT_INSTALLED,
            size_on_disk=0,
            error="",
        )
    finally:
        if manage_connections:
            close_old_connections()
