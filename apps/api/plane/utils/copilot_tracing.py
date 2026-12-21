# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Best-effort OpenTelemetry tracing for the Copilot, off unless configured.

One trace covers a whole assistant turn; a span covers each model call and each
tool call, carrying latency, token usage, a compact summary of the tool's
arguments and any error. Traces are exported through OTLP to either:

* **Langfuse** (self-hostable) — set ``LANGFUSE_PUBLIC_KEY`` and
  ``LANGFUSE_SECRET_KEY`` (and optionally ``LANGFUSE_HOST`` for a self-hosted
  instance, defaulting to ``https://cloud.langfuse.com``). The exporter points at
  Langfuse's OTLP ingestion endpoint and authenticates with the public/secret
  key pair, so the traces land in Langfuse's tracing UI without the Langfuse
  SDK.
* **Any OTLP endpoint** — set ``OTEL_EXPORTER_OTLP_ENDPOINT`` (and optionally
  ``OTEL_EXPORTER_OTLP_HEADERS`` as a comma-separated ``k=v`` list).

When neither is configured every helper here is a no-op and the Copilot never
pays a tracing cost. Tracing is deliberately best-effort: a misconfigured
exporter is caught and ignored, because telemetry must never break a turn.
"""

from __future__ import annotations

import base64
import os
from contextlib import contextmanager
from typing import Iterator, Optional

_TURN_SPAN_NAME = "copilot.turn"
_MODEL_SPAN_NAME = "copilot.model_call"
_TOOL_SPAN_NAME = "copilot.tool_call"

# ---------------------------------------------------------------------------
# Configuration (read once per process; these are cheap dict lookups).
# ---------------------------------------------------------------------------


def _langfuse_config() -> Optional[dict]:
    """Langfuse OTLP export settings, or ``None`` when the keys are absent.

    Langfuse exposes OTLP over HTTP at ``{host}/api/public/otel`` and
    authenticates with HTTP Basic auth: public key as username, secret key as
    password. ``LANGFUSE_HOST`` selects the instance (cloud by default).
    """
    public_key = os.environ.get("LANGFUSE_PUBLIC_KEY")
    secret_key = os.environ.get("LANGFUSE_SECRET_KEY")
    if not public_key or not secret_key:
        return None
    host = (os.environ.get("LANGFUSE_HOST") or os.environ.get("LANGFUSE_BASE_URL") or "https://cloud.langfuse.com").rstrip("/")
    token = base64.b64encode(f"{public_key}:{secret_key}".encode("utf-8")).decode("ascii")
    return {
        "endpoint": f"{host}/api/public/otel",
        "headers": {"Authorization": f"Basic {token}"},
    }


def _otlp_config() -> Optional[dict]:
    """Generic OTLP export settings, or ``None`` when no endpoint is set."""
    endpoint = os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT")
    if not endpoint:
        return None
    headers = {}
    raw_headers = os.environ.get("OTEL_EXPORTER_OTLP_HEADERS", "")
    for pair in raw_headers.split(","):
        pair = pair.strip()
        if "=" in pair:
            key, _, value = pair.partition("=")
            headers[key.strip()] = value.strip()
    return {"endpoint": endpoint.rstrip("/"), "headers": headers or None}


def _exporter_config() -> Optional[dict]:
    """The first configured exporter, Langfuse first, then generic OTLP."""
    return _langfuse_config() or _otlp_config()


# ---------------------------------------------------------------------------
# Lazy tracer: built once, only when an exporter is configured.
# ---------------------------------------------------------------------------

_tracer_provider = None
_tracer = None
_tracer_initialised = False


def _ensure_tracer():
    """Return the process tracer (a real one, or the default no-op tracer).

    The provider is built once and cached. A failure to build the exporter is
    swallowed: tracing is never worth failing a turn over.
    """
    global _tracer, _tracer_initialised
    if _tracer_initialised:
        return _tracer
    _tracer_initialised = True
    from opentelemetry import trace

    config = _exporter_config()
    if config is None:
        _tracer = trace.get_tracer("plane.copilot")  # no-op without a provider
        return _tracer
    try:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor

        exporter = OTLPSpanExporter(
            endpoint=config["endpoint"],
            headers=config["headers"] or None,
        )
        provider = TracerProvider(
            resource=Resource.create({"service.name": "plane-api", "service.namespace": "copilot"})
        )
        provider.add_span_processor(BatchSpanProcessor(exporter))
        _tracer = provider.get_tracer("plane.copilot")
    except Exception:  # noqa: BLE001 - misconfigured telemetry must not break turns
        _tracer = trace.get_tracer("plane.copilot")
    return _tracer


# ---------------------------------------------------------------------------
# Helpers. Every one returns quietly when tracing is disabled.
# ---------------------------------------------------------------------------


def tracing_enabled() -> bool:
    """Whether an exporter is configured (used by diagnostics, not hot paths)."""
    return _exporter_config() is not None


def _span_kind_client():
    try:
        from opentelemetry.trace import SpanKind

        return SpanKind.CLIENT
    except Exception:  # pragma: no cover - the import is a hard dependency here
        return None


@contextmanager
def turn_span(
    *,
    slug: str,
    kind: str,
    model: str,
    user_id,
) -> Iterator[str]:
    """Start (or no-op) a turn-level span; yields the W3C trace id.

    The trace id is a 32-character hex string (or ``""`` when tracing is off),
    stored on the ``done`` event and persisted onto the turn and its message so
    the transcript links back to the trace in Langfuse.
    """
    tracer = _ensure_tracer()
    span_kind = _span_kind_client()
    attributes = {
        "copilot.workspace_slug": str(slug or ""),
        "copilot.turn.kind": str(kind or ""),
        "copilot.model.name": str(model or ""),
        "copilot.user.id": str(user_id or ""),
    }
    with tracer.start_as_current_span(_TURN_SPAN_NAME, kind=span_kind, attributes=attributes) as span:
        yield _format_trace_id(span.get_span_context().trace_id)


def current_trace_id() -> str:
    """The active trace id (32-hex), or ``""`` when no span is active.

    Called inside ``run_loop`` while the turn span's context is active (it is,
    across the ``yield from``, because OpenTelemetry threads context through
    ``contextvars``).
    """
    try:
        from opentelemetry import trace

        context = trace.get_current_span().get_span_context()
        if context.is_valid:
            return _format_trace_id(context.trace_id)
    except Exception:  # noqa: BLE001
        return ""
    return ""


def _format_trace_id(trace_id: int) -> str:
    if not trace_id:
        return ""
    return f"{trace_id:032x}"


def start_model_span(model: str, round_index: int, tool_count: int):
    """Begin a model-call span (or ``None`` when tracing is off)."""
    return _start_span(
        _MODEL_SPAN_NAME,
        attributes={
            "copilot.model.name": str(model or ""),
            "copilot.round": round_index,
            "copilot.tools_offered": tool_count,
        },
    )


def start_tool_span(tool: str, arguments) -> Optional[object]:
    """Begin a tool-call span (or ``None``), carrying a compact args summary."""
    return _start_span(
        _TOOL_SPAN_NAME,
        attributes={
            "copilot.tool.name": str(tool or ""),
            "copilot.tool.arguments": _args_summary(arguments),
        },
    )


def _start_span(name: str, *, attributes: dict) -> Optional[object]:
    tracer = _ensure_tracer()
    try:
        span = tracer.start_span(name, kind=_span_kind_client(), attributes=attributes)
        # A no-op tracer returns a NonRecordingSpan whose context is invalid;
        # treat that exactly like tracing-off (``None``) so callers can skip it.
        if not span.get_span_context().is_valid:
            return None
        return span
    except Exception:  # noqa: BLE001
        return None


def record_error(span, exc: BaseException) -> None:
    """Record an exception on a span; no-op on ``None``."""
    if span is None:
        return
    try:
        from opentelemetry.trace import Status, StatusCode

        span.record_exception(exc)
        span.set_status(Status(StatusCode.ERROR))
    except Exception:  # noqa: BLE001
        pass


def finish_span(span, *, latency_ms: Optional[float] = None, **attributes) -> None:
    """Set final attributes and end the span; no-op on ``None``."""
    if span is None:
        return
    try:
        if latency_ms is not None:
            span.set_attribute("copilot.latency_ms", round(latency_ms, 3))
        for key, value in attributes.items():
            if value is not None:
                span.set_attribute(f"copilot.{key}", value)
        span.end()
    except Exception:  # noqa: BLE001
        pass


def _args_summary(arguments, *, limit: int = 240) -> str:
    """A compact, deterministic summary of a tool call's arguments.

    Key/value pairs joined without JSON (so the summary stays short) and capped,
    because a full ``<tool_result>`` payload has no place in a span attribute.
    """
    if not isinstance(arguments, dict):
        return ""
    parts = []
    for key, value in arguments.items():
        if value is None:
            text = ""
        elif isinstance(value, (str, int, float, bool)):
            text = str(value)
        elif isinstance(value, (list, tuple)):
            text = f"[{len(value)} items]"
        elif isinstance(value, dict):
            text = f"{{{len(value)} keys}}"
        else:
            text = str(value)
        parts.append(f"{key}={text}")
    summary = " ".join(parts)
    if len(summary) > limit:
        return summary[: limit - 1] + "…"
    return summary