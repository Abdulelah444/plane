# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Long-text Markdown rendering, outline/section lookup and cursor paging."""

import json

import pytest

from plane.utils.copilot_text import (
    markdown_of_html,
    outline_of,
    page_into,
    result_cap,
    serialize_tool_result,
)
from plane.utils.source_extraction import extract_text


@pytest.mark.unit
class TestCopilotMarkdown:
    def test_headings_tables_and_lists_become_markdown(self):
        html = (
            "<h2><strong>Tasks</strong></h2>"
            "<table><tr><th>Name</th></tr><tr><td>Ship it</td></tr></table>"
            "<ul><li>One</li><li>Two</li></ul>"
            "<script>alert(1)</script>"
        )
        markdown = markdown_of_html(html)
        assert "## Tasks" in markdown
        assert "| Name |" in markdown and "| Ship it |" in markdown
        assert "- One" in markdown
        assert "<h2" not in markdown and "<table" not in markdown
        assert "alert(1)" not in markdown

    def test_outline_lists_every_heading_with_its_size(self):
        markdown = markdown_of_html("<h2>Overview</h2><p>Context.</p><h2>Tasks</h2><p>Do it.</p>")
        outline = outline_of(markdown)
        assert [entry["name"] for entry in outline] == ["Overview", "Tasks"]
        assert all(entry["size"] > 0 for entry in outline)

    def test_outline_assigns_unique_ids_and_empty_flag(self):
        # The first "Tasks" heading has nothing under it; the second holds the tasks.
        markdown = markdown_of_html("<h2>Tasks</h2><h2>Tasks</h2><ul><li>One</li><li>Two</li></ul>")
        outline = outline_of(markdown)
        assert [entry["id"] for entry in outline] == ["h1", "h2"]
        assert [entry["name"] for entry in outline] == ["Tasks", "Tasks"]
        assert outline[0]["empty"] is True
        assert outline[1]["empty"] is False
        assert outline[0]["level"] == 2 and outline[1]["level"] == 2

    def test_an_empty_heading_is_only_flagged_when_no_content(self):
        markdown = markdown_of_html("<h2>Overview</h2><p>Context.</p>")
        outline = outline_of(markdown)
        assert outline[0]["empty"] is False

    def test_html_file_extraction_emits_markdown_headings(self):
        text, _ = extract_text(name="plan.html", data=b"<html><body><h2>Tasks</h2><p>Do it.</p></body></html>")
        assert text.startswith("## Tasks")
        assert [entry["name"] for entry in outline_of(text)] == ["Tasks"]

    def test_description_still_drops_script_and_template(self):
        # Work item descriptions must keep dropping scripts and templates; only
        # HTML *files* recover that hidden content (see source_extraction).
        markdown = markdown_of_html(
            "<h2>Tasks</h2><p>Do it</p><script>alert(1)</script><template><p>hidden</p></template>"
        )
        assert "Do it" in markdown
        assert "alert(1)" not in markdown
        assert "hidden" not in markdown


@pytest.mark.unit
class TestVisualBlocksReadAsText:
    """A visual must never come back to a reader as its own source."""

    SOURCE = '<div class="chart"><button onclick="go()">Next</button></div>'

    @staticmethod
    def _block(data: str, fallback: str = "") -> str:
        escaped = data.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
        return (
            f'<div data-block="true" data-block-kind="htmlBlock" data-block-id="blk-1" '
            f'data-block-data="{escaped}">{fallback}</div>'
        )

    def test_an_old_block_with_nothing_readable_reads_as_the_placeholder(self):
        markdown = markdown_of_html(self._block('{"kind": "htmlBlock", "html": "x"}'))
        assert markdown == "an embedded HTML visual"

    def test_an_old_block_stored_source_only_drops_it(self):
        # The old insert_html_block shape: source in the payload, no fallback.
        payload = json.dumps({"kind": "htmlBlock", "html": self.SOURCE})
        escaped = payload.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
        markdown = markdown_of_html(
            f'<div data-block="true" data-block-kind="htmlBlock" data-block-id="blk-1" '
            f'data-block-data="{escaped}"><div class="data-block-fallback"></div></div>'
        )
        assert "onclick" not in markdown
        assert "class=" not in markdown
        assert markdown == "an embedded HTML visual"

    def test_children_that_echo_the_payload_are_replaced(self):
        payload = json.dumps({"kind": "htmlBlock", "html": self.SOURCE})
        escaped = payload.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
        child_source = self.SOURCE.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        markdown = markdown_of_html(
            f'<div data-block="true" data-block-kind="htmlBlock" data-block-id="blk-1" '
            f'data-block-data="{escaped}"><pre><code>{child_source}</code></pre></div>'
        )
        assert "onclick" not in markdown
        assert markdown == "an embedded HTML visual"

    def test_a_caption_is_what_the_reader_gets(self):
        markdown = markdown_of_html(self._block('{"kind": "htmlBlock", "html": "x", "caption": "Signup flow"}'))
        assert markdown == "Signup flow"

    def test_the_editors_own_fallback_is_left_alone(self):
        # The editor writes the caption as children; those already read, so the
        # block keeps its structure and prose around it is untouched.
        html = f"<p>Before.</p>{self._block('{{}}', '<p>A flow</p>')}<p>After.</p>"
        markdown = markdown_of_html(html)
        assert "Before." in markdown
        assert "A flow" in markdown
        assert "After." in markdown

    def test_a_work_item_description_reads_as_prose_and_a_summary(self):
        # The read_work_item contract: text, not source.
        description = "<h2>What it is</h2><p>Membership.</p>" + self._block(
            '{"kind": "htmlBlock", "html": "x", "caption": "Renewal flow"}'
        )
        markdown = markdown_of_html(description)
        assert "## What it is" in markdown
        assert "Membership." in markdown
        assert "Renewal flow" in markdown
        assert "data-block" not in markdown
        assert "onclick" not in markdown
        assert markdown.count("Renewal flow") == 1

    def _source_escaped(self) -> str:
        return self.SOURCE.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


@pytest.mark.unit
class TestCopilotPaging:
    def _long_description(self):
        return "<h2>Background</h2><p>" + ("word " * 6000) + "</p><h2>Tasks</h2><ul><li>Create the folder</li></ul>"

    def test_a_long_document_pages_with_cursor_and_outline(self):
        markdown = markdown_of_html(self._long_description())
        first = page_into({"identifier": "DEMO-1"}, markdown, "description_text", cap=2000)
        assert first["outline"][0]["name"] == "Background"
        assert "Tasks" in [entry["name"] for entry in first["outline"]]
        assert first["truncated"] is True
        assert first["cursor"]
        assert first["total_size"] == len(markdown)
        assert len(serialize_tool_result(first, 2000)) <= 2000

        rest = []
        cursor = first["cursor"]
        while cursor:
            page = page_into(
                {"identifier": "DEMO-1"},
                markdown,
                "description_text",
                cursor=cursor,
                cap=2000,
            )
            rest.append(page["description_text"])
            cursor = page["cursor"]
        assert first["description_text"] + "".join(rest) == markdown

    def test_a_section_can_be_fetched_by_heading_name(self):
        markdown = markdown_of_html(self._long_description())
        result = page_into(
            {"identifier": "DEMO-1"},
            markdown,
            "description_text",
            section="Tasks",
            cap=2000,
        )
        assert "Create the folder" in result["description_text"]
        assert "word word" not in result["description_text"]
        assert result["truncated"] is False
        assert result["cursor"] is None

    def test_paging_a_section_by_id_survives_duplicate_headings(self):
        # Two "Tasks" headings: the first empty, the second long. Paging the
        # second by id must advance and never report an invalid cursor.
        markdown = markdown_of_html(
            "<h2>Tasks</h2><h2>Tasks</h2><p>" + ("word " * 6000) + "</p><h2>End</h2><p>tail</p>"
        )
        first = page_into({"identifier": "DEMO-2"}, markdown, "description_text", section="h2", cap=2000)
        assert first["section"] == "h2"
        assert first["truncated"] is True
        assert first["cursor"]

        pieces = [first["description_text"]]
        cursor = first["cursor"]
        while cursor:
            page = page_into(
                {"identifier": "DEMO-2"},
                markdown,
                "description_text",
                cursor=cursor,
                cap=2000,
            )
            assert "Invalid cursor" not in page.get("error", "")
            assert page.get("error") is None
            pieces.append(page["description_text"])
            cursor = page["cursor"]
        # The section is everything from the second "## Tasks" up to "## End".
        first_heading = markdown.index("## Tasks")
        second_heading = markdown.index("## Tasks", first_heading + 1)
        section_text = markdown[second_heading : markdown.index("## End")]
        assert "".join(pieces) == section_text

    def test_an_unknown_section_explains_and_lists_headings(self):
        markdown = markdown_of_html("<h2>Overview</h2><p>Only this.</p>")
        result = page_into({}, markdown, "text", section="Nope", cap=2000)
        assert "Nope" in result["error"]
        assert "Overview" in result["error"]

    def test_an_ambiguous_section_name_lists_matches_never_first(self):
        markdown = markdown_of_html("<h2>Tasks</h2><h2>Tasks</h2><ul><li>One</li><li>Two</li></ul>")
        result = page_into({}, markdown, "text", section="Tasks", cap=2000)
        assert result["truncated"] is False
        assert "ambiguous" in result["error"]
        assert "text" not in result
        matches = result["matches"]
        assert [m["id"] for m in matches] == ["h1", "h2"]
        assert matches[0]["empty"] is True and matches[1]["empty"] is False
        assert all(m["size"] >= 0 for m in matches)

    def test_a_section_can_be_fetched_by_id(self):
        markdown = markdown_of_html("<h2>Tasks</h2><h2>Tasks</h2><ul><li>Two</li></ul>")
        result = page_into({}, markdown, "text", section="h2", cap=2000)
        assert "Two" in result["text"]
        assert result["section"] == "h2"
        assert result["section_name"] == "Tasks"

    def test_an_unknown_id_lists_headings(self):
        markdown = markdown_of_html("<h2>Overview</h2><p>Only this.</p>")
        result = page_into({}, markdown, "text", section="h9", cap=2000)
        assert result["error"]
        assert "Overview" in result["error"]

    def test_result_cap_is_configurable(self):
        markdown = "x" * 5000
        with result_cap(300):
            result = page_into({}, markdown, "text")
        assert len(result["text"]) < 5000
        assert result["truncated"] is True
        assert len(serialize_tool_result(result, 300)) <= 300

    def test_serialization_never_cuts_json_mid_string(self):
        raw = serialize_tool_result({"outline": [{"name": "A", "size": 5}], "text": "y" * 5000}, 400)
        assert len(raw) <= 400
        assert isinstance(__import__("json").loads(raw), dict)

    def test_a_long_list_is_trimmed_not_replaced_by_an_envelope(self):
        import json as _json

        result = {"work_items": [{"id": str(i), "name": f"Item {i}"} for i in range(500)]}
        raw = serialize_tool_result(result, 2000)
        parsed = _json.loads(raw)
        assert len(raw) <= 2000
        # The list survives, trimmed, and the truncation is reported.
        assert "work_items" in parsed
        assert parsed["truncated"] is True
        assert 0 < len(parsed["work_items"]) < 500
        # No "too large" envelope replaced the list.
        assert "This result was larger" not in raw
