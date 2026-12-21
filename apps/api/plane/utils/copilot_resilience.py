# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Predictable cost and resilience for the Copilot's provider calls.

Two concerns that used to be missing around the single ``client.chat.completions
.create`` call in the turn loop:

* **Retry** — a transient 429 / 5xx / connection error was surfaced straight to
  the user as a failed turn. ``stream_completion`` retries with exponential
  backoff plus jitter, honouring a ``Retry-After`` header when the provider
  sends one, and stops after a small number of attempts.
* **Usage capture** — the provider reports token counts (prompt / completion /
  cached) only when ``stream_options.include_usage`` is set, and only on the
  final chunk of a stream. ``extract_usage`` reads that chunk so the turn loop
  can record what a run actually cost, which is the denominator for daily token
  budgets and the data behind the usage screen.
"""

from __future__ import annotations

import random
import time
from datetime import datetime
from email.utils import parsedate_to_datetime
from typing import Optional

# The OpenAI client raises these around the create() call; they all mean "try
# again later" rather than "your request is wrong".
_RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})

# From ``openai``: 429 is ``RateLimitError``, connection failures are
# ``APIConnectionError`` (which ``APITimeoutError`` subclasses), and any other
# 5xx is ``InternalServerError``. Subclassing ``APIStatusError`` has
# ``status_code``; ``APIConnectionError`` has none.
try:
    from openai import APIConnectionError, APIStatusError

    _OPENAI_PRESENT = True
except ImportError:  # pragma: no cover - openai is a hard dependency
    APIStatusError = ()  # type: ignore[assignment,misc]
    APIConnectionError = ()  # type: ignore[assignment,misc]
    _OPENAI_PRESENT = False


DEFAULT_MAX_RETRIES = 3
# Base delay for exponential backoff, in seconds.
_BACKOFF_BASE_SECONDS = 1.0
# Upper bound so several retries never stack into a very long hang.
_BACKOFF_CAP_SECONDS = 60.0


def is_retryable(exc: BaseException) -> bool:
    """Whether an exception from the provider is worth retrying.

    429 (rate limit) and 5xx (server error) are transient; a connection error
    (including a timeout) is too, because the next attempt may reach a healthy
    endpoint. Everything else — 4xx auth / bad request / validation — is a
    programmer or configuration error that retrying would not fix.
    """
    status_code = getattr(exc, "status_code", None)
    if status_code is not None:
        return status_code in _RETRYABLE_STATUS_CODES
    # APIConnectionError and APITimeoutError have no status_code.
    return _OPENAI_PRESENT and isinstance(exc, APIConnectionError)


def retry_after_seconds(exc: BaseException) -> Optional[float]:
    """The provider's ``Retry-After`` hint, in seconds, when present.

    The header may be a plain number of seconds or an HTTP-date. A missing or
    unparseable header returns ``None`` so the caller falls back to its own
    backoff schedule.
    """
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None)
    if not headers:
        return None
    value = headers.get("retry-after") or headers.get("Retry-After")
    if not value:
        return None
    stripped = str(value).strip()
    if stripped.isdigit():
        return float(stripped)
    try:
        when = parsedate_to_datetime(stripped)
    except (TypeError, ValueError):
        return None
    if when is None:
        return None
    return max(0.0, (when - datetime.now(when.tzinfo)).total_seconds())


def backoff_delay(attempt: int, retry_after: Optional[float] = None) -> float:
    """How long to wait before retry ``attempt`` (0-based).

    Exponential backoff with full jitter: ``rand * base * 2**attempt``, capped.
    When the provider sent a ``Retry-After`` hint that is longer than the
    schedule, the hint wins — the server asked for that wait specifically.
    """
    exponential = min(_BACKOFF_CAP_SECONDS, _BACKOFF_BASE_SECONDS * (2**attempt))
    jittered = random.uniform(0, exponential)
    if retry_after is not None and retry_after > jittered:
        return retry_after
    return jittered


def extract_usage(chunk) -> Optional[dict]:
    """Token counts from a streamed chunk, or ``None`` when it carries none.

    With ``include_usage`` the provider appends one final chunk whose ``usage``
    is set and whose ``choices`` is empty. ``cached_tokens`` lives under
    ``prompt_tokens_details`` (it is the portion of ``prompt_tokens`` that hit
    the cache) and is absent from providers that do not report it.
    """
    usage = getattr(chunk, "usage", None)
    if usage is None:
        return None
    prompt_tokens = int(getattr(usage, "prompt_tokens", 0) or 0)
    completion_tokens = int(getattr(usage, "completion_tokens", 0) or 0)
    details = getattr(usage, "prompt_tokens_details", None)
    cached_tokens = int(getattr(details, "cached_tokens", 0) or 0)
    return {
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "cached_tokens": cached_tokens,
    }


def stream_completion(
    client,
    *,
    model: str,
    messages: list[dict],
    tools: Optional[list[dict]] = None,
    max_tokens: Optional[int] = None,
    temperature: Optional[float] = None,
    max_retries: int = DEFAULT_MAX_RETRIES,
    parallel_tool_calls: Optional[bool] = None,
    sleep=time.sleep,
):
    """Stream ``client.chat.completions`` with ``include_usage`` and retries.

    Yields the provider's chunks. A retryable error (429 / 5xx / connection) is
    retried with exponential backoff + jitter, honouring ``Retry-After``, up to
    ``max_retries`` times; the final failure is re-raised so the caller can turn
    it into a clean ``error`` event. Retry only happens *before the first chunk*
    is yielded — once the model has started answering there is nothing to retry,
    and doing so would replay already-shown text.

    ``max_tokens`` and ``temperature`` are forwarded only when set, so an unset
    value leaves the provider's default in place (a missing ``max_tokens`` must
    not silently become a cap).
    """
    kwargs: dict = {"model": model, "messages": messages, "stream": True}
    if tools:
        kwargs["tools"] = tools
    # Ask the provider to report token usage on the final streamed chunk.
    kwargs["stream_options"] = {"include_usage": True}
    if max_tokens:
        kwargs["max_tokens"] = max_tokens
    if temperature is not None:
        kwargs["temperature"] = temperature
    # Ask the provider to emit several tool calls per turn, so the copilot's
    # read fan-out rounds are a single round trip. Only forwarded when set: a
    # provider that does not support the flag must never receive it.
    if parallel_tool_calls is not None:
        kwargs["parallel_tool_calls"] = parallel_tool_calls

    last_exc: Optional[BaseException] = None
    for attempt in range(max_retries + 1):
        produced = False
        try:
            stream = client.chat.completions.create(**kwargs)
            for chunk in stream:
                produced = True
                yield chunk
            return
        except GeneratorExit:
            raise
        except Exception as exc:  # noqa: BLE001 - provider error, re-raise or retry
            last_exc = exc
            # Never retry once the model has started answering: replaying the
            # stream would echo already-shown text.
            if produced or not is_retryable(exc) or attempt >= max_retries:
                raise
            sleep(backoff_delay(attempt, retry_after_seconds(exc)))

    # Unreachable: the loop either returns or raises. Kept for type-checkers.
    if last_exc is not None:  # pragma: no cover
        raise last_exc
