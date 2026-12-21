# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Unit tests for the Copilot's best-effort OpenTelemetry tracing layer.

The tracing helpers must be zero-cost and zero-risk when nothing is configured:
with no exporter the tracer is a no-op, spans are ``None``, and every public
helper returns quietly. These tests exercise both that off-path and the
configuration parsing that picks a Langfuse or generic OTLP exporter from env.
"""

import base64

import pytest

from plane.utils import copilot_tracing as tracing


@pytest.fixture(autouse=True)
def _reset_tracing_state(monkeypatch):
    """Clear env and the module's cached tracer so each test starts fresh."""
    for key in (
        "LANGFUSE_PUBLIC_KEY",
        "LANGFUSE_SECRET_KEY",
        "LANGFUSE_HOST",
        "LANGFUSE_BASE_URL",
        "OTEL_EXPORTER_OTLP_ENDPOINT",
        "OTEL_EXPORTER_OTLP_HEADERS",
    ):
        monkeypatch.delenv(key, raising=False)
    tracing._tracer = None
    tracing._tracer_initialised = False
    yield


class TestConfiguration:
    def test_disabled_when_no_env_is_set(self):
        assert tracing.tracing_enabled() is False
        assert tracing._exporter_config() is None

    def test_langfuse_config_builds_auth_header(self, monkeypatch):
        monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-live")
        monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-live")
        monkeypatch.setenv("LANGFUSE_HOST", "http://localhost:3000")

        config = tracing._langfuse_config()
        assert config["endpoint"] == "http://localhost:3000/api/public/otel"
        expected = base64.b64encode(b"pk-live:sk-live").decode("ascii")
        assert config["headers"]["Authorization"] == f"Basic {expected}"

    def test_langfuse_defaults_to_cloud_host(self, monkeypatch):
        monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk")
        monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk")

        assert tracing._langfuse_config()["endpoint"] == "https://cloud.langfuse.com/api/public/otel"

    def test_otlp_config_parses_headers(self, monkeypatch):
        monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://collector:4318")
        monkeypatch.setenv("OTEL_EXPORTER_OTLP_HEADERS", "Authorization=Bearer tok, x-team=dev")

        config = tracing._otlp_config()
        assert config["endpoint"] == "http://collector:4318"
        assert config["headers"] == {"Authorization": "Bearer tok", "x-team": "dev"}

    def test_langfuse_wins_over_generic_otlp(self, monkeypatch):
        monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk")
        monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk")
        monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://collector:4318")

        config = tracing._exporter_config()
        assert config["endpoint"].endswith("/api/public/otel")


class TestNoOpPath:
    def test_turn_span_yields_empty_trace_id_when_disabled(self):
        with tracing.turn_span(slug="s", kind="propose", model="m", user_id=1) as trace_id:
            assert trace_id == ""
            assert tracing.current_trace_id() == ""

    def test_model_and_tool_spans_are_none_when_disabled(self):
        span = tracing.start_model_span("m", 0, 5)
        assert span is None
        assert tracing.start_tool_span("read_work_item", {"project_id": "X"}) is None
        # And finishing / recording on them is a safe no-op.
        tracing.finish_span(span, latency_ms=1.0, usage_prompt_tokens=3)
        tracing.record_error(None, ValueError("boom"))


class TestArgsSummary:
    def test_scalars_are_joined(self):
        assert tracing._args_summary({"project_id": "SCR", "identifier": "SCR-1"}) == "project_id=SCR identifier=SCR-1"

    def test_containers_are_collapsed(self):
        assert tracing._args_summary({"ids": [1, 2, 3]}) == "ids=[3 items]"
        assert tracing._args_summary({"fields": {"name": "x"}}) == "fields={1 keys}"

    def test_long_summaries_are_capped(self):
        assert len(tracing._args_summary({"note": "x" * 500})) <= 240

    def test_non_dict_is_empty(self):
        assert tracing._args_summary(None) == ""