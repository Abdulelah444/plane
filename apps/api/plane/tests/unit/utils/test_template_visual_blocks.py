# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Mermaid and chart blocks render as the editor's data blocks (plan 2c).

They used to be caption-only summaries and were never offered to the model. Now
the model writes the kind's own payload, the renderer emits the same
``<div data-block>`` the editor writes, and readers outside the editor see the
block's caption — never the source.
"""

import json

import pytest
from bs4 import BeautifulSoup

from plane.utils import template_generation as tg
from plane.utils.template_blocks import ALLOWED_BLOCK_TYPES, render_blocks


def _section(blocks, **extra):
    return {"heading": "Layout", "key": "layout", "prompt": "draw it", "blocks": blocks, **extra}


def _payload(html: str) -> dict:
    element = BeautifulSoup(html, "html.parser").find("div", attrs={"data-block": "true"})
    assert element is not None, html[:300]
    return json.loads(element["data-block-data"])


@pytest.mark.unit
class TestVisualBlockKindsAreKnown:
    def test_all_three_kinds_are_allowed(self):
        for kind in ("html", "mermaid", "chart"):
            assert kind in ALLOWED_BLOCK_TYPES

    def test_both_are_offered_when_they_say_what_they_show(self):
        schema = tg._schema_for_model(
            _section(
                [
                    {"type": "prose"},
                    {"type": "mermaid", "prompt": "the flow"},
                    {"type": "chart", "prompt": "by state"},
                ]
            )
        )
        assert '"prose"' in schema
        assert '"mermaid"' in schema
        assert '"chart"' in schema

    def test_neither_is_offered_without_a_prompt_or_kind(self):
        # No instructions anywhere: a bare visual block asks for nothing (the one
        # rule is ``template_blocks.visual_offer``; see DECISIONS.md).
        schema = tg._schema_for_model({**_section([{"type": "mermaid"}, {"type": "chart"}]), "prompt": ""})
        assert '"mermaid"' not in schema
        assert '"chart"' not in schema

    def test_both_follow_the_section_instructions(self):
        # A section that says "draw it" and adds the blocks means them.
        schema = tg._schema_for_model(_section([{"type": "mermaid"}, {"type": "chart"}]))
        assert '"mermaid"' in schema
        assert '"chart"' in schema


@pytest.mark.unit
class TestVisualBlocksRender:
    def test_a_mermaid_block_emits_a_block_and_keeps_its_caption(self):
        html = render_blocks(
            [{"type": "mermaid"}],
            {"0": {"diagram": "flowchart TD\n  a --> b", "caption": "The happy path"}},
        )
        payload = _payload(html)
        assert payload["diagram"] == "flowchart TD\n  a --> b"
        assert payload["caption"] == "The happy path"
        # The caption is the readable child; the source lives in the attribute only.
        assert "The happy path</td>" in html
        assert "flowchart" not in html.split("data-block-data=")[1].split("><")[1]

    def test_a_chart_block_emits_a_block(self):
        html = render_blocks(
            [{"type": "chart"}],
            {
                "0": {
                    "spec": {
                        "kind": "bar",
                        "title": "By state",
                        "metricLabel": "Work items",
                        "points": [{"key": "todo", "name": "Todo", "value": 2}],
                    },
                    "caption": "This cycle",
                }
            },
        )
        payload = _payload(html)
        assert payload["spec"]["title"] == "By state"
        assert payload["caption"] == "This cycle"

    def test_a_chart_without_a_caption_falls_back_to_its_spec_title(self):
        html = render_blocks(
            [{"type": "chart"}],
            {
                "0": {
                    "spec": {
                        "kind": "bar",
                        "title": "By state",
                        "metricLabel": "n",
                        "points": [{"key": "a", "name": "A", "value": 1}],
                    }
                }
            },
        )
        assert "By state" in html

    def test_a_bad_diagram_falls_back_to_its_block_title(self):
        html = render_blocks([{"type": "mermaid", "title": "The flow"}], {"0": {"diagram": "nope"}})
        assert "data-block" not in html
        assert "The flow" in html

    def test_a_hostile_caption_is_escaped(self):
        html = render_blocks(
            [{"type": "mermaid"}],
            {"0": {"diagram": "graph TD; a-->b", "caption": "<img src=x onerror=alert(1)>"}},
        )
        assert "<img" not in html
        assert "&lt;img" in html

    def test_a_block_with_no_output_at_all_says_what_is_missing(self):
        assert "None." in render_blocks([{"type": "html", "kind": "html"}], {"0": ""})
