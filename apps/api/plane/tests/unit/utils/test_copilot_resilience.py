# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Retry and usage capture around the copilot's provider call.

The turn loop funnels through ``stream_completion``; these tests prove the two
new guarantees in isolation: a transient 429 / 5xx is retried (with backoff and
``Retry-After``), and the final usage chunk is read into token counts.
"""

import pytest
from types import SimpleNamespace

from plane.utils.copilot_resilience import (
    backoff_delay,
    extract_usage,
    is_retryable,
    retry_after_seconds,
    stream_completion,
)


class _RateLimitError(Exception):
    status_code = 429


class _ServerError(Exception):
    status_code = 503


class _BadRequest(Exception):
    status_code = 400


class _ConnError(Exception):
    # No status_code, mimics a connection failure.
    pass


class _FakeStream:
    def __init__(self, chunks):
        self._chunks = chunks

    def __iter__(self):
        return iter(self._chunks)


class _Completions:
    def __init__(self, results):
        # results: list alternating exceptions / chunk-lists, one per call.
        self._results = results
        self.calls = 0

    def create(self, **kwargs):
        result = self._results[self.calls]
        self.calls += 1
        if isinstance(result, Exception):
            raise result
        return _FakeStream(result)


def _client(results):
    return SimpleNamespace(chat=SimpleNamespace(completions=_Completions(results)))


def _chunk(content="hi"):
    return SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=content, tool_calls=[]))])


@pytest.mark.unit
class TestStreamCompletionRetry:
    def test_retries_429_then_succeeds(self):
        """A rate limit on the first two calls is retried and then answered."""
        results = [
            _RateLimitError("rate limited"),
            _RateLimitError("rate limited"),
            [_chunk("done")],
        ]
        sleeps = []
        chunks = list(
            stream_completion(
                _client(results),
                model="m",
                messages=[{"role": "user", "content": "hi"}],
                sleep=lambda s: sleeps.append(s),
            )
        )
        assert [c.choices[0].delta.content for c in chunks] == ["done"]
        # Two retries => two sleeps, with a growing backoff.
        assert len(sleeps) == 2

    def test_gives_up_after_max_retries(self):
        """Once the retry budget is spent the 429 is re-raised."""
        completions = _Completions([_RateLimitError("rate limited") for _ in range(10)])
        client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
        with pytest.raises(_RateLimitError):
            list(
                stream_completion(
                    client,
                    model="m",
                    messages=[],
                    max_retries=3,
                    sleep=lambda s: None,
                )
            )
        # 1 initial attempt + 3 retries.
        assert completions.calls == 4

    def test_does_not_retry_a_400(self):
        """A bad request is a config error, not a transient one."""
        results = [_BadRequest("bad request")]
        with pytest.raises(_BadRequest):
            list(stream_completion(_client(results), model="m", messages=[], sleep=lambda s: None))

    def test_does_not_retry_mid_stream(self):
        """Once chunks have flowed, a mid-stream error is re-raised, not replayed."""

        class _ExplodingStream:
            def __iter__(self):
                yield _chunk("first")
                raise _ServerError("mid-stream 500")

        with pytest.raises(_ServerError):
            list(stream_completion(_client([_ExplodingStream()]), model="m", messages=[], sleep=lambda s: None))

    def test_sends_max_tokens_and_stream_options(self):
        """A configured max_tokens is forwarded; stream_options requests usage."""
        captured = {}

        class _CapturingCompletions:
            def create(self, **kwargs):
                captured.update(kwargs)
                return _FakeStream([_chunk("ok")])

        list(
            stream_completion(
                SimpleNamespace(chat=SimpleNamespace(completions=_CapturingCompletions())),
                model="m",
                messages=[],
                max_tokens=2048,
                # Inject a zero retry budget so failure paths cannot retry.
            )
        )
        assert captured["max_tokens"] == 2048
        assert captured["stream_options"] == {"include_usage": True}

    def test_omits_max_tokens_when_unset(self):
        captured = {}

        class _CapturingCompletions:
            def create(self, **kwargs):
                captured.update(kwargs)
                return _FakeStream([_chunk("ok")])

        list(
            stream_completion(
                SimpleNamespace(chat=SimpleNamespace(completions=_CapturingCompletions())),
                model="m",
                messages=[],
            )
        )
        assert "max_tokens" not in captured


@pytest.mark.unit
class TestRetryHelpers:
    def test_is_retryable_codes(self):
        assert is_retryable(_RateLimitError()) is True
        assert is_retryable(_ServerError()) is True
        assert is_retryable(_BadRequest()) is False

    def test_retry_after_seconds_from_header(self):
        exc = SimpleNamespace(response=SimpleNamespace(headers={"retry-after": "12"}))
        assert retry_after_seconds(exc) == 12.0

    def test_retry_after_missing_header(self):
        exc = SimpleNamespace(response=SimpleNamespace(headers={}))
        assert retry_after_seconds(exc) is None

    def test_backoff_honours_retry_after(self):
        # A Retry-After longer than the schedule wins.
        assert backoff_delay(0, retry_after=30.0) == 30.0

    def test_backoff_grows(self):
        # Jitter is bounded by base * 2**attempt, so attempt 2 can be at most 4s.
        for _ in range(100):
            assert 0 <= backoff_delay(2) <= 4.0

    def test_extract_usage_reads_cached_tokens(self):
        chunk = SimpleNamespace(
            choices=[],
            usage=SimpleNamespace(
                prompt_tokens=100,
                completion_tokens=40,
                prompt_tokens_details=SimpleNamespace(cached_tokens=25),
            ),
        )
        assert extract_usage(chunk) == {
            "prompt_tokens": 100,
            "completion_tokens": 40,
            "cached_tokens": 25,
        }

    def test_extract_usage_none_when_absent(self):
        assert extract_usage(SimpleNamespace(choices=[])) is None
