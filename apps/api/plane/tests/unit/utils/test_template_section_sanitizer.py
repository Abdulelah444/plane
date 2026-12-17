# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The template-section node round-trips the sanitizer; legacy data-hint is stripped."""

import importlib

import pytest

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
        html = '<div data-block="true" data-block-kind="htmlBlock"><script>alert(1)</script><p>x</p></div>'
        valid, _message, clean = validate_html_content(html)

        assert valid
        assert "<script" not in clean
        assert "alert(1)" not in clean


@pytest.mark.unit
class TestAnchorIdSanitizer:
    """Card/row/field ids are the stable anchor targets; they must round-trip."""

    def test_card_row_and_field_ids_survive(self):
        html = (
            '<section data-template-section="true" data-section-id="reqs">'
            '<h3 data-card-id="R3">R3. Open the gate</h3>'
            '<table><tbody><tr data-field-key="refused_when"><th>Refused when</th>'
            "<td>before noon</td></tr></tbody></table>"
            '<table><thead><tr><th></th><th>Job</th></tr></thead><tbody>'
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
