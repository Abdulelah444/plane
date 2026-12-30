# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Long-text Markdown rendering, outline/section lookup and cursor paging."""

import json
import math

import pytest

from plane.utils.copilot_text import (
    current_result_cap,
    markdown_of_html,
    outline_of,
    page_into,
    result_cap,
    serialize_tool_result,
)
from plane.utils.content_validator import validate_html_content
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


def _card(card_id: str, title: str, fields: list[tuple[str, str, str]]) -> str:
    """One typed-template card: ``data-card-id`` beside a fields table."""
    rows = "".join(f'<tr data-field-key="{key}"><th>{label}</th><td>{value}</td></tr>' for key, label, value in fields)
    return f'<h3 data-card-id="{card_id}">{card_id}. {title}</h3><table><tbody>{rows}</tbody></table>'


def _records_document(fill: bool) -> str:
    """The shape template fill 6/9 read: a card with a table inside its cell.

    ``fill=False`` is OWNIT-132's Requests before it was filled: three cards,
    five labeled fields each, and no values. ``fill=True`` is the same cards
    filled correctly, the inner table complete.
    """
    inner = (
        "<table><thead><tr><th>Field</th><th>Meaning</th><th>Required</th><th>Can change later</th></tr></thead>"
        "<tbody>"
        + (
            "<tr><td>id</td><td>server</td><td>yes</td><td>no</td></tr>"
            "<tr><td>name</td><td>client</td><td>yes</td><td>yes</td></tr>"
            if fill
            else ""
        )
        + "</tbody></table>"
    )
    value = "see below" if fill else ""
    cards = "".join(
        _card(
            f"R{index}",
            f"Request {index}",
            [
                ("name", "Name", f"Request {index} received" if fill else ""),
                ("fields", "Fields", inner),
                ("notes", "Notes", value),
                ("owner", "Owner", "the server" if fill else ""),
                ("when", "When", "on create" if fill else ""),
            ],
        )
        for index in (1, 2, 3)
    )
    return f"<h2>Requests</h2>{cards}"


@pytest.mark.unit
class TestTablesInsideCards:
    """A table inside a card cell reads as its own rows, never joined or doubled."""

    RECORDS = (
        "<h2>Records</h2>"
        '<h3 data-card-id="R1">R1. Create</h3>'
        "<table><tbody>"
        '<tr data-field-key="name"><th>Name</th><td>Create invoice</td></tr>'
        '<tr data-field-key="fields"><th>Fields</th><td><table>'
        "<thead><tr><th>Field</th><th>Meaning</th><th>Required</th><th>Can change later</th></tr></thead>"
        "<tbody><tr><td>id</td><td>server</td><td>yes</td><td>no</td></tr></tbody>"
        "</table></td></tr>"
        "</tbody></table>"
    )

    def test_a_nested_table_reads_as_its_own_rows(self):
        markdown = markdown_of_html(self.RECORDS)
        # The outer table keeps its own two rows, the inner header is gone from
        # the outer header line (it never was part of it).
        assert "| Name | Create invoice |" in markdown
        assert "| Fields | Field: id; Meaning: server; Required: yes; Can change later: no |" in markdown
        # Nothing is joined into one word.
        assert "idserveryesno" not in markdown
        assert "FieldMeaningRequired" not in markdown
        # The inner rows are not repeated as rows of the outer table.
        assert "| Field | Meaning | Required | Can change later |" not in markdown
        assert "| id | server | yes | no |" not in markdown
        outer_rows = [line for line in markdown.splitlines() if line.startswith("| ") and "---" not in line]
        assert len(outer_rows) == 2  # the outer table's two rows, never the inner ones

    def test_several_inner_rows_are_one_per_line_in_the_cell(self):
        inner = "<table><thead><tr><th>Field</th><th>Meaning</th></tr></thead><tbody>"
        inner += "<tr><td>id</td><td>server</td></tr><tr><td>name</td><td>client</td></tr></tbody></table>"
        markdown = markdown_of_html(
            f'<h2>Cards</h2><h3 data-card-id="R1">R1. T</h3><table><tbody><tr><td>{inner}</td></tr></tbody></table>'
        )
        assert "Field: id; Meaning: server<br>Field: name; Meaning: client" in markdown

    def test_an_inner_table_with_only_a_header_has_no_rows(self):
        inner = "<table><thead><tr><th>Field</th><th>Meaning</th></tr></thead><tbody></tbody></table>"
        markdown = markdown_of_html(
            f"<h2>Cards</h2><table><tbody><tr><td>Fields</td><td>{inner}</td></tr></tbody></table>"
        )
        assert "| Fields |  |" in markdown
        assert "Field:" not in markdown

    def test_a_row_of_an_inner_table_is_never_an_outer_row(self):
        # Regression: find_all("tr") used to walk into nested tables. The outer
        # table has exactly one row; a nested table's header must not become
        # the outer table's header.
        markdown = markdown_of_html(self.RECORDS)
        # Header, separator and the outer data rows only: the inner table's
        # rows are never rows of the outer one.
        table_lines = [line for line in markdown.splitlines() if line.startswith("| ")]
        assert len(table_lines) == 3  # header, row 1, row 2: the separator starts "| -"
        assert markdown.count("Field: id") == 1

    def test_an_inner_cell_keeps_its_pipe_escaped(self):
        inner = "<table><thead><tr><th>Field</th><th>Meaning</th></tr></thead>"
        inner += "<tbody><tr><td>a|b</td><td>x</td></tr></tbody></table>"
        markdown = markdown_of_html(f"<h2>Cards</h2><table><tbody><tr><td>{inner}</td></tr></tbody></table>")
        assert "Field: a\\|b; Meaning: x" in markdown
        assert "a|b" not in markdown

    def test_blocks_in_a_cell_do_not_run_together(self):
        cell = "<p>First point.</p><p>Second point.</p><ul><li>One</li><li>Two</li></ul>"
        markdown = markdown_of_html(
            f"<h2>Cards</h2><table><tbody><tr><th>Notes</th><td>{cell}</td></tr></tbody></table>"
        )
        assert "| Notes |" in markdown
        row = markdown.splitlines()[2]
        assert "First point." in row and "Second point." in row
        assert "- One" in row and "- Two" in row
        assert "point.Second" not in row and "Two" in row
        # Words from two blocks are separated by a break marker, not glue.
        assert "First point.<br>Second point." in row

    def test_the_section_splitter_still_splits_a_document_with_inner_tables(self):
        text = markdown_of_html(_records_document(fill=True) + "<h2>Next</h2><p>tail</p>")
        assert "## Requests" in text
        outline = outline_of(text)
        # A card's own "### R1. …" heading is a section too, and must not break
        # the parent section or its paging.
        assert [entry["name"] for entry in outline] == [
            "Requests",
            "R1. Request 1",
            "R2. Request 2",
            "R3. Request 3",
            "Next",
        ]
        assert [entry["level"] for entry in outline] == [2, 3, 3, 3, 2]


@pytest.mark.unit
class TestOrdinaryTablesAreUnchanged:
    """Ordinary tables render exactly as they did before nested-table handling.

    Every expected string here was captured from the renderer as it was before
    this change (6/9) and re-checked against it: a table with one value per
    cell, row ids, ragged rows, images, an empty cell and a card cell with one
    value are all byte-for-byte the same. Only a cell that holds several blocks
    (a list, two paragraphs, an inner table) changed — its words used to run
    together.
    """

    def test_a_plain_table(self):
        markdown = markdown_of_html(
            "<h2>T</h2><table><thead><tr><th>Name</th><th>Job</th></tr></thead>"
            "<tbody><tr><td>T1</td><td>Ship it</td></tr></tbody></table>"
        )
        assert markdown == "## T\n\n| Name | Job |\n| --- | --- |\n| T1 | Ship it |"

    def test_a_table_with_row_ids(self):
        markdown = markdown_of_html(
            '<table><thead><tr><th class="row-id"></th><th>Job</th></tr></thead><tbody>'
            '<tr data-row-id="T1"><td>T1</td><td>File a|ticket</td></tr></tbody></table>'
        )
        assert markdown == "|  | Job |\n| --- | --- |\n| T1 | File a\\|ticket |"

    def test_a_card_cell_with_one_value_is_unchanged(self):
        markdown = markdown_of_html(
            '<h3 data-card-id="R1">R1. T</h3><table><tbody><tr data-field-key="name"><th>Name</th>'
            "<td>Create invoice</td></tr></tbody></table>"
        )
        assert markdown == "### R1. T\n\n| Name | Create invoice |\n| --- | --- |"

    def test_an_image_in_a_cell(self):
        markdown = markdown_of_html('<table><tr><th>Pic</th><td><img alt="a"/></td></tr></table>')
        assert markdown == "| Pic | ![a] |\n| --- | --- |"

    def test_an_empty_body_cell(self):
        markdown = markdown_of_html("<table><tr><th>A</th><th>B</th></tr><tr><td></td><td>x</td></tr></table>")
        assert markdown == "| A | B |\n| --- | --- |\n|  | x |"

    def test_a_headless_table_and_ragged_rows(self):
        markdown = markdown_of_html("<table><tr><td>a</td><td>b</td></tr><tr><td>c</td></tr></table>")
        assert markdown == "| a | b |\n| --- | --- |\n| c |  |"

    def test_blocks_in_a_cell_are_separated_not_glued(self):
        # Before nested-table handling a list and two paragraphs ran together
        # ("OneTwo", "First point.Second point."). Their words are now separated
        # by the same ``<br>`` an inner table's rows use, nothing else changes.
        markdown = markdown_of_html("<table><tr><th>Items</th><td><ul><li>One</li><li>Two</li></ul></td></tr></table>")
        assert markdown == "| Items | - One<br>- Two |\n| --- | --- |"
        markdown = markdown_of_html(
            "<table><tr><th>Notes</th><td><p>First point.</p><p>Second point.</p></td></tr></table>"
        )
        assert markdown == "| Notes | First point.<br>Second point. |\n| --- | --- |"


@pytest.mark.unit
class TestBlankValues:
    """``blank_values``: a section can be non-empty and still have blanks."""

    def test_blank_cards_report_their_blanks_and_are_not_empty(self):
        html = _records_document(fill=False)
        outline = outline_of(markdown_of_html(html), html=html)
        requests = next(entry for entry in outline if entry["name"] == "Requests")
        # Three cards x five fields with no value.
        assert requests["blank_values"] == 15
        assert requests["empty"] is False
        # Each card reports its own five blanks too.
        assert [entry.get("blank_values") for entry in outline[1:]] == [5, 5, 5]

    def test_filled_cards_have_no_blank_values(self):
        html = _records_document(fill=True)
        outline = outline_of(markdown_of_html(html), html=html)
        requests = next(entry for entry in outline if entry["name"] == "Requests")
        assert "blank_values" not in requests
        assert requests["empty"] is False
        assert all("blank_values" not in entry for entry in outline)

    def test_an_open_marker_is_not_blank(self):
        cards = _card(
            "R1",
            "Request",
            [
                ("name", "Name", '<span data-open="true"><strong>OPEN</strong> — who owns it?</span>'),
                ("notes", "Notes", ""),
            ],
        )
        html = f"<h2>Requests</h2>{cards}"
        outline = outline_of(markdown_of_html(html), html=html)
        assert outline[0]["blank_values"] == 1

    def test_an_empty_open_marker_is_blank_like_the_renderer_says(self):
        # ``{"open": ""}`` is blank to the template renderer; the reader agrees.
        cards = _card("R1", "T", [("name", "Name", '<span data-open="true"><strong>OPEN</strong> — </span>')])
        html = f"<h2>Requests</h2>{cards}"
        assert outline_of(markdown_of_html(html), html=html)[0]["blank_values"] == 1

    def test_an_open_marker_is_not_blank_after_a_save(self):
        # A save sanitizes the document; the marker's attribute survives, and an
        # answered OPEN is still an answer rather than a blank.
        cards = _card(
            "R1",
            "Request",
            [
                ("name", "Name", '<span data-open="true"><strong>OPEN</strong> — who owns it?</span>'),
                ("notes", "Notes", ""),
            ],
        )
        _valid, _message, html = validate_html_content(f"<h2>Requests</h2>{cards}")
        assert 'data-open="true"' in html
        outline = outline_of(markdown_of_html(html), html=html)
        assert outline[0]["blank_values"] == 1

    def test_an_empty_open_marker_is_still_blank_after_a_save(self):
        cards = _card("R1", "T", [("name", "Name", '<span data-open="true"><strong>OPEN</strong> — </span>')])
        _valid, _message, html = validate_html_content(f"<h2>Requests</h2>{cards}")
        assert 'data-open="true"' in html
        assert outline_of(markdown_of_html(html), html=html)[0]["blank_values"] == 1

    def test_a_list_field_with_no_items_is_blank(self):
        cards = (
            '<h3 data-card-id="R1">R1. T</h3><table><tbody>'
            '<tr data-field-key="steps"><th>Steps</th><td><ul></ul></td></tr>'
            "</tbody></table>"
        )
        html = f"<h2>Requests</h2>{cards}"
        assert outline_of(markdown_of_html(html), html=html)[0]["blank_values"] == 1

    def test_an_ordinary_table_counts_its_empty_body_cells(self):
        table = (
            "<table><thead><tr><th>Name</th><th>Owner</th><th>When</th></tr></thead><tbody>"
            "<tr><td>a</td><td></td><td>x</td></tr>"
            "<tr><td>b</td><td>c</td><td></td></tr></tbody></table>"
        )
        html = f"<h2>Plan</h2>{table}"
        outline = outline_of(markdown_of_html(html), html=html)
        assert outline[0]["blank_values"] == 2
        assert outline[0]["empty"] is False

    def test_a_field_row_with_a_blank_inner_table_counts_one_blank(self):
        inner = "<table><thead><tr><th>Field</th><th>Meaning</th></tr></thead><tbody></tbody></table>"
        cards = (
            f'<h3 data-card-id="R1">R1. T</h3><table><tbody><tr data-field-key="fields"><th>Fields</th>'
            f"<td>{inner}</td></tr></tbody></table>"
        )
        html = f"<h2>Requests</h2>{cards}"
        assert outline_of(markdown_of_html(html), html=html)[0]["blank_values"] == 1

    def test_blanks_in_an_outer_cell_with_an_inner_table_are_not_double_counted(self):
        # Only the label-and-value row with an empty value counts, and an empty
        # cell of the outer table is one blank, not one per inner row.
        inner = (
            "<table><thead><tr><th>Field</th><th>Meaning</th></tr></thead>"
            "<tbody><tr><td>id</td><td>s</td></tr></tbody></table>"
        )
        cards = (
            '<h3 data-card-id="R1">R1. T</h3><table><tbody>'
            f'<tr data-field-key="fields"><th>Fields</th><td>{inner}</td></tr>'
            '<tr data-field-key="owner"><th>Owner</th><td></td></tr>'
            "</tbody></table>"
        )
        html = f"<h2>Requests</h2>{cards}"
        assert outline_of(markdown_of_html(html), html=html)[0]["blank_values"] == 1

    def test_markdown_only_counts_value_cells_carefully(self):
        # Without the HTML, the Markdown's own table rows are what is counted.
        markdown = "## Plan\n\n| Name | Owner |\n| --- | --- |\n| a |  |\n| b | c |\n"
        assert outline_of(markdown)[0]["blank_values"] == 1
        # The separator and header rows are never blank values.
        assert outline_of("## Plan\n\n| Name | Owner |\n| --- | --- |\n|  |  |\n")[0]["blank_values"] == 1
        # A label-only card row reads as one blank field, not one per label.
        assert (
            outline_of("## Plan\n\n| **Name** | **Owner** |\n| --- | --- |\n| **Name** |  |\n")[0]["blank_values"] == 1
        )

    def test_paging_passes_blank_values_through(self):
        html = _records_document(fill=False)
        result = page_into(
            {"identifier": "OWNIT-132"},
            markdown_of_html(html),
            "description_text",
            section="Requests",
            cap=2000,
            html=html,
        )
        assert result["section_name"] == "Requests"
        assert "R1. Request 1" in result["description_text"]
        assert result["outline"][0]["blank_values"] == 15
        assert result["outline"][0]["empty"] is False

    def test_reading_by_section_id_and_paging_with_a_cursor_work_with_inner_tables(self):
        html = _records_document(fill=True)
        markdown = markdown_of_html(html) + "\n\n## Next\n\n" + ("word " * 3000)
        by_id = page_into({}, markdown, "text", section="h1", cap=20_000, html=html)
        assert by_id["section_name"] == "Requests"
        assert "Field: id; Meaning: server" in by_id["text"]

        first = page_into({}, markdown, "text", section="h1", cap=2000, html=html)
        pieces = [first["text"]]
        cursor = first["cursor"]
        while cursor:
            page = page_into({}, markdown, "text", cursor=cursor, cap=2000, html=html)
            assert page.get("error") is None
            pieces.append(page["text"])
            cursor = page["cursor"]
        start = markdown.index("## Requests")
        end = markdown.index("## Next")
        assert "".join(pieces) == markdown[start:end]

    def test_a_page_does_not_claim_blanks_it_did_not_return(self):
        # A long Requests section paged by cursor: a card fully paged out is not
        # reported as a blank on the page that does not hold it.
        html = _records_document(fill=False)
        holder = _card("R9", "After", [("a", "A", "x" * 4000), ("b", "B", "")])
        full_html = html + holder
        markdown = markdown_of_html(full_html)
        first = page_into({}, markdown, "text", section="Requests", cap=1200, html=full_html)
        assert first["truncated"] is True
        assert "blank_values" in first["outline"][0]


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

    def test_result_cap_follows_the_model_context_size(self):
        from types import SimpleNamespace

        # No explicit setting: the cap is derived from the model's window, not a
        # flat constant, so a small model gets a small page and a large model a
        # large one.
        small = SimpleNamespace(model="gpt-4", context_window=8_192)
        large = SimpleNamespace(model="gpt-4.1", context_window=1_000_000)
        assert current_result_cap(small) < current_result_cap(large)
        assert current_result_cap(small) != current_result_cap(large)

    def test_an_explicit_per_provider_cap_overrides_the_model_default(self):
        from types import SimpleNamespace

        provider = SimpleNamespace(model="gpt-4.1", context_window=1_000_000, max_result_chars=7_654)
        assert current_result_cap(provider) == 7_654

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


@pytest.mark.unit
class TestOutlinePagingWithManyHeadings:
    """A document with many headings is fully readable through serialize_tool_result.

    The outline on a page is bounded to a share of the cap so the text keeps a
    useful share of every page; the rest of the outline is reached through
    ``outline_cursor``, and ``outline_total`` states how many headings there are.
    """

    def _doc(self, headings, body=400):
        return (
            "\n\n".join(
                f"## Heading number {i}\n\nBODY{i:05d}# " + "w " * (body // 2) for i in range(headings)
            )
            + "\nLASTLINE"
        )

    def _cap(self, window):
        from plane.utils.ai_provider import ResolvedAIProvider
        from plane.utils.copilot_text import current_result_cap

        provider = ResolvedAIProvider(
            api_key="k", base_url="https://x/v1", model="m", label="l", source="user", context_window=window
        )
        return current_result_cap(provider)

    def _read_all(self, text, cap):
        """Page the text through serialize_tool_result; return the text and page count."""
        got = []
        pages = 0
        cursor = None
        while True:
            pages += 1
            assert pages < 1000, "paging never ended"
            result = page_into({"name": "f.md"}, text, "text", cursor=cursor, cap=cap)
            sent = json.loads(serialize_tool_result(result, cap))
            assert sent.get("error") is None, sent.get("error")
            assert len(json.dumps(sent)) <= cap
            got.append(sent.get("text") or "")
            cursor = sent.get("cursor")
            if not cursor:
                break
        return "".join(got), pages

    @pytest.mark.parametrize(
        "window,headings",
        [
            (8_192, 25),
            (8_192, 50),
            (16_000, 100),
            (32_000, 250),
            (128_000, 1_000),
            (200_000, 1_000),
            (8_192, 1_000),
            (16_000, 1_000),
            (32_000, 1_000),
        ],
    )
    def test_every_heading_is_readable_to_the_last_line(self, window, headings):
        cap = self._cap(window)
        text = self._doc(headings)
        full, pages = self._read_all(text, cap)

        reached = sum(f"BODY{i:05d}#" in full for i in range(headings))
        assert reached == headings
        assert "LASTLINE" in full
        # A useful share of text per page: at most two pages per cap of text.
        limit = math.ceil(len(text) / (cap / 2)) + 2
        assert pages <= limit, (pages, limit)

    def test_the_outline_states_the_total_and_outline_cursor_reaches_every_heading(self):
        cap = self._cap(8_192)
        text = self._doc(1_000)

        def fetch(cursor=None):
            result = page_into({"name": "f.md"}, text, "text", cursor=cursor, cap=cap)
            return json.loads(serialize_tool_result(result, cap))

        first = fetch()
        assert first["outline_total"] == 1_000
        assert first["outline_truncated"] is True
        assert first["outline_cursor"]
        ids = [entry["id"] for entry in first["outline"]]

        cursor = first["outline_cursor"]
        pages = 0
        while cursor:
            pages += 1
            assert pages < 500, "outline paging never ended"
            page = fetch(cursor)
            assert page.get("error") is None, page.get("error")
            assert page["outline_total"] == 1_000
            ids.extend(entry["id"] for entry in page["outline"])
            cursor = page.get("outline_cursor")
        # Every heading, in document order, reached through the outline cursor.
        assert ids == [f"h{i + 1}" for i in range(1_000)]
