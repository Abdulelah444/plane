# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Mermaid and chart blocks are accepted on both sides, and summarised, never rendered.

The server does not draw either: Mermaid needs the editor's DOM and theme, and a
chart needs the app's chart components. What it must do is accept a document
that contains them without raising, and tell a reader what is there.
"""

import pytest

from plane.utils import template_generation as tg
from plane.utils import template_blocks as tb
from plane.utils.template_blocks import ALLOWED_BLOCK_TYPES, render_blocks


def _section(blocks, **extra):
    return {"heading": "Layout", "key": "layout", "prompt": "draw it", "blocks": blocks, **extra}


@pytest.mark.unit
class TestVisualBlockKindsAreKnown:
    def test_both_kinds_are_allowed(self):
        assert "mermaid" in ALLOWED_BLOCK_TYPES
        assert "chart" in ALLOWED_BLOCK_TYPES

    def test_neither_is_offered_to_the_model(self):
        # The server cannot render or check either payload, so it never asks the
        # model for one.
        schema = tg._schema_for_model(_section([{"type": "prose"}, {"type": "mermaid"}, {"type": "chart"}]))
        assert '"prose"' in schema
        assert '"mermaid"' not in schema
        assert '"chart"' not in schema


@pytest.mark.unit
class TestVisualBlocksNeverRenderSource:
    def test_a_mermaid_block_emits_its_caption_only(self):
        html = render_blocks(
            [{"type": "mermaid"}],
            {"0": {"diagram": "flowchart TD\n  a --> b", "caption": "The happy path"}},
        )
        assert html == "<p>The happy path</p>"
        assert "flowchart" not in html
        assert "-->" not in html

    def test_a_mermaid_block_without_a_caption_gets_a_neutral_label(self):
        html = render_blocks([{"type": "mermaid"}], {"0": {"diagram": "graph TD; a-->b"}})
        assert html == "<p>a Mermaid diagram</p>"
        assert "graph TD" not in html

    def test_a_chart_block_emits_its_caption_only(self):
        html = render_blocks(
            [{"type": "chart"}],
            {"0": {"spec": {"kind": "bar", "title": "By state", "points": []}, "caption": "This cycle"}},
        )
        assert html == "<p>This cycle</p>"

    def test_a_chart_without_a_caption_falls_back_to_its_spec_title(self):
        html = render_blocks(
            [{"type": "chart"}],
            {"0": {"spec": {"kind": "bar", "title": "By state", "points": []}}},
        )
        assert html == "<p>By state</p>"

    def test_a_chart_with_nothing_is_labelled_not_blank(self):
        html = render_blocks([{"type": "chart"}], {"0": {"spec": {"kind": "bar", "points": []}}})
        assert html == "<p>a chart</p>"

    def test_a_hostile_caption_is_escaped(self):
        html = render_blocks(
            [{"type": "mermaid"}],
            {"0": {"diagram": "graph TD; a-->b", "caption": "<img src=x onerror=alert(1)>"}},
        )
        assert "<img" not in html
        assert "&lt;img" in html

    def test_a_block_with_no_output_at_all_still_says_none(self):
        # render_blocks turns a missing payload into {}, so a declared visual
        # block always gets its label; a bare render of nothing is "None.".
        assert render_blocks([{"type": "mermaid"}], {}) == "<p>a Mermaid diagram</p>"
        assert tb._render_visual_block("mermaid", "") == "<p>None.</p>"
