# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""A visual that cannot be drawn never stops the document (template fill 5/9).

``render_blocks`` is the one renderer every path uses. A document over the inline
limit that no one stored (no project, no user, a failed write) must not raise out
of it: the reader still gets the "a visual belongs here" text, and the section is
still marked failed rather than done.
"""

import json

import pytest

from plane.utils import template_generation as tg
from plane.utils.copilot import visuals
from plane.utils.template_blocks import render_blocks, render_section

PROVIDER = type("P", (), {"model": "stub", "api_key": "k", "base_url": "http://localhost:9/v1"})()

DOCUMENT = [
    {"type": "html", "kind": "html", "prompt": "A dashboard", "title": "The dashboard"},
]


def _large() -> str:
    body = "".join(f'<section id="p{i}"><p>{"x" * 1000}</p></section>' for i in range(100))
    return f"<!doctype html><html><body>{body}</body></html>"


@pytest.mark.unit
class TestTheRendererNeverRaises:
    def test_an_unstored_large_document_is_the_placeholder_not_an_exception(self):
        html = render_blocks(DOCUMENT, {"0": {"html": _large()}})
        # Reader-facing: the block's own title, never the source.
        assert "<p>The dashboard</p>" in html
        assert "data-block" not in html
        assert "xxx" not in html

    def test_a_visual_error_from_the_builder_is_caught_too(self, monkeypatch):
        def explode(*_args, **_kwargs):
            raise visuals.VisualError("This document is 200 KB, over the 64 KB a block holds inline.")

        monkeypatch.setattr(visuals, "render_visual_block", explode)
        html = render_blocks(DOCUMENT, {"0": {"html": "<!doctype html><p>x</p>"}})
        assert "<p>The dashboard</p>" in html

    def test_the_rest_of_the_section_is_still_drawn(self):
        blocks = [{"type": "prose"}, *DOCUMENT]
        html = render_blocks(blocks, {"0": {"paragraphs": ["Before."]}, "1": {"html": _large()}})
        assert "Before." in html


@pytest.mark.unit
class TestTheSectionIsFailedNotPhantomDone:
    def test_render_section_reports_a_visual_it_could_not_draw(self):
        html, errors = render_section({"blocks": DOCUMENT}, {"0": {"html": _large()}})
        assert "<p>The dashboard</p>" in html
        assert errors and "Vault" in errors[0]

    def test_a_drawable_section_has_no_render_errors(self):
        html, errors = render_section({"blocks": DOCUMENT}, {"0": {"html": "<!doctype html><p>x</p>"}})
        assert 'data-block-kind="htmlBlock"' in html
        assert errors == []

    def test_a_generated_section_whose_visual_cannot_be_drawn_is_failed(self, monkeypatch):
        class _Section:
            key = "visual"
            heading = "Visual"
            placeholder = ""
            prompt = "Visual document"
            blocks = DOCUMENT
            source = "generated"
            order = 0

        class _Template:
            rules = ""

            def __init__(self):
                self.sections = type("M", (), {"all": lambda self: [_Section()]})()

        def create(*_args, **_kwargs):
            message = type("M", (), {"content": json.dumps({"0": {"html": _large()}})})()
            choice = type("C", (), {"message": message, "finish_reason": "stop"})()
            return type("R", (), {"choices": [choice]})()

        client = type(
            "Client", (), {"chat": type("Chat", (), {"completions": type("C", (), {"create": create})()})()}
        )()
        monkeypatch.setattr(tg, "_client", lambda provider: client)

        result = tg.generate_document(PROVIDER, _Template(), "src")

        outcome = result["sections"]["visual"]
        assert outcome["status"] == "failed", outcome
        assert "Vault" in outcome["error_text"]
        assert outcome["html"]
