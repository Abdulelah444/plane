# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The fence classifier the chat and the stored transcript share.

A ```mermaid or ```html fence in an answer is a visual; anything else is code.
The client draws from its own copy of this rule while streaming and from the
server's list after a reload, so the two must agree exactly.
"""

import pytest

from plane.app.views.ai_copilot import _imported_visual, _sanitize_imported_visuals
from plane.utils.copilot.visual_fences import visual_fences


@pytest.mark.unit
class TestVisualFences:
    def test_a_mermaid_fence_is_a_visual_with_the_line_above_as_its_caption(self):
        content = "Here is the flow.\n\n**The happy path**\n\n```mermaid\nflowchart TD\n  a --> b\n```\n"
        assert visual_fences(content) == [{"kind": "mermaid", "index": 0, "caption": "The happy path"}]

    def test_an_html_fence_is_a_visual(self):
        content = "```html\n<!doctype html><p>x</p>\n```"
        assert visual_fences(content) == [{"kind": "html", "index": 0, "caption": ""}]

    def test_ordinary_code_is_never_promoted(self):
        content = "```ts\nconst x = 1;\n```\n\n```\nplain\n```"
        assert visual_fences(content) == []

    def test_an_unclosed_or_empty_fence_is_not_a_visual(self):
        assert visual_fences("```mermaid\nflowchart TD") == []
        assert visual_fences("```mermaid\n\n```") == []

    def test_the_index_counts_every_fence_so_the_client_can_match_each_one(self):
        content = "```py\nx = 1\n```\n\n```mermaid\ngraph TD; a-->b\n```\n\n```bash\nls\n```"
        assert visual_fences(content) == [{"kind": "mermaid", "index": 1, "caption": ""}]

    def test_a_sentence_is_not_used_as_a_caption(self):
        content = "This diagram shows the whole flow.\n\n```mermaid\ngraph TD; a-->b\n```"
        assert visual_fences(content)[0]["caption"] == ""


@pytest.mark.unit
class TestImportedVisuals:
    def test_a_well_formed_mermaid_is_kept(self):
        visual = _imported_visual({"kind": "mermaid", "diagram": "flowchart TD\n  a --> b", "caption": "Flow"})
        assert visual == {"kind": "mermaid", "diagram": "flowchart TD\n  a --> b", "caption": "Flow"}

    def test_mermaid_prose_without_a_keyword_is_dropped(self):
        assert _imported_visual({"kind": "mermaid", "diagram": "draw a box please"}) is None

    def test_a_chart_is_reduced_to_the_spec_the_app_draws(self):
        visual = _imported_visual(
            {
                "kind": "chart",
                "chart": {
                    "kind": "bar",
                    "title": "By state",
                    "metricLabel": "Items",
                    "points": [{"name": "Todo", "value": 3}],
                },
                "junk": "dropped",
            }
        )
        assert visual is not None
        assert visual["kind"] == "chart"
        assert "junk" not in visual
        assert visual["chart"]["points"] == [{"key": "Todo", "name": "Todo", "value": 3}]

    def test_a_bad_chart_is_dropped_not_corrected(self):
        assert _imported_visual({"kind": "chart", "chart": {"kind": "donut", "title": "x", "points": []}}) is None

    def test_html_is_kept_verbatim_but_bounded(self):
        assert _imported_visual({"kind": "html", "html": "<p>x</p>"}) == {"kind": "html", "html": "<p>x</p>"}
        assert _imported_visual({"kind": "html", "html": "<p>" + "x" * (512 * 1024 + 1) + "</p>"}) is None

    def test_the_list_is_bounded_and_skips_malformed_entries(self):
        good = {"kind": "mermaid", "diagram": "graph TD; a-->b"}
        many = [{"kind": "mermaid", "diagram": f"graph TD; a{i}-->b"} for i in range(20)]
        visuals = _sanitize_imported_visuals([good, "nope", None, {"kind": "svg"}] + many)
        assert len(visuals) == 8
        # The malformed entries never reach the client: the eight kept are real.
        assert [visual["diagram"] for visual in visuals] == ["graph TD; a-->b"] + [
            f"graph TD; a{i}-->b" for i in range(7)
        ]
