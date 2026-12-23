# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""A generated section's visual is a real block (plan 2c), end to end.

The model is asked for the visual's own shape — an object, never a bare string —
and what it returns is rendered as the editor's ``data-block``: a document, a
Mermaid diagram or a chart, never ``<pre><code>``. A visual the editor could not
draw comes back as a validation error the model can act on, not a stored block.
"""

import json

import pytest
from bs4 import BeautifulSoup

from plane.utils import template_generation as tg
from plane.utils.ai_provider import ResolvedAIProvider


class _Message:
    def __init__(self, content):
        self.content = content


class _Choice:
    def __init__(self, content):
        self.message = _Message(content)


class _Completion:
    def __init__(self, content):
        self.choices = [_Choice(content)]


class _Completions:
    def __init__(self, answers):
        self._answers = list(answers)
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return _Completion(self._answers.pop(0))


class _Client:
    def __init__(self, answers):
        self.chat = type("Chat", (), {"completions": _Completions(answers)})()


@pytest.fixture
def provider():
    return ResolvedAIProvider(
        base_url="http://localhost", model="test-model", api_key="k", label="Test", source="instance"
    )


def _configure(monkeypatch, answers):
    client = _Client(answers)
    monkeypatch.setattr(tg, "_client", lambda _provider: client)
    return client


def _document():
    return json.dumps(
        {
            "0": {
                "html": (
                    "<!doctype html><html><head><style>body{font-family:sans-serif}</style></head>"
                    "<body><nav><a href='#one'>One</a><a href='#two'>Two</a></nav>"
                    "<section id='one'>One</section><section id='two' hidden>Two</section>"
                    "<script>addEventListener('hashchange',function(){});</script></body></html>"
                ),
                "caption": "A delivery dashboard",
            }
        }
    )


def _section():
    return {
        "heading": "Dashboard",
        "key": "dashboard",
        "prompt": "Draw the dashboard.",
        "blocks": [
            {
                "type": "html",
                "kind": "html",
                "prompt": "A dashboard of this cycle's work items, with a tab per area.",
                "allow_api": True,
                "min_height": 520,
            }
        ],
    }


@pytest.mark.unit
class TestAKindHtmlSectionIsARealBlock:
    def test_a_document_is_rendered_as_a_data_block(self, monkeypatch, provider):
        _configure(monkeypatch, [_document()])
        result = tg.generate_section(provider, _section(), "The request is …", None)

        assert result["error"] is None, result
        html = tg.render_blocks(_section()["blocks"], result["data"])
        assert 'data-block-kind="htmlBlock"' in html
        assert "<pre>" not in html and "<code>" not in html
        assert 'data-block-min-height="520"' in html
        payload = json.loads(BeautifulSoup(html, "html.parser").find("div")["data-block-data"])
        assert payload["kindOf"] == "html"
        assert payload["html"].startswith("<!doctype html>")
        assert payload["frame"] == {"allowApi": True}

    def test_the_model_is_told_the_shape_and_the_prompt(self, monkeypatch, provider):
        client = _configure(monkeypatch, [_document()])
        tg.generate_section(provider, _section(), "source", None)
        system = client.chat.completions.calls[0]["messages"][0]["content"]
        assert '"html"' in system
        assert "a tab per area" in system
        assert "<!doctype html>" in system
        assert '{"diagram": "<mermaid source>"}' in system

    def test_a_fenced_answer_is_still_parsed(self, monkeypatch, provider):
        _configure(monkeypatch, [f"```json\n{_document()}\n```"])
        result = tg.generate_section(provider, _section(), "source", None)
        assert result["error"] is None, result

    def test_a_bare_string_is_a_validation_error_not_a_block(self, monkeypatch, provider):
        # What the old contract asked for: a bare JSON string. It is refused with
        # a message naming the field, and the retry's answer is used.
        _configure(monkeypatch, [json.dumps({"0": "<p>a fragment</p>"}), _document()])
        result = tg.generate_section(provider, _section(), "source", None)
        assert result["attempts"] == 2
        assert result["error"] is None, result

    def test_a_bare_string_alone_fails_with_the_expected_shape(self, monkeypatch, provider):
        _configure(monkeypatch, [json.dumps({"0": "<p>a fragment</p>"})] * 3)
        result = tg.generate_section(provider, _section(), "source", None)
        assert result["data"] is None
        assert any('"html"' in error and "must be an object" in error for error in result["error"]), result

    def test_a_mermaid_section_renders_a_diagram_block(self, monkeypatch, provider):
        section = {
            "heading": "Flow",
            "key": "flow",
            "blocks": [{"type": "mermaid", "prompt": "The request flow"}],
        }
        _configure(
            monkeypatch,
            [json.dumps({"0": {"diagram": "flowchart TD\n  a[Request] --> b[Approve]", "caption": "The flow"}})],
        )
        result = tg.generate_section(provider, section, "source", None)
        assert result["error"] is None, result
        html = tg.render_blocks(section["blocks"], result["data"])
        assert 'data-block-kind="mermaid"' in html
        assert "flowchart TD" in html  # inside the payload attribute

    def test_a_chart_section_renders_a_chart_block(self, monkeypatch, provider):
        section = {"heading": "States", "key": "states", "blocks": [{"type": "chart", "prompt": "By state"}]}
        _configure(
            monkeypatch,
            [
                json.dumps(
                    {
                        "0": {
                            "kind": "bar",
                            "title": "By state",
                            "metricLabel": "Work items",
                            "points": [{"key": "todo", "name": "Todo", "value": 4}],
                        }
                    }
                )
            ],
        )
        result = tg.generate_section(provider, section, "source", None)
        assert result["error"] is None, result
        html = tg.render_blocks(section["blocks"], result["data"])
        assert 'data-block-kind="chart"' in html
