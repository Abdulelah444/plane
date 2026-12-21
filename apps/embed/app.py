# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The local embedding sidecar.

The API image is alpine (musl), and ``onnxruntime`` ships no musl wheel, so the
local embedder runs here on glibc instead. This service exposes an
OpenAI-compatible ``POST /v1/embeddings`` endpoint plus a small model-lifecycle
admin API, and downloads models into ``PLANE_MODELS_DIR`` (default
``/plane-models``), a volume shared with the API's workers.

Internal only: it is not published to the host; the API reaches it at
``PLANE_EMBED_LOCAL_URL`` (default ``http://plane-embed:8080``).
"""

from __future__ import annotations

import os
import threading
from typing import Optional

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

# The one bundled local model. English content only, per the product decision.
BUNDLED_LOCAL_MODEL = "BAAI/bge-small-en-v1.5"
BUNDLED_LOCAL_DIMS = 384

MODELS_DIR = os.environ.get("PLANE_MODELS_DIR", "/plane-models")

app = FastAPI(title="plane-embed", version="1.0.0")

# A single model is loaded at a time; the registry tracks its lifecycle.
_lock = threading.Lock()
_model: Optional[object] = None
_model_name: Optional[str] = None
_model_status = "not_installed"  # not_installed | downloading | ready | error
_model_error = ""


def _model_dir(name: str) -> str:
    safe = name.replace("/", "__")
    return os.path.join(MODELS_DIR, safe)


def _load(name: str):
    """Load (and cache) the fastembed model for ``name``."""
    global _model, _model_name
    if _model is not None and _model_name == name:
        return _model
    from fastembed import TextEmbedding

    model = TextEmbedding(model_name=name, cache_dir=_model_dir(name))
    _model = model
    _model_name = name
    return model


def _size_on_disk(name: str) -> int:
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


class EmbedRequest(BaseModel):
    model: str
    input: list[str]


class ModelRequest(BaseModel):
    model: str


@app.get("/healthz")
def healthz():
    return {"status": "ok"}


@app.get("/models")
def list_models():
    return {
        "name": _model_name,
        "status": _model_status,
        "dims": BUNDLED_LOCAL_DIMS if _model_name else None,
        "size_on_disk": _size_on_disk(_model_name) if _model_name else 0,
        "error": _model_error,
    }


@app.post("/models/download")
def download_model(request: ModelRequest):
    global _model_status, _model_error
    name = request.model.strip()
    if not name:
        raise HTTPException(status_code=400, detail="A model is required")
    with _lock:
        _model_status = "downloading"
        _model_error = ""
        try:
            _load(name)
            _model_status = "ready"
        except Exception as exc:  # noqa: BLE001
            _model_status = "error"
            _model_error = str(exc)[:400]
            raise HTTPException(status_code=500, detail=_model_error)
    return {
        "name": name,
        "status": _model_status,
        "dims": BUNDLED_LOCAL_DIMS,
        "size_on_disk": _size_on_disk(name),
    }


@app.post("/models/remove")
def remove_model(request: ModelRequest):
    global _model, _model_name, _model_status, _model_error
    import shutil

    name = request.model.strip()
    with _lock:
        directory = _model_dir(name)
        if os.path.isdir(directory):
            shutil.rmtree(directory, ignore_errors=True)
        if _model_name == name:
            _model = None
            _model_name = None
        _model_status = "not_installed"
        _model_error = ""
    return {"name": name, "status": "not_installed", "size_on_disk": 0}


@app.post("/v1/embeddings")
def embeddings(request: EmbedRequest):
    name = request.model.strip()
    if not name:
        raise HTTPException(status_code=400, detail="A model is required")
    with _lock:
        try:
            model = _load(name)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=500, detail=f"Could not load the model: {exc}") from exc
        try:
            vectors = list(model.embed(request.input))
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=500, detail=f"The model failed: {exc}") from exc
    data = [{"index": i, "embedding": [float(v) for v in vector]} for i, vector in enumerate(vectors)]
    return {"object": "list", "data": data, "model": name}