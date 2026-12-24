# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The html block: a visual block with a kind and a prompt (plan 2b / 2c).

An ``html`` block is no longer a bare "enabled" flag. It says *what* the picture
is (``kind``: an interactive document, a Mermaid diagram or a chart) and *what it
must show* (``prompt``); the model is asked for that kind's own shape and the
renderer emits the editor's ``data-block`` — never the source as text, never a
``<pre><code>`` wall.

A bare block (no kind, no prompt of its own) follows the section: an author who
wrote instructions for the section — "Visual document" — and added the block is
offered it, with those instructions. A block turned off (``enabled: false`` with
nothing on the block), or a section with no instructions anywhere, keeps it off,
so old templates that carry a stray html block ask for nothing (the rule lives in
``template_blocks.visual_offer``; see DECISIONS.md).
"""

import json

import pytest
from bs4 import BeautifulSoup

from plane.utils import template_generation as tg
from plane.utils.template_blocks import render_blocks, validate_blocks
from plane.utils.content_validator import validate_html_content

DOCUMENT = (
    "<!doctype html><html><head><style>body{margin:0}</style></head>"
    "<body><section id='a'>One</section><section id='b' hidden>Two</section>"
    "<script>document.title='x'</script></body></html>"
)


def _section(blocks, **extra):
    return {"heading": "Layout", "key": "layout", "prompt": "draw it", "blocks": blocks, **extra}


def _block_of(html: str) -> tuple[dict, BeautifulSoup]:
    """The first data block in a render, and its data payload."""
    soup = BeautifulSoup(html, "html.parser")
    element = soup.find("div", attrs={"data-block": "true"})
    assert element is not None, html[:400]
    return element, json.loads(element["data-block-data"])


@pytest.mark.unit
class TestWhichBlocksAreOffered:
    def test_a_bare_block_on_a_section_with_no_instructions_is_off(self):
        section = {**_section([{"type": "prose"}, {"type": "html"}]), "prompt": ""}
        schema = tg._schema_for_model(section)
        assert '"prose"' in schema
        assert '"html"' not in schema

    def test_a_bare_block_on_a_section_with_instructions_is_offered(self):
        # The card's new rule: a bare block follows the section's own prompt.
        schema = json.loads(tg._schema_for_model(_section([{"type": "html"}])))
        assert [block["index"] for block in schema] == ["0"]
        assert schema[0]["kind"] == "html"
        assert schema[0]["prompt"] == "draw it"

    def test_a_block_turned_off_with_nothing_on_it_stays_off(self):
        schema = tg._schema_for_model(_section([{"type": "html", "enabled": False}]))
        assert '"html"' not in schema

    def test_an_enabled_block_is_offered(self):
        assert '"html"' in tg._schema_for_model(_section([{"type": "html", "enabled": True}]))

    def test_a_section_allow_html_flag_enables_it(self):
        assert '"html"' in tg._schema_for_model(_section([{"type": "html"}], allow_html=True))

    def test_a_block_that_names_its_kind_is_meant_even_when_not_enabled(self):
        schema = tg._schema_for_model(_section([{"type": "html", "kind": "mermaid"}]))
        assert '"mermaid"' in schema

    def test_a_block_that_says_what_it_shows_is_meant(self):
        schema = tg._schema_for_model(_section([{"type": "html", "prompt": "A burndown chart"}]))
        assert "A burndown chart" in schema

    def test_model_written_block_types_are_never_dropped(self):
        schema = tg._schema_for_model(_section([{"type": "table"}, {"type": "cards"}, {"type": "prose"}]))
        for kind in ("table", "cards", "prose"):
            assert f'"{kind}"' in schema

    def test_code_built_blocks_are_not_offered_to_the_model(self):
        schema = tg._schema_for_model(
            _section([{"type": "table"}, {"type": "coverage"}, {"type": "relations"}, {"type": "checks"}])
        )
        assert '"table"' in schema
        for kind in ("coverage", "relations", "checks"):
            assert f'"{kind}"' not in schema


@pytest.mark.unit
class TestTheSchemaCarriesTheContract:
    def test_kind_prompt_and_flags_are_passed_through(self):
        schema = json.loads(
            tg._schema_for_model(
                _section([{"type": "html", "kind": "html", "prompt": "A dashboard", "allow_scripts": False}])
            )
        )
        assert schema[0]["kind"] == "html"
        assert schema[0]["prompt"] == "A dashboard"
        assert schema[0]["allow_scripts"] is False
        assert schema[0]["allow_api"] is False

    def test_allow_scripts_defaults_to_true_for_a_document(self):
        schema = json.loads(tg._schema_for_model(_section([{"type": "html", "kind": "html", "prompt": "x"}])))
        assert schema[0]["allow_scripts"] is True

    def test_each_kind_states_its_own_output_shape(self):
        schema = json.loads(tg._schema_for_model(_section([{"type": "html", "kind": "mermaid", "prompt": "x"}])))
        assert "diagram" in schema[0]["return"]

    def test_a_mermaid_block_keeps_its_own_type(self):
        schema = json.loads(tg._schema_for_model(_section([{"type": "mermaid", "prompt": "x"}])))
        assert schema[0]["type"] == "mermaid"
        assert schema[0]["kind"] == "mermaid"


@pytest.mark.unit
class TestTheSystemPromptStatesTheShapes:
    def test_all_three_shapes_are_named(self):
        section = _section([{"type": "html", "kind": "html", "prompt": "A dashboard"}])
        system = tg.build_messages("", section, "source", None)[0]["content"]
        assert '{"diagram": "<mermaid source>"}' in system
        assert '"points"' in system
        assert "<!doctype html>" in system
        assert "<style>" in system and "<script>" in system
        assert "in-frame" in system

    def test_a_section_with_no_visual_does_not_get_visual_rules(self):
        section = _section([{"type": "prose"}])
        system = tg.build_messages("", section, "source", None)[0]["content"]
        assert "<!doctype html>" not in system


@pytest.mark.unit
class TestTheRendererEmitsARealBlock:
    def test_a_document_becomes_a_data_block_not_pre_code(self):
        html = render_blocks(
            [{"type": "html", "kind": "html", "prompt": "x"}],
            {"0": {"html": DOCUMENT, "caption": "A dashboard"}},
        )
        element, payload = _block_of(html)
        assert element["data-block-kind"] == "htmlBlock"
        assert payload["kindOf"] == "html"
        assert payload["html"] == DOCUMENT
        assert "<pre>" not in html and "<code>" not in html

    def test_the_document_source_is_never_reader_facing_text(self):
        html = render_blocks([{"type": "html", "kind": "html"}], {"0": {"html": DOCUMENT}})
        # The fallback is the caption only; the document itself sits in the
        # attribute, and nothing of it reaches a reader as markup or as text.
        assert "<style" not in html
        loose = html.split("</div")[0].split(">", 1)[1].replace("&lt;", "<").replace("&gt;", ">")
        assert "document.title" not in loose
        assert html.endswith("></div>")

    def test_the_block_survives_the_sanitizer(self):
        html = render_blocks([{"type": "html", "kind": "html"}], {"0": {"html": DOCUMENT}})
        valid, message, clean = validate_html_content(html)
        assert valid, message
        element, payload = _block_of(clean)
        assert payload["html"] == DOCUMENT
        assert element["data-block-min-height"]

    def test_min_height_is_honoured(self):
        html = render_blocks([{"type": "html", "kind": "html", "min_height": 640}], {"0": {"html": DOCUMENT}})
        element, _payload = _block_of(html)
        assert element["data-block-min-height"] == "640"

    def test_a_block_with_no_min_height_uses_the_default(self):
        html = render_blocks([{"type": "html", "kind": "html"}], {"0": {"html": DOCUMENT}})
        element, _payload = _block_of(html)
        assert int(element["data-block-min-height"]) > 0

    def test_allow_scripts_survives_in_the_payload(self):
        html = render_blocks([{"type": "html", "kind": "html", "allow_scripts": False}], {"0": {"html": DOCUMENT}})
        _element, payload = _block_of(html)
        assert payload["frame"] == {"allowApi": False}

    def test_kind_mermaid_renders_a_mermaid_block(self):
        html = render_blocks(
            [{"type": "html", "kind": "mermaid", "prompt": "x"}],
            {"0": {"diagram": "flowchart TD\n  a --> b", "caption": "The flow"}},
        )
        element, payload = _block_of(html)
        assert element["data-block-kind"] == "mermaid"
        assert payload["diagram"] == "flowchart TD\n  a --> b"

    def test_kind_chart_renders_a_chart_block(self):
        html = render_blocks(
            [{"type": "html", "kind": "chart", "prompt": "x"}],
            {
                "0": {
                    "kind": "bar",
                    "title": "By state",
                    "metricLabel": "Work items",
                    "points": [{"key": "todo", "name": "Todo", "value": 3}],
                }
            },
        )
        element, payload = _block_of(html)
        assert element["data-block-kind"] == "chart"
        assert payload["spec"]["points"][0]["value"] == 3

    def test_a_chart_from_a_bare_spec_is_accepted(self):
        html = render_blocks(
            [{"type": "chart", "title": "By state"}],
            {
                "0": {
                    "kind": "bar",
                    "title": "By state",
                    "metricLabel": "n",
                    "points": [{"key": "a", "name": "A", "value": 1}],
                }
            },
        )
        element, _payload = _block_of(html)
        assert element["data-block-kind"] == "chart"

    def test_a_bare_string_payload_is_still_a_document(self):
        # The pre-contract shape: the source as the value itself. The section
        # data is keyed by block index, so a string payload becomes {"html": …}.
        html = render_blocks([{"type": "html", "kind": "html"}], {"0": {"html": DOCUMENT}})
        _element, payload = _block_of(html)
        assert payload["html"] == DOCUMENT

    def test_output_the_editor_could_not_draw_is_a_sentence(self):
        html = render_blocks([{"type": "mermaid"}], {"0": {"diagram": "not a diagram at all"}})
        assert "data-block" not in html
        assert "not a diagram" not in html
        assert "<p>a Mermaid diagram</p>" in html

    def test_an_empty_document_says_none(self):
        html = render_blocks([{"type": "html", "kind": "html"}], {"0": {"html": ""}})
        assert "data-block" not in html
        assert "None." in html


@pytest.mark.unit
class TestVisualOutputIsValidated:
    def test_a_bad_diagram_is_a_model_facing_error(self):
        errors = validate_blocks([{"type": "mermaid"}], {"0": {"diagram": "hello"}})
        assert errors and "Mermaid" in errors[0]

    def test_an_empty_document_is_a_model_facing_error(self):
        errors = validate_blocks([{"type": "html", "kind": "html"}], {"0": {"html": "   "}})
        assert errors and "html" in errors[0]

    def test_a_valid_document_passes(self):
        assert validate_blocks([{"type": "html", "kind": "html"}], {"0": {"html": DOCUMENT}}) == []
