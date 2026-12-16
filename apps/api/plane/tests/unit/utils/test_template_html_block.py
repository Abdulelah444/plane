# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The html block is off by default per template, and never runs in our renderer."""

import pytest

from plane.utils import template_generation as tg
from plane.utils.template_blocks import render_blocks


def _section(blocks, **extra):
    return {"heading": "Layout", "key": "layout", "prompt": "draw it", "blocks": blocks, **extra}


@pytest.mark.unit
class TestHtmlOffByDefault:
    def test_a_disabled_html_block_is_left_out_of_the_schema(self):
        schema = tg._schema_for_model(_section([{"type": "prose"}, {"type": "html"}]))
        assert '"prose"' in schema
        assert '"html"' not in schema

    def test_an_enabled_html_block_is_offered(self):
        schema = tg._schema_for_model(_section([{"type": "html", "enabled": True}]))
        assert '"html"' in schema

    def test_a_section_allow_html_flag_enables_it(self):
        schema = tg._schema_for_model(_section([{"type": "html"}], allow_html=True))
        assert '"html"' in schema

    def test_model_written_block_types_are_never_dropped(self):
        schema = tg._schema_for_model(_section([{"type": "table"}, {"type": "cards"}, {"type": "prose"}]))
        for kind in ("table", "cards", "prose"):
            assert f'"{kind}"' in schema

    def test_code_built_blocks_are_not_offered_to_the_model(self):
        # coverage/relations/open_items/checks are filled by code from refs and
        # the rest of the document, so asking the model for them is wrong.
        schema = tg._schema_for_model(
            _section([{"type": "table"}, {"type": "coverage"}, {"type": "relations"}, {"type": "checks"}])
        )
        assert '"table"' in schema
        for kind in ("coverage", "relations", "checks"):
            assert f'"{kind}"' not in schema


@pytest.mark.unit
class TestHtmlNeverExecutesInTheRenderer:
    def test_the_fallback_is_escaped_text(self):
        html = render_blocks(
            [{"type": "html"}],
            {"0": {"html": '<img src=x onerror="alert(1)">'}},
        )
        assert "<img" not in html
        assert "&lt;img" in html

    def test_a_script_is_escaped_not_emitted(self):
        html = render_blocks([{"type": "html"}], {"0": {"html": "<script>alert(1)</script>"}})
        assert "<script" not in html
        assert "&lt;script&gt;" in html

    def test_an_empty_html_block_says_none(self):
        assert "None." in render_blocks([{"type": "html"}], {"0": {"html": ""}})

    def test_no_tag_from_the_block_survives_as_a_tag(self):
        html = render_blocks(
            [{"type": "html"}],
            {"0": {"html": '<a href="x" onclick="evil()">go</a>'}},
        )
        # The source is text inside <code>, so it yields no elements at all.
        assert "<a " not in html
        assert "&lt;a href=" in html
