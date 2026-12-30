# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Source extraction for template generation: every supported type, clear refusals."""

import io
import json
import zipfile

import pytest

from plane.utils.source_extraction import (
    ExtractionError,
    extract_text,
)


def _docx_bytes(paragraphs: list[str]) -> bytes:
    body = "".join(f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p>" for text in paragraphs)
    document = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{body}</w:body></w:document>"
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("word/document.xml", document)
    return buffer.getvalue()


@pytest.mark.unit
class TestTextSources:
    def test_markdown_passes_through_and_collapses_blank_lines(self):
        text, truncated = extract_text(name="a.md", data=b"# T\n\n\n\nbody")
        assert text == "# T\n\nbody"
        assert truncated is False

    def test_txt_passes_through(self):
        text, _ = extract_text(name="a.txt", data=b"  hello \n\n world  ")
        assert "hello" in text and "world" in text

    def test_html_keeps_text_and_drops_script(self):
        text, _ = extract_text(
            name="a.html",
            data=b"<html><head><style>.a{}</style></head><body><h1>Title</h1><p>Body text</p>"
            b"<script>var evil=1;</script></body></html>",
        )
        assert "Title" in text
        assert "Body text" in text
        assert "evil" not in text
        assert ".a{}" not in text

    def test_html_reads_template_and_script_data(self):
        # An interactive page keeps its detail in a <template> and an inline
        # <script>; both must be readable, and the doctype must not leak.
        html = (
            b"<!doctype html><html><head><title>Ownit stack decisions</title></head><body>"
            b"<h1>Ownit stack decisions</h1>"
            b'<div class="card"><a href="#" onclick="openModule(\'tenancy\')">Tenancy</a>'
            b"<span>17 decisions signed off</span> <span>Breakdown: not started</span></div>"
            b'<div id="detail"></div>'
            b'<template id="tenancy-tpl"><h2>Tenancy</h2><p>D1: one VPS per company via OpenTofu</p></template>'
            b'<script>const MODULES = {tenancy: {decisions: [{id: 1, title: "One server per company", '
            b'why: "isolation"}]}};</script>'
            b"</body></html>"
        )
        text, _ = extract_text(name="x.html", data=html)
        assert not text.startswith("html")
        assert "One server per company" in text
        assert "why: isolation" in text
        assert "D1: one VPS per company via OpenTofu" in text

    def test_html_json_script_is_pretty_printed(self):
        html = (
            b"<html><body><p>hi</p>"
            b'<script type="application/json">{"a": 1, "b": [1, 2]}</script>'
            b"</body></html>"
        )
        text, _ = extract_text(name="x.html", data=html)
        assert '"a": 1' in text
        assert '"b": [' in text

    def test_html_minified_script_contributes_nothing(self):
        html = b"<html><body><p>hi</p><script>" + b"x" * 600 + b"</script></body></html>"
        text, _ = extract_text(name="x.html", data=html)
        assert "x" * 600 not in text
        assert "Embedded page data" not in text

    def test_html_template_literal_with_html_becomes_markdown(self):
        html = (
            b"<html><body><p>hi</p>"
            b"<script>el.innerHTML = `<h2>Title</h2><p>Body text here</p>`;</script>"
            b"</body></html>"
        )
        text, _ = extract_text(name="x.html", data=html)
        assert "## Title" in text
        assert "Body text here" in text
        assert "<h2>" not in text

    def test_html_embedded_section_is_listed_in_outline(self):
        from plane.utils.copilot_text import outline_of

        html = (
            b"<html><body><h1>Ownit</h1>"
            b'<template id="tenancy-tpl"><h2>Tenancy</h2><p>D1: one VPS per company via OpenTofu</p></template>'
            b'<script>const M = {title: "One server per company"};</script>'
            b"</body></html>"
        )
        text, _ = extract_text(name="x.html", data=html)
        names = [entry["name"] for entry in outline_of(text)]
        assert "tenancy-tpl" in names
        assert "Embedded page data" in names

    def test_html_preserves_structure_as_markdown(self):
        # A full HTML document keeps headings, tables, lists, links and code as
        # Markdown the model can reason about — never raw markup.
        text, _ = extract_text(
            name="a.html",
            data=(
                b"<html><body>"
                b"<h2>Tasks</h2>"
                b"<table><tr><th>Name</th></tr><tr><td>Ship it</td></tr></table>"
                b"<ul><li>One</li><li>Two</li></ul>"
                b'<p>See <a href="https://example.com">the docs</a> and <code>run()</code>.</p>'
                b"</body></html>"
            ),
        )
        assert "## Tasks" in text
        assert "| Name |" in text and "| Ship it |" in text
        assert "- One" in text and "- Two" in text
        assert "[the docs](https://example.com)" in text
        assert "`run()`" in text
        assert "<h2" not in text and "<table" not in text and "<a " not in text

    def test_csv_becomes_readable_header_value_lines(self):
        text, _ = extract_text(name="a.csv", data=b"name,age\nAlice,30\nBob,40\n")
        assert "name, age" in text
        assert "name: Alice; age: 30" in text

    def test_json_is_pretty_printed(self):
        text, _ = extract_text(name="a.json", data=json.dumps({"a": 1}).encode())
        assert '"a": 1' in text

    def test_bad_json_names_the_problem(self):
        with pytest.raises(ExtractionError) as error:
            extract_text(name="a.json", data=b'{"a": ')
        assert "JSON" in error.value.message


@pytest.mark.unit
class TestBinarySources:
    def test_docx_paragraphs_in_order(self):
        text, _ = extract_text(name="a.docx", data=_docx_bytes(["First para", "Second para"]))
        assert text.index("First para") < text.index("Second para")

    def test_a_non_zip_docx_is_refused_clearly(self):
        with pytest.raises(ExtractionError) as error:
            extract_text(name="a.docx", data=b"not a zip")
        assert "Word document" in error.value.message

    def test_a_pdf_without_text_is_refused_clearly(self, monkeypatch):
        # A blank PDF has no selectable text; say so rather than returning "".
        from pypdf import PdfWriter

        buffer = io.BytesIO()
        writer = PdfWriter()
        writer.add_blank_page(width=200, height=200)
        writer.write(buffer)

        with pytest.raises(ExtractionError) as error:
            extract_text(name="a.pdf", data=buffer.getvalue())
        assert "no selectable text" in error.value.message


@pytest.mark.unit
class TestLimits:
    def test_an_oversize_file_is_refused_with_the_numbers(self):
        big = b"x" * (11 * 1024 * 1024)
        with pytest.raises(ExtractionError) as error:
            extract_text(name="a.txt", data=big)
        assert "limit is 10 MB" in error.value.message

    def test_a_long_document_is_not_cut(self):
        # Extraction never cuts: the whole text is returned so a reader can page
        # it to the last line. (Upload size is the only protective limit.)
        body = b"y" * (200_000 + 10)
        text, truncated = extract_text(name="a.txt", data=body)
        assert truncated is False
        assert len(text) == 200_000 + 10

    def test_pasting_a_binary_type_is_refused_with_advice(self):
        with pytest.raises(ExtractionError) as error:
            extract_text(name="a.pdf", text="%PDF")
        assert "Upload this file" in error.value.message

    def test_pasted_text_is_accepted(self):
        text, truncated = extract_text(name="pasted-source.md", text="Pasted body")
        assert text == "Pasted body"
        assert truncated is False
