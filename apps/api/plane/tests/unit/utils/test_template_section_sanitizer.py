# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The template-section node round-trips the sanitizer; legacy data-hint is stripped."""

import html
import importlib
import json

import pytest
from bs4 import BeautifulSoup

from plane.utils.content_validator import validate_html_content


@pytest.mark.unit
class TestTemplateSectionSanitizer:
    def test_section_node_attributes_survive(self):
        html = (
            '<section data-template-section="true" data-template-id="t" '
            'data-section-id="what" data-status="filled" data-collapsed="false">'
            "<h2>What it is</h2><p>Body</p></section>"
        )
        valid, _message, clean = validate_html_content(html)

        assert valid
        assert 'data-template-section="true"' in clean
        assert 'data-template-id="t"' in clean
        assert 'data-section-id="what"' in clean
        assert 'data-status="filled"' in clean
        assert "Body" in clean

    def test_unknown_data_attribute_is_stripped(self):
        html = '<p data-unknown-attr="x">Body</p>'
        _valid, _message, clean = validate_html_content(html)
        assert "data-unknown-attr" not in clean
        assert "Body" in clean


@pytest.mark.unit
class TestStripDataHint:
    def _migration(self):
        return importlib.import_module("plane.db.migrations.0135_strip_data_hint")

    def test_strips_hint_and_keeps_content(self):
        migration = self._migration()
        html = '<h2>A</h2><p data-hint="RULES &#39;q&#39; &lt;b&gt;">keep this</p>'
        assert migration.strip_data_hint(html) == "<h2>A</h2><p>keep this</p>"

    def test_leaves_clean_html_alone(self):
        migration = self._migration()
        assert migration.strip_data_hint("<p>no hint</p>") == "<p>no hint</p>"


@pytest.mark.unit
class TestDataBlockSanitizer:
    def test_block_attributes_survive(self):
        html = (
            '<div data-block="true" data-block-kind="cards" data-block-id="blk-1" '
            'data-block-data="{&quot;kind&quot;:&quot;cards&quot;,&quot;cards&quot;:[]}">'
            "<h3>R1. Create an invitation</h3><table><tbody><tr><th>Who</th><td>Admin</td></tr></tbody></table></div>"
        )
        valid, _message, clean = validate_html_content(html)

        assert valid
        assert 'data-block="true"' in clean
        assert 'data-block-kind="cards"' in clean
        assert 'data-block-id="blk-1"' in clean
        assert "data-block-data" in clean
        # The readable fallback survives too: a reader gets a heading and a table.
        assert "<h3>R1. Create an invitation</h3>" in clean
        assert "<table>" in clean

    def test_a_script_inside_a_block_is_still_removed(self):
        # The script here is a CHILD of the block: markup that nh3 descends into,
        # so it is stripped exactly like a script anywhere else in a document.
        # This is NOT the same as a document stored inside `data-block-data`: that
        # is an escaped string in an attribute, and it survives untouched (see
        # TestHtmlDocumentInAttribute). Do not "fix" one test by breaking the
        # other — the block's children are markup, its payload is data.
        html = '<div data-block="true" data-block-kind="htmlBlock"><script>alert(1)</script><p>x</p></div>'
        valid, _message, clean = validate_html_content(html)

        assert valid
        assert "<script" not in clean
        assert "alert(1)" not in clean


@pytest.mark.unit
class TestHtmlDocumentInAttribute:
    """A `kind: "html"` document lives as JSON inside `data-block-data`.

    This is the plan-2a assumption, tested rather than assumed: nh3 works on the
    *markup* of the document and escapes `data-block-data` back to a plain
    attribute value, so it never descends into the JSON inside it. A complete
    document — doctype, its own `<script>`, its own in-frame navigation — therefore
    survives a save untouched, and the sanitizer needs no widening for it.

    The counterpart test is `test_a_script_inside_a_block_is_still_removed`: a
    `<script>` that is a *child* of the block is markup and is still stripped.
    """

    @staticmethod
    def _block(payload: dict) -> str:
        data = html.escape(json.dumps(payload), quote=True)
        return f'<div data-block="true" data-block-kind="htmlBlock" data-block-data="{data}"></div>'

    @staticmethod
    def _payload_of(clean: str) -> dict:
        element = BeautifulSoup(clean, "html.parser").find("div")
        assert element is not None
        return json.loads(element["data-block-data"])

    def test_a_script_inside_the_payload_attribute_survives(self):
        source = "<!doctype html><script>1</script>"
        valid, _message, clean = validate_html_content(self._block({"kind": "html", "html": source}))

        assert valid
        assert self._payload_of(clean) == {"kind": "html", "html": source}

    def test_a_complete_interactive_document_survives_unchanged(self):
        source = (
            "<!doctype html><html><head><style>body{color:red}</style></head><body>"
            '<a href="#second">Next</a><section id="second">Two</section>'
            "<script>window.go = function () { location.hash = '#second'; };</script>"
            "</body></html>"
        )
        valid, _message, clean = validate_html_content(self._block({"kind": "html", "html": source}))

        assert valid
        # Byte-for-byte: nothing inside the payload is decoded, re-serialised,
        # rewritten or nested-rejected on the way through.
        assert self._payload_of(clean)["html"] == source

    def test_the_payload_escaping_is_a_single_decode_after_the_sanitizer(self):
        # The sanitizer may re-escape the attribute value, but it must never turn
        # it into markup: the JSON is still one attribute value to parse, and
        # decoding it once gives back exactly what was stored.
        source = '<button onclick="go()">Next</button><script>var x = "<p>";</script>'
        _valid, _message, clean = validate_html_content(self._block({"kind": "html", "html": source}))

        # Nothing from inside the payload becomes a real element: the parsed
        # document holds one div, no button and no script node of its own.
        soup = BeautifulSoup(clean, "html.parser")
        assert [tag.name for tag in soup.find_all(True)] == ["div"]
        assert soup.find("script") is None
        assert self._payload_of(clean)["html"] == source

    def test_a_vault_reference_payload_survives_too(self):
        # The large-document form: no source, just a pointer.
        payload = {"kind": "html", "kindOf": "html", "ref": "vault:4c1f4f38-0000-4000-8000-000000000001"}
        _valid, _message, clean = validate_html_content(self._block(payload))

        assert self._payload_of(clean)["ref"].startswith("vault:")


@pytest.mark.unit
class TestHtmlBlockFallback:
    """A server-side render never emits a visual's source as reader text.

    The source is what the block carries (the editor draws it in the sandboxed
    frame); the readable children are the block's caption, and nothing else.
    """

    SOURCE = '<div class="chart"><button onclick="go()">Next</button></div>'

    def _readable(self, out: str) -> str:
        """What a plain-HTML reader sees: the block's children, not its data."""
        return BeautifulSoup(out, "html.parser").find("div").decode_contents()

    def test_the_source_is_no_longer_wrapped_in_pre_code(self):
        from plane.utils.template_blocks import _render_html_block

        out = _render_html_block({"type": "html", "kind": "html"}, {"html": self.SOURCE})
        assert "<pre>" not in out
        assert "<code>" not in out
        assert "onclick" not in self._readable(out)
        assert "Next" not in self._readable(out)

    def test_a_block_with_no_caption_has_no_reader_text(self):
        from plane.utils.template_blocks import _render_html_block

        out = _render_html_block({"type": "html", "kind": "html"}, {"html": self.SOURCE})
        assert self._readable(out) == ""

    def test_a_caption_is_what_the_reader_sees(self):
        from plane.utils.template_blocks import _render_html_block

        out = _render_html_block({"type": "html", "kind": "html"}, {"html": self.SOURCE, "caption": "Signup flow"})
        assert self._readable(out) == "<p>Signup flow</p>"

    def test_the_blocks_own_title_is_the_caption_when_the_payload_has_none(self):
        from plane.utils.template_blocks import render_blocks

        html = render_blocks(
            [{"type": "html", "kind": "html", "title": "Renewal diagram"}], {"0": {"html": self.SOURCE}}
        )
        assert self._readable(html) == "<p>Renewal diagram</p>"

    def test_a_caption_is_escaped_text_not_markup(self):
        from plane.utils.template_blocks import _render_html_block

        out = _render_html_block(
            {"type": "html", "kind": "html"}, {"html": self.SOURCE, "caption": "<img src=x onerror=alert(1)>"}
        )
        assert "<img" not in self._readable(out)
        assert "&lt;img" in out

    def test_the_rendered_block_keeps_its_shape(self):
        from plane.utils.template_blocks import render_blocks

        blocks = [{"type": "html", "kind": "html"}]
        data = {"0": {"html": self.SOURCE, "caption": "A flow"}}
        html = render_blocks(blocks, data)

        assert 'data-block-kind="htmlBlock"' in html
        assert self._readable(html) == "<p>A flow</p>"
        # The source stays in the block, where the editor reads it.
        assert data["0"]["html"] == self.SOURCE
        assert BeautifulSoup(html, "html.parser").find("div")["data-block-data"]

    def test_an_empty_block_still_says_none(self):
        from plane.utils.template_blocks import _render_html_block

        assert _render_html_block({"type": "html", "kind": "html"}, {"html": ""}) == "<p>None.</p>"
        assert _render_html_block({"type": "html", "kind": "html"}, {}) == "<p>None.</p>"


@pytest.mark.unit
class TestAnchorIdSanitizer:
    """Card/row/field ids are the stable anchor targets; they must round-trip."""

    def test_card_row_and_field_ids_survive(self):
        html = (
            '<section data-template-section="true" data-section-id="reqs">'
            '<h3 data-card-id="R3">R3. Open the gate</h3>'
            '<table><tbody><tr data-field-key="refused_when"><th>Refused when</th>'
            "<td>before noon</td></tr></tbody></table>"
            "<table><thead><tr><th></th><th>Job</th></tr></thead><tbody>"
            '<tr data-row-id="T2"><td>T2</td><td>File a ticket</td></tr></tbody></table>'
            "</section>"
        )
        valid, _message, clean = validate_html_content(html)

        assert valid
        assert 'data-card-id="R3"' in clean
        assert 'data-field-key="refused_when"' in clean
        assert 'data-row-id="T2"' in clean
        assert "Open the gate" in clean
        assert "before noon" in clean

    def test_unknown_anchor_attribute_is_stripped(self):
        html = '<h3 data-card-id="R1" data-rogue="x">R1. Title</h3>'
        _valid, _message, clean = validate_html_content(html)
        assert 'data-card-id="R1"' in clean
        assert "data-rogue" not in clean
