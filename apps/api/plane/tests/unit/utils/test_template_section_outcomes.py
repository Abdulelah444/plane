# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Why a section is empty: the real reason survives, one section never loses the others.

OWNIT-132 showed every section error as "Generation failed", so nobody could say
why Visual document failed. These tests pin the answer down at the source:
``generate_document`` keeps each section's own error, a provider failure fails
one section and lets the rest through, a cut-off answer says so, and a provider
that rejects the credentials stops the run after the first refusal instead of
failing every section.
"""

import json

import httpx
import pytest
from openai import APITimeoutError, AuthenticationError

from plane.utils import template_generation as tg

PROVIDER = type(
    "P", (), {"model": "stub", "api_key": "sk-live-0123456789abcdef", "base_url": "http://localhost:9/v1"}
)()

FAKE_KEY = "sk-live-0123456789abcdef"
#: An answer cut off mid-JSON, as a model stopped at its token limit produces.
HALF_ANSWER = '{"0": {"paragraphs": ["half'


def _completed(content, finish_reason="stop"):
    message = type("M", (), {"content": content})()
    choice = type("C", (), {"message": message, "finish_reason": finish_reason})()
    return type("R", (), {"choices": [choice]})()


def _answer(content, finish_reason="stop"):
    return lambda messages: _completed(content, finish_reason)


def _raises(error):
    def step(messages):
        raise error

    return step


def _client_from(steps):
    """A client that plays ``steps`` in order, repeating the last one."""

    class Completions:
        def create(self, **kwargs):
            step = steps.pop(0) if len(steps) > 1 else steps[0]
            return step(kwargs.get("messages") or [])

    return type("Client", (), {"chat": type("Chat", (), {"completions": Completions()})()})()


def _timeout_failure(error):
    """The failure ``generate_section`` raises for a timeout, without the network."""
    reason, kind = tg._friendly_error(error)
    return tg.ProviderFailure(reason, kind)


def _prose(text):
    return json.dumps({"0": {"paragraphs": [text]}})


def _cards(cards):
    return json.dumps({"0": {"cards": cards}})


class _Section:
    def __init__(self, key, heading, blocks, source="generated", prompt="p"):
        self.key = key
        self.heading = heading
        self.placeholder = ""
        self.prompt = prompt
        self.blocks = blocks
        self.source = source
        self.order = 0


class _Template:
    rules = "R"

    def __init__(self, sections):
        self.sections = type("M", (), {"all": lambda self: sections})()


PROSE = [{"type": "prose"}]
TABLE = [{"type": "table", "columns": [{"key": "from", "label": "From"}]}]
CARDS = [
    {
        "type": "cards",
        "id_prefix": "R",
        "title_label": "Name",
        "fields": [
            {"key": "who", "label": "Who may call", "kind": "text"},
            {"key": "refused_when", "label": "Refused when", "kind": "list"},
        ],
    }
]


@pytest.mark.unit
class TestRealErrorsPassThrough:
    def test_a_section_that_never_validates_keeps_its_validation_errors(self, monkeypatch):
        # An answer of the wrong shape is not usable at all: the reason must be
        # the actual error, not the old catch-all "Generation failed". (A
        # right-shaped answer with one blank value is "partial", not failed.)
        blank = '{"0": "just a sentence, not a table"}'
        steps = [_answer(blank)]
        monkeypatch.setattr(tg, "_client", lambda provider: _client_from(steps))

        result = tg.generate_document(PROVIDER, _Template([_Section("requests", "Requests", TABLE)]), "src")

        outcome = result["sections"]["requests"]
        assert outcome["data"] is None
        assert "Generation failed" not in (outcome["error_text"] or "")
        assert any("must be an object" in error for error in outcome["error"]), outcome["error"]
        # The same reasons are also available as one readable sentence.
        assert outcome["error_text"]
        # And the run knows what it was doing.
        assert outcome["attempts"] == tg.MAX_RETRIES + 1
        assert outcome["elapsed_ms"] >= 0
        assert outcome["status"] == "failed"

    def test_a_timeout_fails_one_section_and_the_others_are_written(self, monkeypatch):
        timed_out = APITimeoutError(request=httpx.Request("POST", "http://localhost:9/v1/chat/completions"))
        steps = [_answer(_prose("one")), _answer(_prose("two")), _answer(_prose("four"))]
        monkeypatch.setattr(tg, "_client", lambda provider: _client_from(steps))

        sections = [_Section("one", "One", PROSE), _Section("two", "Two", PROSE), _Section("four", "Four", PROSE)]
        # The middle section's provider call times out, as the slow provider did
        # on OWNIT-132: it must fail alone.
        real = tg.generate_section
        calls = []

        def sometimes_timeout(provider, section, source, earlier=None):
            calls.append(section["key"])
            if section["key"] == "two":
                raise _timeout_failure(timed_out)
            return real(provider, section, source, earlier)

        monkeypatch.setattr(tg, "generate_section", sometimes_timeout)

        result = tg.generate_document(PROVIDER, _Template(sections), "src")

        assert calls == ["one", "two", "four"]

        for key in ("one", "four"):
            assert result["sections"][key]["error"] is None, key
            assert result["sections"][key]["html"]
        failed = result["sections"]["two"]
        assert failed["data"] is None
        assert "timed out" in failed["error_text"].lower(), failed
        # A provider error keeps the section's own status and its real reason.
        assert failed["status"] == "failed"

    def test_a_provider_error_never_leaks_the_api_key(self, monkeypatch):
        request = httpx.Request("POST", "http://localhost:9/v1/chat/completions")
        leaked = AuthenticationError(
            f"Incorrect API key provided: {FAKE_KEY}. You can find your API key at openai.",
            response=httpx.Response(401, request=request),
            body=None,
        )
        monkeypatch.setattr(tg, "_client", lambda provider: _client_from([_raises(leaked)]))

        sections = [_Section("one", "One", PROSE), _Section("two", "Two", PROSE), _Section("three", "Three", PROSE)]
        result = tg.generate_document(PROVIDER, _Template(sections), "src")

        for outcome in result["sections"].values():
            assert FAKE_KEY not in (outcome.get("error_text") or "")
            assert FAKE_KEY not in str(outcome.get("error") or "")
        assert FAKE_KEY not in json.dumps(result, default=str)
        # One refusal is enough: the remaining sections are skipped, not retried.
        assert result["sections"]["two"]["skipped"] is True
        assert result["sections"]["three"]["skipped"] is True
        assert result["stopped_by"] == "provider"

    def test_a_cut_off_answer_says_so(self, monkeypatch):
        monkeypatch.setattr(tg, "_client", lambda provider: _client_from([_answer(HALF_ANSWER, "length")]))

        result = tg.generate_document(PROVIDER, _Template([_Section("one", "One", PROSE)]), "src")

        outcome = result["sections"]["one"]
        assert "cut off because it was too long" in outcome["error_text"]
        assert outcome["data"] is None

    def test_the_retry_after_a_cut_off_answer_asks_for_a_shorter_one(self, monkeypatch):
        seen = []

        def answer(messages):
            seen.append(messages)
            return _completed(HALF_ANSWER, "length")

        monkeypatch.setattr(tg, "_client", lambda provider: _client_from([answer]))

        tg.generate_section(PROVIDER, {"blocks": PROSE}, "src")

        assert len(seen) >= 2
        retry = seen[1][-1]["content"]
        assert "shorter" in retry.lower()

    def test_a_retry_that_fits_is_done(self, monkeypatch):
        steps = [_answer(HALF_ANSWER, "length"), _answer(_prose("whole"))]
        monkeypatch.setattr(tg, "_client", lambda provider: _client_from(steps))

        outcome = tg.generate_section(PROVIDER, {"blocks": PROSE}, "src")

        assert outcome["status"] == "done"
        assert outcome["attempts"] == 2
