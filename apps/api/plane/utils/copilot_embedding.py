# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Embedding client for "search by meaning".

The API never loads a model itself: the local embedder lives in a separate
glibc sidecar (``apps/embed``) because ``onnxruntime`` has no musl wheel and the
API image is alpine. This module is a thin OpenAI-compatible client over two
endpoints:

* **Local** — the sidecar at ``PLANE_EMBED_LOCAL_URL`` (default
  ``http://plane-embed:8080``), which serves ``POST /v1/embeddings`` and the
  model-lifecycle admin API.
* **Remote** — any OpenAI-compatible ``/embeddings`` endpoint (OpenAI,
  OpenRouter, Ollama, LM Studio), configured on the ``EmbeddingModel`` row.

``embed(texts)`` is the only thing indexing and search call. It is deliberately
lazy and defensive: a missing or broken model raises ``EmbeddingUnavailable``,
which callers turn into a keyword-search fallback rather than a hard failure.
"""

from __future__ import annotations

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

# How many texts to embed per request. Kept modest so a single call cannot blow
# up a provider's request body.
REMOTE_BATCH_SIZE = 64


class EmbeddingUnavailable(Exception):
    """The configured embedding model cannot serve vectors right now."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


def local_embed_url() -> str:
    """The sidecar's base URL, from ``PLANE_EMBED_LOCAL_URL``."""
    from django.conf import settings

    return getattr(settings, "PLANE_EMBED_LOCAL_URL", "http://plane-embed:8080")


# ---------------------------------------------------------------------------
# OpenAI-compatible /embeddings client, shared by the local sidecar and any
# remote endpoint.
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
        return _embed_remote(local_embed_url(), "", model_row.name, texts)

    api_key = decrypt_data(model_row.api_key_encrypted) if model_row.api_key_encrypted else ""
    return _embed_remote(model_row.base_url, api_key, model_row.name, texts)


def test_remote(base_url: str, api_key: str, model: str) -> dict:
    """Prove an endpoint works and report its vector dimensionality.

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


# ---------------------------------------------------------------------------
# Sidecar admin API (model lifecycle). The download/remove Celery tasks call
# these instead of touching the model files directly.
# ---------------------------------------------------------------------------


def _sidecar_request(method: str, path: str, **kwargs) -> httpx.Response:
    url = f"{local_embed_url().rstrip('/')}{path}"
    try:
        return httpx.request(method, url, timeout=EMBEDDING_TIMEOUT_SECONDS, **kwargs)
    except httpx.RequestError as exc:
        raise EmbeddingUnavailable("Could not reach the local embedding service.") from exc


def sidecar_download(model_name: str) -> dict:
    """Ask the sidecar to download a model; returns its status payload."""
    response = _sidecar_request("POST", "/models/download", json={"model": model_name})
    if response.status_code >= 400:
        raise EmbeddingUnavailable(f"The embedding service returned HTTP {response.status_code}.")
    return response.json()


def sidecar_remove(model_name: str) -> dict:
    """Ask the sidecar to remove a model; returns its status payload."""
    response = _sidecar_request("POST", "/models/remove", json={"model": model_name})
    if response.status_code >= 400:
        raise EmbeddingUnavailable(f"The embedding service returned HTTP {response.status_code}.")
    return response.json()


def sidecar_status() -> dict:
    """The sidecar's model registry status (name, status, dims, size)."""
    response = _sidecar_request("GET", "/models")
    if response.status_code >= 400:
        raise EmbeddingUnavailable(f"The embedding service returned HTTP {response.status_code}.")
    return response.json()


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
