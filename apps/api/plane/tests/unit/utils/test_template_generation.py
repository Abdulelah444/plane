# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Structured generation: prompts, validation, retries, collection, ordering."""

import pytest

from plane.utils import template_generation as tg

PROVIDER = type("P", (), {"model": "stub", "api_key": "k", "base_url": "http://localhost:9/v1"})()


def _client_that_returns(*contents):
    calls = iter(contents)

    class Completions:
        def create(self, **kwargs):
            content = next(calls, contents[-1])
            message = type("M", (), {"content": content})()
            choice = type("C", (), {"message": message})()
            return type("R", (), {"choices": [choice]})()

    return type("Client", (), {"chat": type("Chat", (), {"completions": Completions()})()})()


@pytest.mark.unit
class TestBuildMessages:
    def test_includes_rules_schema_source_and_earlier(self):
        messages = tg.build_messages(
            "Rule one.",
            {"heading": "Tests", "blocks": [{"type": "table", "columns": []}]},
            "SOURCE-TEXT",
            {"requests": {"0": {"rows": []}}},
        )
        system = messages[0]["content"]
        user = messages[1]["content"]
        assert "Rule one." in user or "Rule one." in system
        assert '"type": "table"' in system
        assert "SOURCE-TEXT" in user
        assert '"requests"' in user


@pytest.mark.unit
class TestGenerateSection:
    def test_valid_first_try(self, monkeypatch):
        monkeypatch.setattr(tg, "_client", lambda provider: _client_that_returns('{"0": {"paragraphs": ["ok"]}}'))

        outcome = tg.generate_section(PROVIDER, {"blocks": [{"type": "prose"}]}, "src")

        assert outcome["error"] is None
        assert outcome["data"]["0"]["paragraphs"] == ["ok"]
        assert outcome["attempts"] == 1

    def test_retry_then_valid(self, monkeypatch):
        monkeypatch.setattr(
            tg,
            "_client",
            lambda provider: _client_that_returns('{"0": bad json}', '{"0": {"paragraphs": ["fixed"]}}'),
        )

        outcome = tg.generate_section(PROVIDER, {"blocks": [{"type": "prose"}]}, "src")

        assert outcome["error"] is None
        assert outcome["data"]["0"]["paragraphs"] == ["fixed"]
        assert outcome["attempts"] == 2

    def test_never_valid_marks_failed(self, monkeypatch):
        monkeypatch.setattr(tg, "_client", lambda provider: _client_that_returns("always broken"))

        outcome = tg.generate_section(PROVIDER, {"blocks": [{"type": "prose"}]}, "src")

        assert outcome["data"] is None
        assert outcome["error"]
        assert outcome["attempts"] == tg.MAX_RETRIES + 1


@pytest.mark.unit
class TestGenerateDocument:
    def _template(self):
        class S:
            def __init__(self, key, heading, blocks, source="generated"):
                self.key = key
                self.heading = heading
                self.placeholder = ""
                self.prompt = "p"
                self.blocks = blocks
                self.source = source
                self.order = 0

        class T:
            rules = "R"

            def __init__(self):
                self.sections = type(
                    "M",
                    (),
                    {"all": lambda self: [S("what", "What", [{"type": "prose"}]), S("open", "Open", [], "collected")]},
                )()

        return T()

    def test_collected_runs_last_as_open_items_table(self, monkeypatch):
        monkeypatch.setattr(
            tg,
            "_client",
            lambda provider: _client_that_returns('{"0": {"paragraphs": [{"open": "who decides?"}]}}'),
        )

        result = tg.generate_document(PROVIDER, self._template(), "src")

        assert result["sections"]["what"]["error"] is None
        # collected open section is a table row with the question
        assert result["sections"]["open"]["error"] is None
        assert "who decides?" in result["sections"]["open"]["html"]
        assert result["open_items"][0]["question"] == "who decides?"

    def test_source_truncated_flag(self, monkeypatch):
        monkeypatch.setattr(tg, "_client", lambda provider: _client_that_returns('{"0": {"paragraphs": ["x"]}}'))
        big = "x" * (tg.MAX_SOURCE_CHARS + 1)
        result = tg.generate_document(PROVIDER, self._template(), big)
        assert result["source_truncated"] is True
