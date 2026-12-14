# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Tests for copilot section rendering and its HTML round-trip.

The ``ai-section`` node is stored inside work item descriptions, which are
sanitized through an nh3 allowlist on every save. If the tag or one of its
attributes is missing from that allowlist, section identity is silently
dropped — the highest-risk failure mode of the feature.
"""

import json

import pytest

from plane.utils.ai_sections import (
    SectionGenerationError,
    generate_sections,
    markdown_to_html,
    markdown_to_prosemirror,
)
from plane.utils.content_validator import validate_html_content

SECTION_HTML = (
    '<ai-section data-section-key="api-design" data-template-version="v1" '
    'data-status="generated" data-section-name="API design">'
    "<h2>API design</h2><p>POST /v1/things</p></ai-section>"
)


@pytest.mark.unit
class TestSectionSanitizerRoundTrip:
    def test_ai_section_tag_survives_sanitization(self):
        is_valid, error, clean = validate_html_content(SECTION_HTML)

        assert is_valid is True
        assert error is None
        assert "<ai-section" in clean
        assert "</ai-section>" in clean

    @pytest.mark.parametrize(
        "attribute",
        ["data-section-key", "data-template-version", "data-status", "data-section-name"],
    )
    def test_every_section_attribute_survives(self, attribute):
        """nh3 has no data-* wildcard: each attribute must be listed explicitly."""
        _, _, clean = validate_html_content(SECTION_HTML)

        assert attribute in clean

    def test_section_key_value_is_preserved(self):
        _, _, clean = validate_html_content(SECTION_HTML)

        assert 'data-section-key="api-design"' in clean

    def test_section_content_is_preserved(self):
        _, _, clean = validate_html_content(SECTION_HTML)

        assert "<h2>API design</h2>" in clean
        assert "<p>POST /v1/things</p>" in clean

    def test_layout_attribute_survives(self):
        """The editor serializes ``data-layout`` so a section knows where it lives."""
        html = SECTION_HTML.replace('data-status="generated"', 'data-status="generated" data-layout="issue"')

        _, _, clean = validate_html_content(html)

        assert 'data-layout="issue"' in clean

    def test_every_editor_attribute_is_allowlisted(self):
        """Guards the editor/API contract for section attributes.

        The editor writes these exact names (see
        ``packages/editor/src/extensions/ai-section/types.ts``); anything
        missing here is stripped on the next save, silently.
        """
        from plane.utils.content_validator import ATTRIBUTES

        editor_attributes = {
            "data-section-key",
            "data-section-name",
            "data-template-version",
            "data-status",
            "data-layout",
        }

        missing = editor_attributes - set(ATTRIBUTES["ai-section"])

        assert missing == set(), f"Attributes the editor writes but the API strips: {sorted(missing)}"


@pytest.mark.unit
class TestMarkdownToHtml:
    def test_paragraph_and_inline_formatting(self):
        html = markdown_to_html("A **bold** word and `code`.")

        assert "<p>" in html
        assert "<strong>bold</strong>" in html
        assert "<code>code</code>" in html

    def test_headings_map_to_levels(self):
        html = markdown_to_html("## Sub\n\n### Deeper")

        assert "<h2>Sub</h2>" in html
        assert "<h3>Deeper</h3>" in html

    def test_bullet_and_ordered_lists(self):
        html = markdown_to_html("- alpha\n- beta\n\n1. first\n2. second")

        assert "<ul>" in html and "<li>" in html
        assert "<ol>" in html
        # Lists must be closed, or the browser nests everything that follows.
        assert html.count("</ul>") == 1
        assert html.count("</ol>") == 1

    def test_code_block_is_escaped(self):
        html = markdown_to_html("```\nif (a < b && c) {}\n```")

        assert "<pre><code>" in html
        assert "&lt;" in html and "&amp;&amp;" in html
        # Raw angle brackets would be parsed as HTML.
        assert "< b" not in html

    def test_script_tags_in_source_are_escaped_not_executed(self):
        html = markdown_to_html("Hello <script>alert(1)</script>")

        assert "<script>" not in html
        assert "&lt;script&gt;" in html

    def test_empty_markdown_produces_no_blocks(self):
        assert markdown_to_html("") == ""


@pytest.mark.unit
class TestMarkdownToProseMirror:
    def test_output_is_a_valid_doc_node(self):
        doc = markdown_to_prosemirror("# Title\n\nBody text.")

        assert doc["type"] == "doc"
        assert isinstance(doc["content"], list)
        assert doc["content"][0]["type"] == "heading"
        assert doc["content"][0]["attrs"]["level"] == 1
        assert doc["content"][1]["type"] == "paragraph"

    def test_heading_levels_are_clamped(self):
        """A model can emit ####### ; ProseMirror only has levels 1-6."""
        doc = markdown_to_prosemirror("####### Overflow")

        assert doc["content"][0]["attrs"]["level"] == 6

    def test_lists_use_expected_node_types(self):
        doc = markdown_to_prosemirror("- a\n\n1. b")

        types = [node["type"] for node in doc["content"]]
        assert "bulletList" in types
        assert "orderedList" in types

    def test_empty_markdown_yields_empty_paragraph(self):
        doc = markdown_to_prosemirror("")

        assert doc["content"] == [{"type": "paragraph"}]

    def test_doc_is_json_serializable(self):
        """It is stored in a JSONField, so it must round-trip through JSON."""
        doc = markdown_to_prosemirror("## A\n\n- b")

        assert json.loads(json.dumps(doc)) == doc


@pytest.mark.unit
class TestGenerateSectionsValidation:
    def test_empty_source_is_rejected(self):
        with pytest.raises(SectionGenerationError) as excinfo:
            generate_sections(provider=None, sections=[{"key": "a"}], source="   ")

        assert excinfo.value.code == "empty_source"

    def test_empty_template_is_rejected(self):
        with pytest.raises(SectionGenerationError) as excinfo:
            generate_sections(provider=None, sections=[], source="some document")

        assert excinfo.value.code == "empty_template"
