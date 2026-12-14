# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Talking to a user's AI endpoint from the server.

Two operations, both used by the provider settings screen:

* ``discover_models`` — list the model ids the endpoint offers.
* ``test_provider`` — prove the key actually works by running a real, tiny
  completion. Listing models only proves the URL and auth header parse; some
  endpoints (and some keys) return a model list happily and then reject every
  completion.

Both run inside a streaming-friendly worker thread pool so a slow or unreachable
local endpoint cannot hold a request thread.
"""

from __future__ import annotations

import time
from typing import Any, Optional

import httpx

from plane.utils.exception_logger import log_exception

# Long enough for a cold local model to answer, short enough that the settings
# screen is not left spinning forever.
DISCOVERY_TIMEOUT_SECONDS = 10.0
COMPLETION_TIMEOUT_SECONDS = 60.0

# The cheapest possible round-trip: a one-token answer proves auth, routing,
# model name and quota without spending anything meaningful.
PROBE_PROMPT = "Reply with the single word: ok"
PROBE_MAX_TOKENS = 8


class ProviderCheckError(Exception):
    """A provider could not be reached or rejected the request."""

    def __init__(self, message: str, status_code: Optional[int] = None) -> None:
        super().__init__(message)
        self.status_code = status_code


def _headers(api_key: str) -> dict[str, str]:
    headers = {"Content-Type": "application/json"}
    # Local servers (Ollama, LM Studio) usually need no key; sending an empty
    # bearer would make some of them reject the request outright.
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    return headers


def _explain_status(response: httpx.Response) -> str:
    """Turn an HTTP failure into something a user can act on."""
    status_code = response.status_code
    if status_code in (401, 403):
        return "The API key was rejected by this endpoint."

    # Check the body before the status-specific text: a 404 is usually an
    # unknown *model*, not a wrong URL, and saying "check the base URL" would
    # send the user fixing the wrong thing. Only fall back to the generic
    # message when the body explains nothing.
    try:
        payload = response.json()
        detail = payload.get("error") if isinstance(payload, dict) else None
        if isinstance(detail, dict) and detail.get("message"):
            return str(detail["message"])
        if isinstance(detail, str):
            return detail
        if isinstance(payload, dict) and payload.get("message"):
            return str(payload["message"])
    except Exception:
        pass

    if status_code == 404:
        return "The endpoint was not found. Check the base URL — it usually ends in /v1."
    if status_code == 429:
        return "The provider is rate-limiting requests. Try again shortly."
    if status_code >= 500:
        return "The provider returned a server error. Try again shortly."
    return f"The endpoint responded with HTTP {status_code}."


def discover_models(base_url: str, api_key: str) -> dict[str, Any]:
    """List models offered by an OpenAI-compatible endpoint.

    Returns ``{"models": [...], "error": str | None}``. A failure is reported in
    the payload rather than raised so the settings form can still accept a
    hand-typed model name — not every endpoint implements ``/models``.
    """
    url = f"{base_url.rstrip('/')}/models"
    try:
        response = httpx.get(url, headers=_headers(api_key), timeout=DISCOVERY_TIMEOUT_SECONDS)
    except httpx.TimeoutException:
        return {"models": [], "error": "The endpoint did not respond in time."}
    except httpx.RequestError as e:
        log_exception(e)
        return {"models": [], "error": "Could not reach this endpoint. Check the URL and that the server is running."}

    if response.status_code >= 400:
        return {"models": [], "error": _explain_status(response)}

    try:
        payload = response.json()
    except Exception:
        return {"models": [], "error": "The endpoint did not return a JSON model list."}

    # OpenAI, OpenRouter and Ollama all use {"data": [{"id": ...}]}; some
    # servers return a bare list.
    entries = payload.get("data") if isinstance(payload, dict) else payload
    if not isinstance(entries, list):
        return {"models": [], "error": "The endpoint returned an unexpected model list format."}

    models: list[str] = []
    for entry in entries:
        if isinstance(entry, str):
            models.append(entry)
        elif isinstance(entry, dict):
            model_id = entry.get("id") or entry.get("name") or entry.get("model")
            if isinstance(model_id, str) and model_id:
                models.append(model_id)

    return {"models": sorted(set(models)), "error": None}


def test_provider(base_url: str, api_key: str, model: str) -> dict[str, Any]:
    """Run a real completion against the endpoint.

    This is the check that matters: it exercises authentication, model name,
    routing and quota in one call. Returns ``{"ok": bool, "error": str | None,
    "latency_ms": int | None, "message": str | None}``.
    """
    if not model:
        return {"ok": False, "error": "Choose a model first.", "latency_ms": None, "message": None}

    url = f"{base_url.rstrip('/')}/chat/completions"
    body = {
        "model": model,
        "messages": [{"role": "user", "content": PROBE_PROMPT}],
        "max_tokens": PROBE_MAX_TOKENS,
        # Deterministic and cheap.
        "temperature": 0,
    }

    started = time.perf_counter()
    try:
        response = httpx.post(url, headers=_headers(api_key), json=body, timeout=COMPLETION_TIMEOUT_SECONDS)
    except httpx.TimeoutException:
        return {
            "ok": False,
            "error": "The provider did not answer in time. A local model may still be loading.",
            "latency_ms": None,
            "message": None,
        }
    except httpx.RequestError as e:
        log_exception(e)
        return {
            "ok": False,
            "error": "Could not reach this endpoint. Check the URL and that the server is running.",
            "latency_ms": None,
            "message": None,
        }

    # ``response.elapsed`` raises on a non-streamed response, so measure here.
    latency_ms = int((time.perf_counter() - started) * 1000)

    if response.status_code >= 400:
        return {"ok": False, "error": _explain_status(response), "latency_ms": latency_ms, "message": None}

    try:
        payload = response.json()
        choices = payload.get("choices") or []
        message = choices[0].get("message") if choices and isinstance(choices[0], dict) else None
        content = message.get("content") if isinstance(message, dict) else None
    except Exception:
        return {
            "ok": False,
            "error": "The endpoint replied success but the body was not an OpenAI chat completion.",
            "latency_ms": latency_ms,
            "message": None,
        }

    # A success response must actually contain an assistant message. An empty
    # ``choices`` or a missing ``message`` means the endpoint is answering 200
    # without generating — which is precisely the false pass this test exists
    # to catch, so it fails rather than passes.
    if not isinstance(content, str) or not content.strip():
        return {
            "ok": False,
            "error": "The endpoint returned an empty completion. It is reachable, but did not generate any text.",
            "latency_ms": latency_ms,
            "message": None,
        }

    return {"ok": True, "error": None, "latency_ms": latency_ms, "message": content.strip()[:120]}
