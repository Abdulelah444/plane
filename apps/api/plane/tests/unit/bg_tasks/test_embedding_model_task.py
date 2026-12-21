# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Embedding-model download/remove task.

The download task asks the local embedding sidecar to download the model, then
drives the model registry row through its lifecycle (``not_installed`` →
``downloading`` → ``ready`` / ``error``) and records the size on disk. These
tests inject a fake downloader so the status transitions are exercised without
any network.
"""

import pytest

from plane.bgtasks import embedding_model_task
from plane.db.models import EmbeddingModel
from plane.utils import copilot_embedding


@pytest.mark.unit
@pytest.mark.django_db
class TestDownloadStatusTransitions:
    def test_download_reaches_ready(self):
        def fake_download(name):
            return {"name": name, "status": "ready", "dims": 384, "size_on_disk": 100}

        embedding_model_task._download(
            copilot_embedding.BUNDLED_LOCAL_MODEL,
            manage_connections=False,
            downloader=fake_download,
        )

        model = EmbeddingModel.objects.get(name=copilot_embedding.BUNDLED_LOCAL_MODEL)
        assert model.status == EmbeddingModel.STATUS_READY
        assert model.dims == copilot_embedding.BUNDLED_LOCAL_DIMS
        assert model.size_on_disk == 100
        assert model.error == ""

    def test_download_failure_marks_error(self):
        def fake_download(name):
            raise RuntimeError("no network")

        embedding_model_task._download(
            copilot_embedding.BUNDLED_LOCAL_MODEL,
            manage_connections=False,
            downloader=fake_download,
        )

        model = EmbeddingModel.objects.get(name=copilot_embedding.BUNDLED_LOCAL_MODEL)
        assert model.status == EmbeddingModel.STATUS_ERROR
        assert "no network" in model.error

    def test_remove_resets_status(self):
        model = EmbeddingModel.objects.create(
            name=copilot_embedding.BUNDLED_LOCAL_MODEL,
            source=EmbeddingModel.SOURCE_LOCAL,
            status=EmbeddingModel.STATUS_READY,
            dims=copilot_embedding.BUNDLED_LOCAL_DIMS,
            size_on_disk=123,
        )

        embedding_model_task._remove(model.name, manage_connections=False, remover=lambda name: None)

        model.refresh_from_db()
        assert model.status == EmbeddingModel.STATUS_NOT_INSTALLED
        assert model.size_on_disk == 0
