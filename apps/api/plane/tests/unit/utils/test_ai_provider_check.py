# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Model discovery and the real-completion provider test.

The important distinction: ``/models`` only proves the URL and headers parse.
``test_provider`` is the check that proves a key can actually generate, so these
tests cover what a good answer, a bad key and an unreachable host each look like.
"""

import httpx
import pytest

from plane.utils.ai_provider_check import discover_models
from plane.utils.ai_provider_check import test_provider as run_provider_test


def _response(status_code: int, payload=None, url="http://localhost:11434/v1/x") -> httpx.Response:
    request = httpx.Request("GET", url)
    return httpx.Response(status_code, json=payload, request=request)


class _FakeClient:
    """Records the outgoing request and returns a canned response or raises."""

    def __init__(self, response=None, raises=None):
        self.response = response
        self.raises = raises
        self.calls: list[dict] = []

    def get(self, url, headers=None, timeout=None):
        self.calls.append({"url": url, "headers": headers, "timeout": timeout})
        if self.raises is not None:
            raise self.raises
        return self.response

    def post(self, url, headers=None, json=None, timeout=None):
        self.calls.append({"url": url, "headers": headers, "json": json, "timeout": timeout})
        if self.raises is not None:
            raise self.raises
        return self.response


@pytest.mark.unit
class TestDiscoverModels:
    def test_openai_shaped_list_is_read(self, monkeypatch):
        fake = _FakeClient(
            _response(200, {"data": [{"id": "gpt-4o-mini"}, {"id": "gpt-4o"}, {"id": "gpt-4o-mini"}]})
        )
        monkeypatch.setattr("plane.utils.ai_provider_check.httpx.get", fake.get)
        monkeypatch.setattr("plane.utils.ai_provider_check.httpx.post", fake.post)

        result = discover_models("https://api.openai.com/v1", "sk-test")

        assert result["error"] is None
        # Sorted and de-duplicated.
        assert result["models"] == ["gpt-4o", "gpt-4o-mini"]

    def test_bare_list_is_read(self, monkeypatch):
        fake = _FakeClient(_response(200, [{"id": "llama3.1:8b"}, {"name": "qwen2.5:14b"}]))
        monkeypatch.setattr("plane.utils.ai_provider_check.httpx.get", fake.get)
        monkeypatch.setattr("plane.utils.ai_provider_check.httpx.post", fake.post)

        result = discover_models("http://localhost:11434/v1", "x")

        assert result["models"] == ["llama3.1:8b", "qwen2.5:14b"]

    def test_string_entries_are_accepted(self, monkeypatch):
        fake = _FakeClient(_response(200, ["a", "b"]))
        monkeypatch.setattr("plane.utils.ai_provider_check.httpx.get", fake.get)
        monkeypatch.setattr("plane.utils.ai_provider_check.httpx.post", fake.post)

        assert discover_models("http://x/v1", "k")["models"] == ["a", "b"]

    def test_404_without_a_body_explanation_points_at_the_url(self, monkeypatch):
        fake = _FakeClient(_response(404, {}))
        monkeypatch.setattr("plane.utils.ai_provider_check.httpx.get", fake.get)
        monkeypatch.setattr("plane.utils.ai_provider_check.httpx.post", fake.post)

        result = discover_models("https://example.com/api", "k")

        assert "base URL" in result["error"]

    def test_trailing_slash_is_not_doubled(self, monkeypatch):
        fake = _FakeClient(_response(200, {"data": []}))
        monkeypatch.setattr("plane.utils.ai_provider_check.httpx.get", fake.get)
        monkeypatch.setattr("plane.utils.ai_provider_check.httpx.post", fake.post)

        discover_models("https://openrouter.ai/api/v1/", "sk-test")

        assert fake.calls[0]["url"] == "https://openrouter.ai/api/v1/models"

    def test_bad_key_is_reported_in_plain_words(self, monkeypatch):
        fake = _FakeClient(_response(401, {"error": "invalid"}))
        monkeypatch.setattr("plane.utils.ai_provider_check.httpx.get", fake.get)
        monkeypatch.setattr("plane.utils.ai_provider_check.httpx.post", fake.post)

        result = discover_models("https://api.openai.com/v1", "sk-bad")

        assert result["models"] == []
        assert "API key was rejected" in result["error"]

    def test_unreachable_host_is_reported(self, monkeypatch):
        fake = _FakeClient(raises=httpx.ConnectError("refused"))
        monkeypatch.setattr("plane.utils.ai_provider_check.httpx.get", fake.get)
        monkeypatch.setattr("plane.utils.ai_provider_check.httpx.post", fake.post)

        result = discover_models("http://localhost:9/v1", "k")

        assert result["models"] == []
        assert "Could not reach this endpoint" in result["error"]

    def test_timeout_is_reported(self, monkeypatch):
        fake = _FakeClient(raises=httpx.TimeoutException("slow"))
        monkeypatch.setattr("plane.utils.ai_provider_check.httpx.get", fake.get)
        monkeypatch.setattr("plane.utils.ai_provider_check.httpx.post", fake.post)

        assert "did not respond in time" in discover_models("http://x/v1", "k")["error"]

    def test_empty_key_sends_no_authorization_header(self, monkeypatch):
        """Local servers often reject an empty bearer token."""
        fake = _FakeClient(_response(200, {"data": []}))
        monkeypatch.setattr("plane.utils.ai_provider_check.httpx.get", fake.get)
        monkeypatch.setattr("plane.utils.ai_provider_check.httpx.post", fake.post)

        discover_models("http://localhost:11434/v1", "")

        assert "Authorization" not in fake.calls[0]["headers"]


@pytest.mark.unit
class TestTestProvider:
    def test_successful_completion_is_ok(self, monkeypatch):
        fake = _FakeClient(
            _response(200, {"choices": [{"message": {"role": "assistant", "content": "ok"}}]})
        )
        monkeypatch.setattr("plane.utils.ai_provider_check.httpx.get", fake.get)
        monkeypatch.setattr("plane.utils.ai_provider_check.httpx.post", fake.post)

        result = run_provider_test("https://api.openai.com/v1", "sk-test", "gpt-4o-mini")

        assert result["ok"] is True
        assert result["error"] is None
        assert result["message"] == "ok"

    def test_it_posts_a_real_chat_completion(self, monkeypatch):
        fake = _FakeClient(_response(200, {"choices": [{"message": {"content": "ok"}}]}))
        monkeypatch.setattr("plane.utils.ai_provider_check.httpx.get", fake.get)
        monkeypatch.setattr("plane.utils.ai_provider_check.httpx.post", fake.post)

        run_provider_test("https://api.openai.com/v1/", "sk-test", "gpt-4o-mini")

        call = fake.calls[0]
        assert call["url"] == "https://api.openai.com/v1/chat/completions"
        assert call["json"]["model"] == "gpt-4o-mini"
        assert call["json"]["messages"][0]["role"] == "user"
        # Kept tiny so the test costs effectively nothing.
        assert call["json"]["max_tokens"] <= 16
        assert call["headers"]["Authorization"] == "Bearer sk-test"

    def test_rejected_key_fails_the_test(self, monkeypatch):
        fake = _FakeClient(_response(401, {"error": {"message": "Incorrect API key provided"}}))
        monkeypatch.setattr("plane.utils.ai_provider_check.httpx.get", fake.get)
        monkeypatch.setattr("plane.utils.ai_provider_check.httpx.post", fake.post)

        result = run_provider_test("https://api.openai.com/v1", "sk-bad", "gpt-4o-mini")

        assert result["ok"] is False
        assert "API key was rejected" in result["error"]

    def test_models_work_but_completion_fails(self, monkeypatch):
        """The case the old probe missed: listing models proves nothing."""
        discovery = _FakeClient(_response(200, {"data": [{"id": "gpt-4o"}]}))
        monkeypatch.setattr("plane.utils.ai_provider_check.httpx", discovery)
        assert discover_models("https://api.openai.com/v1", "sk-test")["error"] is None

        completion = _FakeClient(_response(403, {"error": {"message": "insufficient_quota"}}))
        monkeypatch.setattr("plane.utils.ai_provider_check.httpx", completion)
        result = run_provider_test("https://api.openai.com/v1", "sk-test", "gpt-4o")

        assert result["ok"] is False

    def test_unknown_model_is_reported_from_the_body(self, monkeypatch):
        fake = _FakeClient(
            _response(404, {"error": {"message": "The model `nope` does not exist"}})
        )
        monkeypatch.setattr("plane.utils.ai_provider_check.httpx.get", fake.get)
        monkeypatch.setattr("plane.utils.ai_provider_check.httpx.post", fake.post)

        result = run_provider_test("https://api.openai.com/v1", "sk-test", "nope")

        assert result["ok"] is False
        assert "does not exist" in result["error"]

    def test_missing_model_is_rejected_before_any_request(self, monkeypatch):
        fake = _FakeClient(_response(200, {}))
        monkeypatch.setattr("plane.utils.ai_provider_check.httpx.get", fake.get)
        monkeypatch.setattr("plane.utils.ai_provider_check.httpx.post", fake.post)

        result = run_provider_test("https://api.openai.com/v1", "sk-test", "")

        assert result["ok"] is False
        assert fake.calls == []

    def test_unreachable_host_does_not_raise(self, monkeypatch):
        fake = _FakeClient(raises=httpx.ConnectError("refused"))
        monkeypatch.setattr("plane.utils.ai_provider_check.httpx.get", fake.get)
        monkeypatch.setattr("plane.utils.ai_provider_check.httpx.post", fake.post)

        result = run_provider_test("http://localhost:9/v1", "k", "m")

        assert result["ok"] is False
        assert "Could not reach this endpoint" in result["error"]

    def test_non_completion_body_is_not_reported_as_working(self, monkeypatch):
        fake = _FakeClient(_response(200, {"unexpected": True}))
        monkeypatch.setattr("plane.utils.ai_provider_check.httpx.get", fake.get)
        monkeypatch.setattr("plane.utils.ai_provider_check.httpx.post", fake.post)

        result = run_provider_test("https://example.com/v1", "k", "m")

        assert result["ok"] is False
        # A body with no completion is an empty completion, not a success.
        assert "empty completion" in result["error"]

    @pytest.mark.parametrize(
        "payload",
        [
            # No choices at all.
            {"choices": []},
            # A choice without a message.
            {"choices": [{"finish_reason": "stop"}]},
            # A message with null content.
            {"choices": [{"message": {"role": "assistant", "content": None}}]},
            # Whitespace is not a real answer.
            {"choices": [{"message": {"role": "assistant", "content": "   "}}]},
        ],
    )
    def test_200_without_generated_text_fails(self, monkeypatch, payload):
        """A reachable endpoint that generates nothing must not pass the test."""
        fake = _FakeClient(_response(200, payload))
        monkeypatch.setattr("plane.utils.ai_provider_check.httpx.get", fake.get)
        monkeypatch.setattr("plane.utils.ai_provider_check.httpx.post", fake.post)

        result = run_provider_test("https://example.com/v1", "k", "m")

        assert result["ok"] is False
        assert "empty completion" in result["error"]
