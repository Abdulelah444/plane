# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Free-text sections: model Markdown must become real editor nodes."""

import pytest

from plane.utils.markdown_free_text import markdown_to_editor_html


@pytest.mark.unit
class TestTables:
    def test_gfm_table_becomes_a_real_table(self):
        markdown = "| From | What it needs |\n| --- | --- |\n| Billing | invoices |\n| Auth | tokens |"
        html = markdown_to_editor_html(markdown)

        assert "<table>" in html
        assert "<th>From</th><th>What it needs</th>" in html
        assert "<td>Billing</td><td>invoices</td>" in html
        assert html.count("<tr>") == 3
        # The live bug: pipes survived as literal text.
        assert "|" not in html
        assert "---" not in html

    def test_alignment_row_is_consumed(self):
        markdown = "a | b\n:-- | --:\n1 | 2"
        html = markdown_to_editor_html(markdown)
        assert "<table>" in html
        assert not any("<p>a | b</p>" in html for _ in [0])

    def test_escaped_pipe_stays_in_one_cell(self):
        html = markdown_to_editor_html("| a\\|b |\n| --- |\n| c |")
        assert "<th>a|b</th>" in html

    def test_pipe_line_without_divider_is_paragraph(self):
        html = markdown_to_editor_html("just | a pipe in a sentence")
        assert html.startswith("<p>")
        assert "<table>" not in html


@pytest.mark.unit
class TestTaskLists:
    def test_unchecked_and_checked_items(self):
        html = markdown_to_editor_html("- [ ] first thing\n- [x] done thing")

        assert '<ul data-type="taskList">' in html
        assert html.count('data-type="taskItem"') == 2
        assert 'data-checked="false"' in html
        assert 'data-checked="true"' in html
        # Text sits in the same item as its box, not on a following line.
        assert "<li " in html and "<p>first thing</p>" in html
        assert html.index("first thing") < html.index("done thing")

    def test_task_list_ends_before_a_heading(self):
        html = markdown_to_editor_html("- [ ] a\n## Next\nBody")
        assert html.count('data-type="taskList"') == 1
        assert "<h3>Next</h3>" in html


@pytest.mark.unit
class TestHeadingsAndInline:
    def test_section_heading_repeated_by_the_model_is_dropped(self):
        html = markdown_to_editor_html("## Requests\nOne card per request.", section_heading="Requests")
        assert "<h3>" not in html
        assert "One card per request." in html

    def test_a_different_leading_heading_is_kept(self):
        html = markdown_to_editor_html("## Other\nBody", section_heading="Requests")
        assert "<h3>Other</h3>" in html

    def test_only_one_repeated_heading_is_dropped(self):
        html = markdown_to_editor_html("## Requests\n## Requests\nBody", section_heading="Requests")
        assert html.count("<h3>Requests</h3>") == 1

    def test_inline_emphasis_and_escaping(self):
        html = markdown_to_editor_html("**bold** and `code` and <script>x</script>")
        assert "<strong>bold</strong>" in html
        assert "<code>code</code>" in html
        assert "<script>" not in html
        assert "&lt;script&gt;" in html


@pytest.mark.unit
class TestBlocks:
    def test_bullets_ordered_and_quotes(self):
        html = markdown_to_editor_html("- a\n- b\n\n1. one\n\n> quoted")
        assert "<ul><li><p>a</p></li><li><p>b</p></li></ul>" in html
        assert "<ol><li><p>one</p></li></ol>" in html
        assert "<blockquote><p>quoted</p></blockquote>" in html

    def test_fenced_code_is_escaped(self):
        html = markdown_to_editor_html("```py\nprint('<x>')\n```")
        assert "<pre><code>print(&#x27;&lt;x&gt;&#x27;)</code></pre>" in html

    def test_empty_input(self):
        assert markdown_to_editor_html("") == ""
        assert markdown_to_editor_html("   \n ") == ""
