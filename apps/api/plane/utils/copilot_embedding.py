# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Embedding service for "search by meaning".

Two backends behind one interface:

* **Local** — ``BAAI/bge-small-en-v1.5`` via ``fastembed`` (ONNX, CPU, no
  torch, ~130 MB, 384 dims). The model is downloaded into a persistent volume
  by a Celery task and loaded lazily in the worker only.
* **Remote** — any OpenAI-compatible ``/embeddings`` endpoint (OpenAI,
  OpenRouter, Ollama, LM Studio). The endpoint is configured on the
  ``EmbeddingModel`` row; the test button proves it and records the vector
  dimensionality.

``embed(texts)`` is the only thing indexing and search call. It is deliberately
lazy and defensive: a missing or broken model raises ``EmbeddingUnavailable``,
which callers turn into a keyword-search fallback rather than a hard failure.
"""

from __future__ import annotations

import os
from typing import Optional

import httpx

from plane.license.utils.encryption import decrypt_data

# The one bundled local model. English content only, per the product decision;
# other languages use a remote endpoint, and a multilingual local model can be
# added later behind the same registry.
BUNDLED_LOCAL_MODEL = "BAAI/bge-small-en-v1.5"
BUNDLED_LOCAL_DIMS = 384

# A remote endpoint must answer within this long; a cold local model may take a
# while to load, but the settings screen should not spin forever.
EMBEDDING_TIMEOUT_SECONDS = 30.0

# How many texts to embed per remote request. Kept modest so a single call
# cannot blow up a provider's request body.
REMOTE_BATCH_SIZE = 64


class EmbeddingUnavailable(Exception):
    """The configured embedding model cannot serve vectors right now."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


def models_dir() -> str:
    """The directory local models are downloaded into.

    Defaults to ``/plane-models`` (mounted as a persistent volume in the
    docker-compose files); overridable via ``EMBEDDING_MODELS_DIR`` for tests
    and non-Docker installs.
    """
    from django.conf import settings

    return getattr(settings, "EMBEDDING_MODELS_DIR", "/plane-models")


def _model_dir(name: str) -> str:
    # fastembed expects a cache dir; give each model its own subdirectory so a
    # remove can delete exactly one model's files.
    safe = name.replace("/", "__")
    return os.path.join(models_dir(), safe)


# ---------------------------------------------------------------------------
# Local backend (fastembed). Imported lazily so the API process never pays the
# ONNX import cost; only the worker loads it.
# ---------------------------------------------------------------------------

_local_model = None
_local_model_name: Optional[str] = None


def _load_local(name: str):
    """Load (and cache) the local fastembed model for ``name``."""
    global _local_model, _local_model_name
    if _local_model is not None and _local_model_name == name:
        return _local_model
    try:
        from fastembed import TextEmbedding
    except ImportError as exc:  # pragma: no cover - depends on the install
        raise EmbeddingUnavailable("The local embedding runtime (fastembed) is not installed.") from exc

    try:
        model = TextEmbedding(model_name=name, cache_dir=_model_dir(name))
    except Exception as exc:
        raise EmbeddingUnavailable(f"Could not load the local embedding model {name}: {exc}") from exc
    _local_model = model
    _local_model_name = name
    return model


def _embed_local(name: str, texts: list[str]) -> list[list[float]]:
    model = _load_local(name)
    try:
        vectors = list(model.embed(texts))
    except Exception as exc:
        raise EmbeddingUnavailable(f"The local embedding model failed: {exc}") from exc
    return [[float(v) for v in vector] for vector in vectors]


# ---------------------------------------------------------------------------
# Remote backend (OpenAI-compatible /embeddings).
# ---------------------------------------------------------------------------


def _embed_remote(base_url: str, api_key: str, model: str, texts: list[str]) -> list[list[float]]:
    url = f"{base_url.rstrip('/')}/embeddings"
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    vectors: list[list[float]] = []
    for start in range(0, len(texts), REMOTE_BATCH_SIZE):
        batch = texts[start : start + REMOTE_BATCH_SIZE]
        body = {"model": model, "input": batch}
        try:
            response = httpx.post(url, headers=headers, json=body, timeout=EMBEDDING_TIMEOUT_SECONDS)
        except httpx.TimeoutException as exc:
            raise EmbeddingUnavailable("The embedding endpoint did not respond in time.") from exc
        except httpx.RequestError as exc:
            raise EmbeddingUnavailable("Could not reach the embedding endpoint.") from exc
        if response.status_code >= 400:
            raise EmbeddingUnavailable(f"The embedding endpoint returned HTTP {response.status_code}.")
        try:
            payload = response.json()
            data = payload.get("data") or []
            # OpenAI returns data sorted by index; sort defensively so a
            # misbehaving endpoint cannot scramble the vectors.
            data = sorted(data, key=lambda entry: entry.get("index", 0))
            vectors.extend([[float(v) for v in entry["embedding"]] for entry in data])
        except Exception as exc:
            raise EmbeddingUnavailable("The embedding endpoint returned an unexpected body.") from exc
    return vectors


# ---------------------------------------------------------------------------
# The public interface.
# ---------------------------------------------------------------------------


def embed(model_row, texts: list[str]) -> list[list[float]]:
    """Embed ``texts`` with the model described by ``model_row``.

    ``model_row`` is an ``EmbeddingModel`` instance (or any object with the
    same fields). Raises ``EmbeddingUnavailable`` when the model is not ready
    or fails; callers fall back to keyword search.
    """
    texts = [t for t in texts if t is not None]
    if not texts:
        return []
    if model_row is None:
        raise EmbeddingUnavailable("No embedding model is configured.")
    if getattr(model_row, "status", None) != "ready":
        raise EmbeddingUnavailable("The embedding model is not ready.")

    if model_row.source == "local":
        return _embed_local(model_row.name, texts)

    api_key = decrypt_data(model_row.api_key_encrypted) if model_row.api_key_encrypted else ""
    return _embed_remote(model_row.base_url, api_key, model_row.name, texts)


def test_remote(base_url: str, api_key: str, model: str) -> dict:
    """Prove a remote endpoint works and report its vector dimensionality.

    Returns ``{"ok": bool, "dims": int | None, "error": str | None}``. This is
    the settings screen's "test" button: it embeds one short string and reads
    the length of the returned vector, which is what the index needs to know.
    """
    if not model:
        return {"ok": False, "dims": None, "error": "Choose a model first."}
    try:
        vectors = _embed_remote(base_url, api_key, model, ["test"])
    except EmbeddingUnavailable as exc:
        return {"ok": False, "dims": None, "error": exc.message}
    dims = len(vectors[0]) if vectors else None
    return {"ok": True, "dims": dims, "error": None}


def model_size_on_disk(name: str) -> int:
    """Total bytes under a local model's directory, or 0 if absent."""
    directory = _model_dir(name)
    if not os.path.isdir(directory):
        return 0
    total = 0
    for root, _dirs, files in os.walk(directory):
        for filename in files:
            try:
                total += os.path.getsize(os.path.join(root, filename))
            except OSError:
                continue
    return total


def remove_local_files(name: str) -> None:
    """Delete a local model's files from disk (best-effort)."""
    import shutil

    directory = _model_dir(name)
    if os.path.isdir(directory):
        shutil.rmtree(directory, ignore_errors=True)


# ---------------------------------------------------------------------------
# Per-workspace switch.
# ---------------------------------------------------------------------------


SEARCH_BY_MEANING_KEY = "search_by_meaning"


def search_by_meaning_enabled(workspace) -> bool:
    """Whether "search by meaning" is switched on for this workspace.

    The switch lives in ``Workspace.ai_settings``; models are shared across the
    instance. Defaults to off (absent key), so an untouched workspace keeps the
    keyword/full-text search it always had.
    """
    settings = getattr(workspace, "ai_settings", None) or {}
    return settings.get(SEARCH_BY_MEANING_KEY) is True


def workspace_embedding_info(workspace) -> dict:
    """The search-by-meaning section of the workspace AI settings payload.

    Reports the per-workspace switch plus the shared model registry status, so
    the settings screen can render On/Off, model source, status and index stats
    from one payload.
    """
    from plane.db.models import EmbeddingModel

    model = EmbeddingModel.objects.first()
    settings = getattr(workspace, "ai_settings", None) or {}
    return {
        "enabled": search_by_meaning_enabled(workspace),
        "model": {
            "name": model.name if model else None,
            "source": model.source if model else None,
            "status": model.status if model else EmbeddingModel.STATUS_NOT_INSTALLED,
            "dims": model.dims if model else None,
            "size_on_disk": model.size_on_disk if model else 0,
        },
        # Reserved for card 29 (pgvector): the number of indexed items per
        # workspace. Present now so the settings payload shape is stable; always
        # zero until indexing lands.
        "indexed_items": 0,
        "indexing": bool(settings.get("embedding_indexing", False)),
    }


def clear_workspace_index(workspace) -> None:
    """Drop all stored embeddings for a workspace.

    Card 29 (pgvector) wires this to the real vector store. Until then it only
    flips the switch off, so "Remove" turns the feature off and leaves the
    (not-yet-existing) index empty, exactly as the fallback path expects.
    """
    settings = dict(getattr(workspace, "ai_settings", None) or {})
    settings[SEARCH_BY_MEANING_KEY] = False
    settings.pop("embedding_indexing", None)
    workspace.ai_settings = settings
    workspace.save(update_fields=["ai_settings", "updated_at"])
