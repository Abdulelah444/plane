# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Search-by-meaning: the embedding service and the per-workspace switch.

The embedding service is the seam between "search by meaning" and the actual
vector backend. These tests use a fake embedder to exercise the status
transitions, the remove path, and the switch-off fallback without downloading a
real model.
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

    def test_local_embed_returns_vectors(self, monkeypatch):
        def fake_embed_local(name, texts):
            return [[0.1, 0.2, 0.3] for _ in texts]

        monkeypatch.setattr(copilot_embedding, "_embed_local", fake_embed_local)
        vectors = copilot_embedding.embed(_FakeModel(), ["a", "b"])
        assert vectors == [[0.1, 0.2, 0.3], [0.1, 0.2, 0.3]]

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
class TestModelFiles:
    def test_size_of_missing_model_is_zero(self, tmp_path, monkeypatch):
        monkeypatch.setattr(copilot_embedding, "models_dir", lambda: str(tmp_path))
        assert copilot_embedding.model_size_on_disk("BAAI/nope") == 0

    def test_size_sums_files(self, tmp_path, monkeypatch):
        monkeypatch.setattr(copilot_embedding, "models_dir", lambda: str(tmp_path))
        model_dir = tmp_path / "BAAI__bge-small-en-v1.5"
        model_dir.mkdir()
        (model_dir / "model.onnx").write_bytes(b"x" * 10)
        (model_dir / "config.json").write_bytes(b"y" * 5)
        assert copilot_embedding.model_size_on_disk("BAAI/bge-small-en-v1.5") == 15

    def test_remove_deletes_files(self, tmp_path, monkeypatch):
        monkeypatch.setattr(copilot_embedding, "models_dir", lambda: str(tmp_path))
        model_dir = tmp_path / "BAAI__bge-small-en-v1.5"
        model_dir.mkdir()
        (model_dir / "model.onnx").write_bytes(b"x")
        copilot_embedding.remove_local_files("BAAI/bge-small-en-v1.5")
        assert not model_dir.exists()


@pytest.mark.unit
class TestClearWorkspaceIndex:
    def test_clear_turns_switch_off(self):
        ws = _FakeWorkspace({copilot_embedding.SEARCH_BY_MEANING_KEY: True, "embedding_indexing": True})
        copilot_embedding.clear_workspace_index(ws)
        assert ws.ai_settings[copilot_embedding.SEARCH_BY_MEANING_KEY] is False
        assert "embedding_indexing" not in ws.ai_settings
