# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Search-by-meaning: the embedding client and the per-workspace switch.

The API never loads a model itself — the local embedder lives in a glibc
sidecar. This module is a thin OpenAI-compatible client. These tests use a fake
embedder to exercise the status transitions, the remove path, and the
switch-off fallback without any network.
"""

import pytest

from plane.utils import copilot_embedding
from plane.utils.copilot_embedding import EmbeddingUnavailable


class _FakeWorkspace:
    def __init__(self, ai_settings=None):
        self.ai_settings = ai_settings or {}

    def save(self, **kwargs):
        pass


class _FakeModel:
    def __init__(self, source="local", status="ready", name="BAAI/bge-small-en-v1.5", dims=384):
        self.source = source
        self.status = status
        self.name = name
        self.dims = dims
        self.base_url = ""
        self.api_key_encrypted = ""
        self.size_on_disk = 0


@pytest.mark.unit
class TestSearchByMeaningSwitch:
    def test_defaults_off(self):
        assert copilot_embedding.search_by_meaning_enabled(_FakeWorkspace()) is False

    def test_on_when_true(self):
        ws = _FakeWorkspace({copilot_embedding.SEARCH_BY_MEANING_KEY: True})
        assert copilot_embedding.search_by_meaning_enabled(ws) is True

    def test_off_when_false(self):
        ws = _FakeWorkspace({copilot_embedding.SEARCH_BY_MEANING_KEY: False})
        assert copilot_embedding.search_by_meaning_enabled(ws) is False

    def test_non_bool_is_off(self):
        ws = _FakeWorkspace({copilot_embedding.SEARCH_BY_MEANING_KEY: "yes"})
        assert copilot_embedding.search_by_meaning_enabled(ws) is False


@pytest.mark.unit
class TestEmbed:
    def test_empty_texts_return_empty(self):
        assert copilot_embedding.embed(_FakeModel(), []) == []

    def test_missing_model_raises(self):
        with pytest.raises(EmbeddingUnavailable):
            copilot_embedding.embed(None, ["hello"])

    def test_not_ready_model_raises(self):
        with pytest.raises(EmbeddingUnavailable):
            copilot_embedding.embed(_FakeModel(status="downloading"), ["hello"])

    def test_local_embed_goes_through_the_sidecar(self, monkeypatch):
        calls = {}

        def fake_embed_remote(base_url, api_key, model, texts):
            calls["base_url"] = base_url
            calls["model"] = model
            return [[0.1, 0.2, 0.3] for _ in texts]

        monkeypatch.setattr(copilot_embedding, "_embed_remote", fake_embed_remote)
        monkeypatch.setattr(copilot_embedding, "local_embed_url", lambda: "http://plane-embed:8080")
        vectors = copilot_embedding.embed(_FakeModel(), ["a", "b"])
        assert vectors == [[0.1, 0.2, 0.3], [0.1, 0.2, 0.3]]
        assert calls["base_url"] == "http://plane-embed:8080"
        assert calls["model"] == "BAAI/bge-small-en-v1.5"

    def test_remote_embed_returns_vectors(self, monkeypatch):
        def fake_embed_remote(base_url, api_key, model, texts):
            return [[0.5] for _ in texts]

        monkeypatch.setattr(copilot_embedding, "_embed_remote", fake_embed_remote)
        model = _FakeModel(source="remote", name="text-embedding-3-small")
        vectors = copilot_embedding.embed(model, ["x"])
        assert vectors == [[0.5]]


@pytest.mark.unit
class TestRemoteTest:
    def test_requires_a_model(self):
        result = copilot_embedding.test_remote("https://example.com/v1", "", "")
        assert result["ok"] is False
        assert result["dims"] is None

    def test_reports_dims_on_success(self, monkeypatch):
        def fake_embed_remote(base_url, api_key, model, texts):
            return [[0.1, 0.2, 0.3, 0.4]]

        monkeypatch.setattr(copilot_embedding, "_embed_remote", fake_embed_remote)
        result = copilot_embedding.test_remote("https://example.com/v1", "k", "m")
        assert result == {"ok": True, "dims": 4, "error": None}

    def test_reports_error_on_failure(self, monkeypatch):
        def fake_embed_remote(base_url, api_key, model, texts):
            raise EmbeddingUnavailable("boom")

        monkeypatch.setattr(copilot_embedding, "_embed_remote", fake_embed_remote)
        result = copilot_embedding.test_remote("https://example.com/v1", "k", "m")
        assert result["ok"] is False
        assert result["error"] == "boom"


@pytest.mark.unit
class TestSidecarAdmin:
    def test_download_returns_payload(self, monkeypatch):
        def fake_request(method, path, **kwargs):
            class _Resp:
                status_code = 200

                def json(self):
                    return {"name": "m", "status": "ready", "dims": 384, "size_on_disk": 100}

            return _Resp()

        monkeypatch.setattr(copilot_embedding, "_sidecar_request", fake_request)
        payload = copilot_embedding.sidecar_download("m")
        assert payload["status"] == "ready"
        assert payload["dims"] == 384

    def test_download_raises_on_error(self, monkeypatch):
        def fake_request(method, path, **kwargs):
            class _Resp:
                status_code = 500

            return _Resp()

        monkeypatch.setattr(copilot_embedding, "_sidecar_request", fake_request)
        with pytest.raises(EmbeddingUnavailable):
            copilot_embedding.sidecar_download("m")


@pytest.mark.unit
class TestClearWorkspaceIndex:
    def test_clear_turns_switch_off(self):
        ws = _FakeWorkspace({copilot_embedding.SEARCH_BY_MEANING_KEY: True, "embedding_indexing": True})
        copilot_embedding.clear_workspace_index(ws)
        assert ws.ai_settings[copilot_embedding.SEARCH_BY_MEANING_KEY] is False
        assert "embedding_indexing" not in ws.ai_settings
