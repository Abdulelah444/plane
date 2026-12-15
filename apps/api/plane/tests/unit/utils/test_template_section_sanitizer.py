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
